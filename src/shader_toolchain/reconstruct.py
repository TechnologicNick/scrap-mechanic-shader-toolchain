"""Deterministically reconstruct 80 HLSL module files from a shader cache."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import dxbc as binary
from .declarations import recipe_declarations
from .hlsl import (
    hlsl_token_sha256,
    load_semantic_records,
    module_variants,
    render_factored_module,
)
from .reflect import ShaderReflector
from .sbc import D3DCompiler, parse_cache, parse_payload, safe_stem


TIMESTAMP_HEADER = re.compile(
    r"^// ---- Created with 3Dmigoto v([^ ]+) on .*?(?:\r?\n|$)"
)
THREAD_GROUP = re.compile(r"dcl_thread_group\s+(\d+),\s*(\d+),\s*(\d+)")


class ToolchainError(RuntimeError):
    pass


def output_digest(output: Path) -> str:
    """Hash all generated files, including their relative paths."""
    digest = hashlib.sha256()
    for path in sorted(item for item in output.rglob("*") if item.is_file()):
        relative = path.relative_to(output).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "little"))
        digest.update(relative)
        contents = path.read_bytes()
        digest.update(len(contents).to_bytes(8, "little"))
        digest.update(contents)
    return digest.hexdigest()


def verify_output(
    output: Path,
    expected_modules: int = 80,
    *,
    verify_hlsl_fingerprints: bool = True,
) -> dict[str, Any]:
    """Validate a reconstructed corpus and return its reproducibility digest."""
    manifest_path = output / "manifest.json"
    hlsl_dir = output / "hlsl"
    if not manifest_path.is_file() or not hlsl_dir.is_dir():
        raise ToolchainError(f"not a reconstructed shader corpus: {output}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    shaders = manifest.get("shaders", [])
    summary = manifest.get("summary", {})
    hlsl_files = sorted(hlsl_dir.glob("*.hlsl"))
    source_names = {shader["source_name"] for shader in shaders}
    expected_files = {f"{source_name}.hlsl" for source_name in source_names}
    actual_files = {path.name for path in hlsl_files}

    errors = []
    if len(hlsl_files) != expected_modules:
        errors.append(f"expected {expected_modules} HLSL files, found {len(hlsl_files)}")
    if actual_files != expected_files:
        errors.append("HLSL filenames do not match the manifest source names")
    if summary.get("module_count") != len(hlsl_files):
        errors.append("manifest module count does not match the HLSL files")
    if summary.get("shader_count") != len(shaders):
        errors.append("manifest shader count does not match its shader records")

    module_text = {
        path.stem: path.read_text(encoding="utf-8", errors="strict")
        for path in hlsl_files
    }
    missing_selectors = [
        shader["selector"]
        for shader in shaders
        if shader["selector"] not in module_text.get(shader["source_name"], "")
    ]
    if missing_selectors:
        errors.append(f"{len(missing_selectors)} shader selectors are missing")

    semantic_root = (output / "semantic").resolve()
    semantic_modules: dict[str, dict[str, str]] = {}
    semantic_paths = {
        shader["semantic_hlsl_path"]
        for shader in shaders
        if shader.get("semantic_hlsl_path")
    }
    for relative in sorted(semantic_paths):
        path = (output / relative).resolve()
        try:
            path.relative_to(semantic_root)
        except ValueError:
            errors.append(f"semantic HLSL path escapes semantic directory: {relative}")
            continue
        if not path.is_file():
            errors.append(f"semantic HLSL file is missing: {relative}")
            continue
        records = [
            shader for shader in shaders
            if shader.get("semantic_hlsl_path") == relative
        ]
        sidecar = (
            output / "metadata" / "semantic-variants" / f"{path.stem}.json"
        )
        expected_sidecar = [
            {
                "selector": shader["selector"],
                "stage": shader["stage"],
                "entry_point": shader["entry_point"],
                "defines": shader["defines"],
            }
            for shader in sorted(records, key=lambda item: item["selector"])
        ]
        if not sidecar.is_file():
            errors.append(f"semantic variant sidecar is missing: {sidecar.name}")
        else:
            try:
                actual_sidecar = json.loads(sidecar.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeError):
                errors.append(f"semantic variant sidecar is invalid: {sidecar.name}")
            else:
                if actual_sidecar != expected_sidecar:
                    errors.append(
                        f"semantic variant sidecar differs from manifest: {sidecar.name}"
                    )
        semantic_modules[relative] = load_semantic_records(path, semantic_root, records)

    if verify_hlsl_fingerprints and manifest.get("corpus_format_version", 1) >= 2:
        expanded_modules = {
            source_name: module_variants(
                source,
                {
                    shader["selector"]: shader["defines"]
                    for shader in shaders
                    if shader["source_name"] == source_name
                },
            )
            for source_name, source in module_text.items()
        }
        changed_variants = []
        for shader in shaders:
            expanded = expanded_modules.get(shader["source_name"], {}).get(
                shader["selector"]
            )
            if expanded is None or hlsl_token_sha256(expanded) != shader.get(
                "hlsl_token_sha256"
            ):
                changed_variants.append(shader["selector"])
        if changed_variants:
            errors.append(
                f"{len(changed_variants)} HLSL variants differ from manifest fingerprints"
            )
        changed_semantic_variants = []
        for shader in shaders:
            relative = shader.get("semantic_hlsl_path")
            if not relative:
                continue
            expanded = semantic_modules.get(relative, {}).get(shader["selector"])
            if expanded is None or hlsl_token_sha256(expanded) != shader.get(
                "semantic_hlsl_token_sha256"
            ):
                changed_semantic_variants.append(shader["selector"])
        if changed_semantic_variants:
            errors.append(
                f"{len(changed_semantic_variants)} semantic HLSL variants differ "
                "from manifest fingerprints"
            )

    bad_dxbc = []
    for shader in shaders:
        relative = shader.get("dxbc_path")
        if relative is None:
            continue
        path = output / relative
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != shader.get(
            "dxbc_sha256"
        ):
            bad_dxbc.append(relative)
    if bad_dxbc:
        errors.append(f"{len(bad_dxbc)} exact DXBC sidecars are missing or corrupt")
    if errors:
        raise ToolchainError("; ".join(errors))

    return {
        "digest_sha256": output_digest(output),
        "module_count": len(hlsl_files),
        "shader_count": len(shaders),
    }


def repository_root() -> Path:
    return Path(__file__).resolve().parents[2]


def default_migoto() -> Path:
    return repository_root() / "third_party/3Dmigoto/builds/x64/Release/cmd_Decompiler.exe"


def default_dx_decompiler() -> Path:
    return (
        repository_root()
        / "third_party/DXDecompiler/src/DXDecompilerCmd/bin/Release/DXDecompilerCmd.exe"
    )


def run_3dmigoto(tool: Path, dxbc_files: list[Path], batch_size: int = 32) -> str:
    if not tool.is_file():
        raise ToolchainError(
            f"3DMigoto decompiler not found at {tool}. Use --no-decompilers for readable HLSL "
            "or run scripts/build-third-party.ps1 for the raw lifts too."
        )
    log: list[str] = []
    for start in range(0, len(dxbc_files), batch_size):
        batch = dxbc_files[start : start + batch_size]
        process = subprocess.run(
            [str(tool), "-D", *(str(path) for path in batch)],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        log.extend((process.stdout, process.stderr))
    return "".join(log)


def run_dx_decompiler(tool: Path, dxbc: Path, output: Path) -> tuple[bool, str]:
    if not tool.is_file():
        return False, f"DXDecompiler fallback not found at {tool}"
    process = subprocess.run(
        [str(tool), "-O", str(output), str(dxbc)],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    # DXDecompiler can leave a zero-length or BOM-only file on an unsupported
    # instruction. Never classify that as recovered source.
    present = output.is_file() and bool(
        output.read_text(encoding="utf-8-sig", errors="replace").strip(" \t\r\n\x00")
    )
    return present, process.stdout + process.stderr


def _supports_migoto(code: bytes) -> bool:
    # The bundled decompiler misparses the extended operand precision bits.
    # Isolate affected programs before invoking it on a batch. The output
    # can otherwise vary from invalid literals to a missing batch suffix.
    for inst in binary.parse(code).instructions():
        if inst.opcode == 106:  # dcl_global_flags
            return not (inst.words[0] & (1 << 16))  # ENABLE_MINIMUM_PRECISION
    return True


def _assembly_fallback(compiler: D3DCompiler, code: bytes) -> str:
    text = compiler.to_assembly(code, hex_literals=True).decode("utf-8", errors="replace")
    text = text.rstrip("\x00").replace("\r\n", "\n").rstrip()
    return f"// No mechanical HLSL lift. Exact DXBC listing follows.\n#if 0\n{text}\n#endif\n"


def compute_parameters(source: str) -> list[str]:
    parameters = []
    if "vThreadGroupID" in source:
        parameters.append("uint3 vThreadGroupID : SV_GroupID")
    if "vThreadIDInGroup" in source:
        parameters.append("uint3 vThreadIDInGroup : SV_GroupThreadID")
    if "vThreadID" in source and "vThreadIDInGroup" not in source:
        parameters.append("uint3 vThreadID : SV_DispatchThreadID")
    if "vThreadIndexInGroup" in source:
        parameters.append("uint vThreadIndexInGroup : SV_GroupIndex")
    return parameters


def normalize_3dmigoto(source: str, assembly: str, entry_point: str) -> str:
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    match = TIMESTAMP_HEADER.match(source)
    if match:
        source = f"// Lifted with 3Dmigoto v{match.group(1)}\n" + source[match.end() :]

    broken_compute = re.search(r"(?m)^void main\)\s*$", source)
    if broken_compute:
        group = THREAD_GROUP.search(assembly)
        attribute = ""
        if group:
            attribute = f"[numthreads({group.group(1)}, {group.group(2)}, {group.group(3)})]\n"
        signature = f"void main({', '.join(compute_parameters(source))})"
        source = source[: broken_compute.start()] + attribute + signature + source[broken_compute.end() :]

    source = re.sub(r"(?m)^(\s*)void main(\s*\()", rf"\1void {entry_point}\2", source, count=1)
    return source.rstrip() + "\n"


def normalize_dx_decompiler(source: str, entry_point: str) -> str:
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    source = re.sub(
        r"(?m)^(\s*)void (?:ComputeShader|PixelShader|VertexShader)(\s*\()",
        rf"\1void {entry_point}\2",
        source,
        count=1,
    )
    return "// Fallback lift produced by DXDecompiler\n" + source.rstrip() + "\n"


def render_module(source_name: str, variants: list[dict[str, Any]]) -> str:
    return render_factored_module(source_name, variants)


def _mechanical_sources(
    work: Path, shaders: list[dict], blobs: list[bytes], compiler: D3DCompiler,
    migoto: Path, dx_decompiler: Path,
) -> Iterator[tuple[str, str, str]]:
    files = []
    for shader in shaders:
        path = work / f"{safe_stem(shader)}.dxbc"
        path.write_bytes(blobs[shader["bundle_index"]])
        files.append(path)
    run_3dmigoto(migoto, [
        path for shader, path in zip(shaders, files, strict=True)
        if _supports_migoto(blobs[shader["bundle_index"]])
    ])
    for shader, path in zip(shaders, files, strict=True):
        code = blobs[shader["bundle_index"]]
        lifted = path.with_suffix(".hlsl")
        if lifted.is_file() and lifted.stat().st_size:
            hlsl = normalize_3dmigoto(
                lifted.read_text(encoding="utf-8", errors="replace"),
                compiler.to_assembly(code).decode("utf-8", errors="replace"),
                shader["entry_point"],
            )
            yield hlsl, "3dmigoto", "lifted"
            continue
        fallback = path.with_suffix(".fallback.hlsl")
        ok, _log = run_dx_decompiler(dx_decompiler, path, fallback)
        if ok:
            hlsl = normalize_dx_decompiler(
                fallback.read_text(encoding="utf-8", errors="replace"),
                shader["entry_point"],
            )
            yield hlsl, "dxdecompiler", "fallback-incomplete"
        else:
            yield _assembly_fallback(compiler, code), "assembly", "assembly-only"


def _reflected_sources(shaders: list[dict], blobs: list[bytes]) -> Iterator[tuple[str, str, str]]:
    reflector = ShaderReflector()
    for shader in shaders:
        try:
            declarations = recipe_declarations(reflector, blobs[shader["bundle_index"]])
        except ValueError as error:
            raise ToolchainError(f"{shader['source_name']} {shader['shader_key']}: {error}") from error
        yield declarations, "reflection", "declarations-only"


def _check_shader_headers(shaders: list[dict]) -> None:
    """Report uninitialized submodules before starting any expensive work."""
    root = repository_root() / "third_party"
    modules = {s["source_name"] for s in shaders}
    headers = {
        "post_smaa": ("SMAA/SMAA.hlsl",),
        "cmp_fsr": ("FidelityFX-FSR/ffx-fsr/ffx_a.h", "FidelityFX-FSR/ffx-fsr/ffx_fsr1.h"),
    }
    for name in sorted(modules & headers.keys()):
        for header in headers[name]:
            if not (root / header).is_file():
                raise ToolchainError(
                    f"missing third_party/{header}. From the checkout, run "
                    "git submodule update --init third_party/FidelityFX-FSR third_party/SMAA"
                )


def reconstruct(
    cache: Path,
    output: Path,
    migoto: Path | None = None,
    dx_decompiler: Path | None = None,
    *,
    no_decompilers: bool = False,
) -> dict[str, Any]:
    if no_decompilers and (migoto is not None or dx_decompiler is not None):
        raise ToolchainError("--no-decompilers cannot be combined with --3dmigoto or --dxdecompiler")
    if output.exists():
        raise ToolchainError(f"output path already exists: {output}")
    output_parent = output.resolve().parent
    output_parent.mkdir(parents=True, exist_ok=True)

    header, payload = parse_cache(cache)
    metadata, bundle = parse_payload(payload)
    shaders = metadata["shaders"]
    for shader in shaders:
        name = shader["source_name"]
        if not name or Path(name).name != name or name == "..":
            raise ToolchainError(f"invalid shader module name {name!r}")
    _check_shader_headers(shaders)
    compiler = D3DCompiler()
    blobs = compiler.extract(bundle, metadata["shader_count"])

    with tempfile.TemporaryDirectory(prefix="sm-shaders-", dir=output_parent) as temporary:
        work = Path(temporary)
        records: list[dict[str, Any]] = []
        modules: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if no_decompilers:
            sources = _reflected_sources(shaders, blobs)
        else:
            sources = _mechanical_sources(
                work, shaders, blobs, compiler,
                (migoto or default_migoto()).resolve(),
                (dx_decompiler or default_dx_decompiler()).resolve(),
            )

        for shader, (hlsl, backend, lift_status) in zip(shaders, sources, strict=True):
            selector = f"SM_SHADER_{shader['shader_key'][2:].upper()}"
            record = {
                key: value for key, value in shader.items() if key != "resource_id_indices"
            }
            record.update(
                {
                    "selector": selector,
                    "backend": backend,
                    "lift_status": lift_status,
                    "dxbc_size": len(blobs[shader["bundle_index"]]),
                    "dxbc_sha256": hashlib.sha256(
                        blobs[shader["bundle_index"]]
                    ).hexdigest(),
                    "dxbc_path": f"dxbc/{shader['shader_key'][2:]}.dxbc",
                    "hlsl_token_sha256": hlsl_token_sha256(hlsl),
                    "resource_id_indices": shader["resource_id_indices"],
                }
            )
            records.append(record)
            modules[shader["source_name"]].append({**record, "hlsl": hlsl})

        staging = work / "result"
        hlsl_dir = staging / "hlsl"
        hlsl_dir.mkdir(parents=True)
        exact_dxbc_dir = staging / "dxbc"
        exact_dxbc_dir.mkdir()
        for record in records:
            (staging / record["dxbc_path"]).write_bytes(
                blobs[record["bundle_index"]]
            )
        for source_name in sorted(modules):
            variants = sorted(modules[source_name], key=lambda item: item["shader_key"])
            (hlsl_dir / f"{source_name}.hlsl").write_text(
                render_module(source_name, variants), encoding="utf-8", newline="\n"
            )

        # Import lazily because semantic recipes use bytecode comparison, whose
        # errors are expressed as this module's ToolchainError.
        from .recipes import apply_recipes

        semantic_recipes = apply_recipes(staging, records, blobs, compiler)
        if no_decompilers:
            missing = sorted({s["source_name"] for s in records if not s.get("semantic_hlsl_path")})
            if missing:
                raise ToolchainError(f"no readable recipe for {', '.join(missing)} in this cache")

        factored_hlsl_bytes = sum(
            path.stat().st_size for path in hlsl_dir.glob("*.hlsl")
        )
        expanded_hlsl_bytes = sum(
            len(variant["hlsl"].encode("utf-8"))
            for variants in modules.values()
            for variant in variants
        )

        summary = {
            **header,
            "module_count": len(modules),
            "shader_count": len(records),
            "factored_hlsl_bytes": factored_hlsl_bytes,
            "expanded_hlsl_bytes": expanded_hlsl_bytes,
            "deduplicated_hlsl_bytes": expanded_hlsl_bytes
            - factored_hlsl_bytes,
            "semantic_recipes": semantic_recipes,
            "backends": dict(
                sorted(
                    (backend, sum(r["backend"] == backend for r in records))
                    for backend in {r["backend"] for r in records}
                )
            ),
            "lift_statuses": dict(
                sorted(
                    (status, sum(r["lift_status"] == status for r in records))
                    for status in {r["lift_status"] for r in records}
                )
            ),
        }
        manifest = {
            "corpus_format_version": 2,
            "module_format": "factored-hlsl-v1",
            "summary": summary,
            "resource_ids": metadata["resource_ids"],
            "jobs": metadata["jobs"],
            "shaders": records,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        verify_output(staging)
        shutil.move(str(staging), str(output))
        return summary
