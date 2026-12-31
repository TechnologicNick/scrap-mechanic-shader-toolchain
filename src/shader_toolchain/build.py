"""Compile reconstructed HLSL modules and serialize a shaders.sbc cache."""

from __future__ import annotations

import hashlib
import difflib
import json
import os
import re
import struct
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from itertools import repeat
from pathlib import Path
from typing import Any, Callable

import lz4.block

from .cache_artifacts import CacheImage, verify_packing
from .compare import compare_bytecodes, normalized_assembly
from .dxbc import parse
from .hlsl import (
    hlsl_token_sha256,
    load_semantic_records,
    module_variants,
)
from .library import SharedLibrary, open_library
from .progress import Progress
from .reconstruct import ToolchainError, verify_output
from .reflect import ShaderReflector
from .sbc import D3DCompiler, PROFILES, lz4_compress_literals


DIAGNOSTIC = re.compile(r"\b((?:error|warning) X\d+:.*)")


def stable_diagnostic(message: str) -> str:
    """Remove machine-specific source paths from D3DCompile diagnostics."""
    diagnostics = []
    for line in message.replace("\x00", "").splitlines():
        match = DIAGNOSTIC.search(line)
        if match:
            diagnostics.append(match.group(1))
    return "\n".join(diagnostics) or "D3DCompile failed without a diagnostic"


def meaningfully_edited(shader: dict[str, Any], source: str) -> bool:
    baseline = shader.get("hlsl_token_sha256")
    if not baseline:
        raise ToolchainError(
            f"{shader['selector']} has no HLSL fingerprint; rerun sm-shaders reconstruct"
        )
    return hlsl_token_sha256(source) != baseline


def select_shader_source(
    shader: dict[str, Any],
    raw_source: str,
    semantic_source: str | None,
    *,
    recompile_all: bool,
    library_source: str | None = None,
    library_kind: str = "library",
) -> tuple[str | None, str, str]:
    """Choose exact bytecode or an unambiguous edited representation."""
    raw_changed = meaningfully_edited(shader, raw_source)
    if raw_changed and shader.get("lift_status") == "declarations-only":
        raise ToolchainError(
            f"{shader['selector']}: hlsl/ contains only reflected declarations. "
            "Restore that file and edit the implementation under semantic/."
        )
    semantic_changed = False
    if semantic_source is not None or library_source is not None:
        baseline = shader.get("semantic_hlsl_token_sha256")
        if not baseline:
            raise ToolchainError(
                f"{shader['selector']} has semantic HLSL but no semantic fingerprint"
            )
        semantic_hash = hlsl_token_sha256(semantic_source) if semantic_source is not None else baseline
        semantic_changed = semantic_hash != baseline
        if library_source is not None:
            library_hash = hlsl_token_sha256(library_source)
            if library_hash != baseline:
                if raw_changed or (semantic_changed and semantic_hash != library_hash):
                    raise ToolchainError(
                        f"{shader['selector']}: conflicting edits in the {library_kind} source and corpus"
                    )
                mode = "research" if recompile_all else "edited"
                return library_source, library_kind, f"{mode}-{library_kind}"
            if recompile_all and not semantic_changed and not raw_changed:
                return library_source, library_kind, f"research-{library_kind}"
    if raw_changed and semantic_changed:
        raise ToolchainError(
            f"{shader['selector']}: both raw and semantic HLSL were edited; "
            "keep only one representation changed"
        )
    if recompile_all:
        if semantic_source is not None:
            return semantic_source, "semantic", "research-semantic"
        return raw_source, "raw", "research-raw"
    if semantic_changed:
        return semantic_source, "semantic", "edited-semantic"
    if raw_changed:
        return raw_source, "raw", "edited-raw"
    return None, "exact", "unchanged-exact"


def serialize_payload(manifest: dict[str, Any], bundle: bytes) -> bytes:
    shaders = manifest["shaders"]
    jobs = manifest["jobs"]
    resource_ids = manifest["resource_ids"]
    if len(shaders) > 0xFFFF or len(resource_ids) > 0xFFFF:
        raise ToolchainError("cache table exceeds its 16-bit count field")

    output = bytearray(struct.pack("<H", len(shaders)))
    for shader in shaders:
        output.extend(struct.pack("<Q", int(shader["shader_key"], 16)))
    output.extend(struct.pack("<I", len(jobs)))
    for job in jobs:
        output.extend(
            struct.pack("<QH", int(job["job_key"], 16), job["shader_index"])
        )
    output.extend(struct.pack("<H", len(resource_ids)))
    for resource_id in resource_ids:
        raw = bytes.fromhex(resource_id)
        if len(raw) != 16:
            raise ToolchainError(f"resource ID is not 16 bytes: {resource_id}")
        output.extend(raw)

    output.extend(struct.pack("<Q", len(bundle)))
    output.extend(bundle)
    for index, shader in enumerate(shaders):
        output.extend(struct.pack("<H", shader.get("bundle_index", index)))
    output.extend(bytes(shader["stage_value"] for shader in shaders))
    for shader in shaders:
        output.extend(struct.pack("<H", len(shader["resource_id_indices"])))
    descriptors = [shader["descriptor"].encode("utf-8") for shader in shaders]
    for descriptor in descriptors:
        if len(descriptor) > 0xFFFF:
            raise ToolchainError("shader descriptor exceeds its 16-bit length field")
        output.extend(struct.pack("<H", len(descriptor)))
    for shader, descriptor in zip(shaders, descriptors, strict=True):
        for resource_index in shader["resource_id_indices"]:
            output.extend(struct.pack("<H", resource_index))
        output.extend(descriptor)
    return bytes(output)


def serialize_cache(payload: bytes, shader_cache_version: int = 1, *, literal_only: bool = False) -> bytes:
    # GenericCache stores the size in its own header. Adding an LZ4 size
    # prefix or frame would shift the first token of the compressed block.
    compressed = lz4_compress_literals(payload) if literal_only else lz4.block.compress(
        payload, mode="high_compression", compression=9, store_size=False
    )
    return (
        struct.pack("<4I", 1, 4, len(compressed), len(payload))
        + struct.pack("<I", shader_cache_version)
        + compressed
    )


def _pack(
    compiler: D3DCompiler, shaders: list[dict], compiled: list[bytes],
    original_layouts: list[tuple[str, ...]],
) -> tuple[bytes, int]:
    """Prefer the chunk order seen in the input without changing any shader.

    D3DCompressShaders can reverse chunk order. Some releases have already
    been packed twice. Compare real round trips since the order also depends
    on which chunk types occur in the rest of the bundle.
    """
    order = sorted(range(len(shaders)), key=lambda index: shaders[index]["bundle_index"])
    if any(shaders[index]["bundle_index"] != slot for slot, index in enumerate(order)):
        raise ToolchainError("building requires a permutation of the D3D bundle indices")

    def matches(blobs: list[bytes]) -> int:
        return sum(
            tuple(parse(blob).chunks) == original_layouts[index]
            for index, blob in zip(order, blobs, strict=True)
        )

    first = compiler.compress([compiled[index] for index in order])
    unpacked = compiler.extract(first, len(order))
    score = matches(unpacked)
    if score < len(order):
        second = compiler.compress(unpacked)
        if matches(compiler.extract(second, len(order))) > score:
            return second, 2
    return first, 1


def _ordered_shader(selector: str, original: bytes, fxc: bytes, ordered_only: bool = False) -> tuple[bytes, dict]:
    from .proof.order import validated_output

    final, proof = validated_output(selector, original, fxc, ordered_only=ordered_only)
    if final != fxc:
        # All legacy comparison fields describe the blob passed to the packer.
        comparison, _, _ = compare_bytecodes(original, final, D3DCompiler(), ShaderReflector())
        proof.update(comparison)
    return final, proof


def build_cache(
    corpus: Path,
    output: Path,
    *,
    recompile_all: bool = False,
    allow_dxbc_fallback: bool = False,
    allow_interface_changes: bool = False,
    restore_order: bool = False,
    ordered_only: bool = False,
    byte_exact: bool = False,
    jobs: int | None = None,
    library: Path | None = None,
    shared: Path | None = None,
    progress: Callable[[int, int], None] | None = None,
    validation_progress: Progress | None = None,
) -> dict[str, Any]:
    """Losslessly rebuild a corpus, compiling only meaningfully edited branches."""
    report_path = output.with_suffix(output.suffix + ".build.json")
    diff_path = output.with_suffix(output.suffix + ".diffs")
    for target in (output, report_path, diff_path):
        if target.exists():
            raise ToolchainError(f"output path already exists: {target}")
    if ordered_only and restore_order:
        raise ToolchainError("--ordered-only cannot be combined with --restore-order")
    if byte_exact and restore_order:
        raise ToolchainError("--byte-exact cannot be combined with --restore-order")
    order_check = "--ordered-only" if ordered_only else "--restore-order" if restore_order else None
    required_check = "--byte-exact" if byte_exact else order_check
    if required_check:
        if allow_dxbc_fallback or allow_interface_changes:
            raise ToolchainError(f"{required_check} requires ABI preservation and forbids DXBC fallback")
        recompile_all = True
    if allow_dxbc_fallback and not recompile_all:
        raise ToolchainError("--allow-dxbc-fallback requires --recompile-all")
    verify_output(corpus, verify_hlsl_fingerprints=False)
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("corpus_format_version") != 2:
        raise ToolchainError(
            "corpus has no v2 HLSL fingerprints; rerun sm-shaders reconstruct"
        )
    input_sha256 = manifest["summary"].get("sha256")
    if byte_exact and not input_sha256:
        raise ToolchainError("--byte-exact requires the input cache SHA-256 in the manifest")
    shaders = manifest["shaders"]
    exported = open_library(shaders, library=library, shared=shared)
    shared_variants = exported.specialized() if isinstance(exported, SharedLibrary) else None
    modules: dict[str, dict[str, str]] = {}
    for source_name in {shader["source_name"] for shader in shaders}:
        path = corpus / "hlsl" / f"{source_name}.hlsl"
        modules[source_name] = module_variants(
            path.read_text(encoding="utf-8"),
            {
                shader["selector"]: shader["defines"]
                for shader in shaders
                if shader["source_name"] == source_name
            },
        )
    semantic_modules: dict[str, dict[str, str]] = {}
    semantic_paths = {
        shader["semantic_hlsl_path"]
        for shader in shaders
        if shader.get("semantic_hlsl_path")
    }
    semantic_root = corpus / "semantic"
    for relative_path in semantic_paths:
        path = corpus / relative_path
        semantic_modules[relative_path] = load_semantic_records(
            path, semantic_root,
            (s for s in shaders if s.get("semantic_hlsl_path") == relative_path),
        )

    requested_workers = jobs if jobs is not None else (os.cpu_count() or 1)
    if requested_workers < 1:
        raise ToolchainError("worker count must be at least one")
    thread_state = threading.local()
    bytecodes: list[bytes | None] = [None] * len(shaders)
    originals: list[bytes] = []
    build_records: list[dict[str, Any] | None] = [None] * len(shaders)
    compile_tasks: list[tuple[int, dict[str, Any], str, bytes, str, str, str]] = []

    for index, shader in enumerate(shaders):
        selector = shader["selector"]
        try:
            raw_source = modules[shader["source_name"]][selector]
        except KeyError as error:
            raise ToolchainError(f"missing HLSL branch {selector}") from error
        semantic_source = None
        semantic_path = shader.get("semantic_hlsl_path")
        if semantic_path:
            try:
                semantic_source = semantic_modules[semantic_path][selector]
            except KeyError as error:
                raise ToolchainError(f"missing semantic HLSL branch {selector}") from error
        external = None
        if shared_variants is not None:
            external = shared_variants.pop(selector, None)
        elif exported and selector in exported:
            external = exported.read(selector)
        source, representation, mode = select_shader_source(
            shader,
            raw_source,
            semantic_source,
            recompile_all=recompile_all,
            library_source=external,
            library_kind="shared" if shared_variants is not None else "library",
        )
        exact_path = corpus / shader["dxbc_path"]
        exact_bytecode = exact_path.read_bytes()
        originals.append(exact_bytecode)
        if source is None:
            bytecodes[index] = exact_bytecode
            build_records[index] = {
                "selector": selector,
                "mode": mode,
                "source_representation": representation,
                "compiled": False,
                "hlsl_token_sha256": hlsl_token_sha256(raw_source),
                "assembly_exact": True,
                "abi_compatible": True,
            }
        else:
            current_fingerprint = hlsl_token_sha256(source)
            compile_tasks.append(
                (
                    index,
                    shader,
                    source,
                    exact_bytecode,
                    current_fingerprint,
                    representation,
                    mode,
                )
            )

    worker_count = min(requested_workers, len(compile_tasks)) if compile_tasks else 0

    def compile_one(
        index: int,
        shader: dict[str, Any],
        source: str,
        exact_bytecode: bytes,
        current_fingerprint: str,
        representation: str,
        mode: str,
    ) -> tuple[int, bytes, dict[str, Any], str | None]:
        if shader["stage"] not in PROFILES:
            raise ToolchainError(f"unsupported shader stage: {shader['stage']}")
        selector = shader["selector"]
        compiler = getattr(thread_state, "compiler", None)
        if compiler is None:
            compiler = D3DCompiler()
            thread_state.compiler = compiler
            thread_state.reflector = ShaderReflector()
        # Compare specialized fingerprints so a feature-local edit only
        # rebuilds its consumers. Compile the actual shared snapshot, leaving
        # preprocessing to FXC just as in trace-shader.py and gpu-fuzz.
        if representation == "shared":
            source = exported.read(selector)
        try:
            bytecode = compiler.compile_variant(source, shader)
        except RuntimeError as error:
            if not recompile_all or not allow_dxbc_fallback:
                raise ToolchainError(f"{selector}: {error}") from error
            return index, exact_bytecode, {
                "selector": selector,
                "mode": "recompile-fallback",
                "requested_mode": mode,
                "source_representation": representation,
                "compiled": False,
                "hlsl_token_sha256": current_fingerprint,
                "error": stable_diagnostic(str(error)),
                "assembly_exact": True,
                "abi_compatible": True,
            }, None

        comparison, baseline_assembly, candidate_assembly = compare_bytecodes(
            exact_bytecode, bytecode, compiler, thread_state.reflector
        )
        if byte_exact and not comparison["program_exact"]:
            raise ToolchainError(f"{selector}: --byte-exact found different FXC program bytes")
        if not comparison["abi_compatible"] and not allow_interface_changes:
            changed = ", ".join(comparison["abi_differences"])
            raise ToolchainError(
                f"{selector}: edited shader changes runtime ABI sections: {changed}"
            )
        record = {
            "selector": selector,
            "mode": mode,
            "source_representation": representation,
            "compiled": True,
            "hlsl_token_sha256": current_fingerprint,
            **comparison,
        }
        difference = None
        if not recompile_all and not (comparison["assembly_exact"] and comparison["program_exact"]):
            if comparison["executable_exact"] and not comparison["program_exact"]:
                baseline_assembly = normalized_assembly(exact_bytecode, compiler, hex_literals=True)
                candidate_assembly = normalized_assembly(bytecode, compiler, hex_literals=True)
            difference = "\n".join(
                difflib.unified_diff(
                    baseline_assembly.splitlines(),
                    candidate_assembly.splitlines(),
                    fromfile="baseline",
                    tofile="candidate",
                    lineterm="",
                )
            ) + "\n"
        return index, bytecode, record, difference

    assembly_diffs: dict[str, str] = {}
    if compile_tasks:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [executor.submit(compile_one, *task) for task in compile_tasks]
            for completed, future in enumerate(as_completed(futures), start=1):
                index, bytecode, record, difference = future.result()
                bytecodes[index] = bytecode
                build_records[index] = record
                if difference:
                    assembly_diffs[record["selector"]] = difference
                if progress and (
                    completed % 100 == 0 or completed == len(compile_tasks)
                ):
                    progress(completed, len(compile_tasks))

    compiled_bytecodes = [bytecode for bytecode in bytecodes if bytecode is not None]
    if len(compiled_bytecodes) != len(shaders):
        raise ToolchainError("one or more shader compilation results are missing")
    completed_records = [record for record in build_records if record is not None]
    if len(completed_records) != len(shaders):
        raise ToolchainError("one or more shader build records are missing")

    if required_check:
        if len(compile_tasks) != len(shaders) or not all(r["compiled"] for r in completed_records):
            raise ToolchainError(f"{required_check} requires a fresh compilation of every shader")
    if order_check:
        # Isolate native solvers from FXC worker threads. Keep both hashes in
        # the report and fail before writing anything if any check is open.
        with ProcessPoolExecutor(max_workers=min(8, worker_count)) as pool:
            results = pool.map(
                _ordered_shader, (s["selector"] for s in shaders),
                originals, compiled_bytecodes, repeat(ordered_only), chunksize=4,
            )
            for index, (final, proof) in enumerate(results):
                compiled_bytecodes[index] = final
                completed_records[index].update(proof)
                if validation_progress:
                    validation_progress("verified operand order", index + 1, len(shaders))

    compiler = D3DCompiler()
    original_layouts = [tuple(parse(blob).chunks) for blob in originals]
    bundle, passes = _pack(compiler, shaders, compiled_bytecodes, original_layouts)
    payload = serialize_payload(manifest, bundle)
    cache_version = manifest["summary"].get("shader_cache_version", 1)
    cache_data = serialize_cache(payload, cache_version)
    compression = "lz4hc-9"
    # Older toolchain builds emitted a single literal sequence. Retain
    # that encoding only if it reproduces the recorded file exactly.
    if input_sha256 and manifest["summary"].get("compressed_size", 0) > len(payload):
        legacy = serialize_cache(payload, cache_version, literal_only=True)
        if hashlib.sha256(legacy).hexdigest() == input_sha256:
            cache_data = legacy
            compression = "lz4-literals"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.tmp")
    temporary.write_bytes(cache_data)
    try:
        cache = CacheImage.read(temporary, compiler)
        differences = cache.differences(manifest, cache_version)
        if differences:
            raise ToolchainError(f"rebuilt cache metadata differs in {', '.join(differences)}")
        for shader, original, supplied, record in zip(
            shaders, originals, compiled_bytecodes, completed_records, strict=True
        ):
            packed = cache.shader(shader)
            record.update(verify_packing(record["selector"], supplied, packed))
            record["packed_matches_original"] = record["packed_dxbc_sha256"] == shader["dxbc_sha256"]
            if byte_exact and (packed != original or not record["packed_matches_original"]):
                raise ToolchainError(
                    f"{record['selector']}: --byte-exact found different DXBC after cache packing"
                )
        if byte_exact and cache.header["sha256"] != input_sha256:
            raise ToolchainError(
                f"--byte-exact matched every shader but the SBC SHA-256 differs "
                f"(expected {input_sha256}, got {cache.header['sha256']})"
            )
        temporary.replace(output)
    finally:
        if temporary.exists():
            temporary.unlink()

    mode_counts = {
        mode: sum(record["mode"] == mode for record in completed_records)
        for mode in sorted({record["mode"] for record in completed_records})
    }
    summary = {
        **cache.header,
        "packing_passes": passes,
        "packed_exact_count": sum(record["packed_exact"] for record in completed_records),
        "packed_chunks_exact_count": sum(record["packed_chunks_exact"] for record in completed_records),
        "packed_matches_original_count": sum(record["packed_matches_original"] for record in completed_records),
        "modes": mode_counts,
        "compiled_count": sum(record["compiled"] for record in completed_records),
        "fallback_count": mode_counts.get("recompile-fallback", 0),
        "unchanged_exact_count": mode_counts.get("unchanged-exact", 0),
        "shader_count": len(shaders),
        "bundle_size": len(bundle),
        "jobs": worker_count,
        "output_sha256": cache.header["sha256"],
        "compression": compression,
        "input_sha256": input_sha256,
        "cache_matches_original": cache.header["sha256"] == input_sha256,
    }
    if byte_exact:
        summary["byte_exact"] = True
        summary["fxc_dxbc_exact_count"] = sum(r["dxbc_exact"] for r in completed_records)
        summary["fxc_program_exact_count"] = sum(r["program_exact"] for r in completed_records)
    if order_check:
        from .proof.batch import summarize_restored

        summary["ordered" if ordered_only else "restored"] = summarize_restored(
            [r["validation"] for r in completed_records]
        )
    report = {"summary": summary, "shaders": completed_records}
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    if assembly_diffs:
        diff_path.mkdir(parents=True, exist_ok=False)
        for selector, difference in sorted(assembly_diffs.items()):
            (diff_path / f"{selector}.diff").write_text(
                difference, encoding="utf-8", newline="\n"
            )
    return {
        **summary,
        "report": report_path.name,
        "diff_directory": diff_path.name if assembly_diffs else None,
    }
