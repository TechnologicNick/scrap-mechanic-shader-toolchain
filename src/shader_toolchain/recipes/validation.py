"""Validate each specialized compiler input once, relative to its original DXBC."""

from __future__ import annotations

import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import cache
from pathlib import Path
from typing import Any

from tqdm import tqdm

from ..artifacts import toolchain
from ..compare import compare_bytecodes
from ..dataflow import compare_traces
from ..hlsl import hlsl_token_sha256
from ..proof.solver import SUCCESS, verify_bytecodes
from ..reflect import ShaderReflector
from ..sbc import D3DCompiler, PROFILES, skip_variant_optimization


@cache
def _validator_id() -> bytes:
    """Include the loaded compiler, proof implementation and Z3 version."""
    _, validator = toolchain(strict=False)
    digest = hashlib.sha256(validator.encode("ascii"))
    for path in (Path(__file__), Path(__file__).parent.parent / "hlsl.py"):
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.digest()


def _input_id(record: dict, source: str, original: bytes) -> bytes:
    # Token equality deliberately ignores whitespace. FXC's preprocessor
    # depends on line boundaries, so reuse requires exact expanded text.
    digest = hashlib.sha256(_validator_id())
    digest.update(hashlib.sha256(original).digest())
    digest.update(hashlib.sha256(source.encode("utf-8")).digest())
    digest.update(json.dumps([
        PROFILES[record["stage"]], record["entry_point"], skip_variant_optimization(record),
    ]).encode("utf-8"))
    return digest.digest()


_FIELDS = (
    "semantic_hlsl_token_sha256", "semantic_assembly_exact", "semantic_abi_compatible",
    "semantic_traced_outputs", "semantic_traced_loops", "semantic_trace_matches", "semantic_proof",
)


def _stamp(key: bytes, checks: dict) -> str:
    values = json.dumps([checks[field] for field in _FIELDS], sort_keys=True).encode("utf-8")
    return hashlib.sha256(key + values).hexdigest()


def validate_variants(
    name: str,
    shaders: list[dict[str, Any]],
    sources: dict[str, str],
    blobs: list[bytes],
    max_workers: int,
) -> list[dict]:
    """Reuse only complete successful checks. Return results in manifest order."""
    results = [{} for _ in shaders]
    pending = []
    for index, shader in enumerate(shaders):
        source = sources[shader["selector"]]
        original = blobs[shader["bundle_index"]]
        key = _input_id(shader, source, original)
        if (
            shader.get("semantic_abi_compatible") is True
            and all(field in shader for field in _FIELDS)
            and shader.get("semantic_validation_sha256") == _stamp(key, shader)
        ):
            results[index] = {field: shader[field] for field in _FIELDS}
            results[index]["semantic_validation_sha256"] = shader["semantic_validation_sha256"]
        else:
            pending.append((index, key, shader, source, original))
    if not pending:
        return results

    local = threading.local()

    def validate(index: int, key: bytes, shader: dict, source: str, original: bytes) -> tuple[int, dict]:
        if not hasattr(local, "compiler"):
            local.compiler = D3DCompiler()
            local.reflector = ShaderReflector()
        label = f"{name} {shader['selector']}"
        try:
            candidate = local.compiler.compile_variant(source, shader)
        except RuntimeError as error:
            raise RuntimeError(f"{label} semantic recipe does not compile: {error}") from error
        comparison, _, _ = compare_bytecodes(original, candidate, local.compiler, local.reflector)
        if not comparison["abi_compatible"]:
            changed = ", ".join(comparison["abi_differences"])
            raise RuntimeError(f"{label} semantic recipe changes runtime ABI: {changed}")
        try:
            traces = compare_traces(original, candidate, local.compiler)
        except ValueError as error:
            raise RuntimeError(f"{label} cannot trace outputs: {error}") from error
        # A trace can miss equalities such as two permutations of mutually
        # exclusive cases. It can also hide a floating-point operand swap.
        # Require a bytecode check in either case. Accept a structural
        # disagreement only if it can be proved without swap assumptions.
        proof = verify_bytecodes(
            original, candidate, reflector=local.reflector, ordered_only=not traces.matches,
        ).record
        status = proof["status"]
        if status not in SUCCESS or (not traces.matches and status == "conditional"):
            changed = traces.changed
            if traces.before.loops != traces.after.loops:
                changed.append("loop count")
            elif traces.changed_loops:
                changed.append(f"loop tests {traces.changed_loops}")
            detail = f"changed output traces: {', '.join(changed)}. " if changed else ""
            reason = proof.get("reason", status)
            raise RuntimeError(f"{label} {detail}DXBC validation {status}: {reason}")
        checks = {
            "semantic_hlsl_token_sha256": hlsl_token_sha256(source),
            "semantic_assembly_exact": comparison["assembly_exact"],
            "semantic_abi_compatible": True,
            "semantic_traced_outputs": len(traces.lanes),
            "semantic_traced_loops": traces.before.loops,
            "semantic_trace_matches": traces.matches,
            "semantic_proof": {
                field: proof[field] for field in (
                    "status", "rebuilt_sha256", "query_sha256", "obligations", "symmetry_instances",
                ) if field in proof
            },
        }
        checks["semantic_validation_sha256"] = _stamp(key, checks)
        return index, checks

    with ThreadPoolExecutor(max_workers=min(max_workers, len(pending))) as executor:
        futures = [executor.submit(validate, *task) for task in pending]
        with tqdm(
            total=len(futures), desc=f"semantic {name}", unit="shader", dynamic_ncols=True,
        ) as progress:
            for future in as_completed(futures):
                index, checks = future.result()
                results[index] = checks
                progress.update()
    return results
