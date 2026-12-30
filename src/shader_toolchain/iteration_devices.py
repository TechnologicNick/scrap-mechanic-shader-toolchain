"""Opt-in, incremental D3D11 bit comparisons for the development loop."""
from __future__ import annotations

import json
import os
import subprocess
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .artifacts import digest, key
from .game_samplers import verify_samplers
from .gpu_fuzz import compare_shader, select_fuzz_shader
from .hlsl import SharedModule, resolve_local_includes
from .progress import Progress
from .proof.batch import Source
from .proof.solver import SUCCESS
from .reconstruct import ToolchainError, repository_root
from .sbc import D3DCompiler

SEED = 0x534D5F5348415245


def _identity(harness: Path, warp: bool, game_samplers: str | None) -> dict:
    process = subprocess.run(
        [str(harness), "--device-info", *(["--warp"] if warp else []),
         *(["--game-samplers", game_samplers] if game_samplers else [])],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if process.returncode:
        raise ToolchainError(f"device discovery failed, rebuild the GPU harness. {process.stderr}")
    info = json.loads(process.stdout)
    verify_samplers(info, game_samplers)
    system = Path(os.environ["SystemRoot"]) / "System32"
    dlls = ["d3d11.dll", "dxgi.dll"]
    if warp:
        dlls.append("d3d10warp.dll")
    info["runtime"] = {name: digest((system / name).read_bytes()) for name in dlls}
    return info


def _compiler_bytes(store, versions, row, shader, corpus, shared, preview, semantic,
                    exported, summary):
    """Reuse the validated compiler output, or compile its exact input once."""
    from .iteration import _bodies, _compile_key

    selector = shader["selector"]
    source_hash = row["source_sha256"]
    code = None
    if store is not None:
        entry = _compile_key(versions[0], source_hash, shader)
        code = store.get("fxc", entry)
    hit = code is not None
    if not hit:
        if preview:
            path = preview / exported[selector]
            source = resolve_local_includes(path.read_text(encoding="utf-8"), path, preview)
        else:
            module = SharedModule.read(shared or semantic or corpus / "semantic", shader["source_name"])
            source = _bodies(module, [shader], bool(shared))[selector]
        if digest(source.encode()) != source_hash:
            raise ToolchainError(f"{selector}: device source changed since validation")
        code = D3DCompiler().compile_variant(source, shader)
        summary["compiled"] += 1
    else:
        summary["compile_hits"] += 1
    if digest(code) != row["rebuilt_sha256"]:
        raise ToolchainError(f"{selector}: FXC bytes changed since validation")
    if store is not None and not hit:
        store.put("fxc", entry, code)
    return code


def _ordered_bytes(raw, primary, row):
    """Apply the already proved edit to the exact FXC input and recheck both hashes."""
    from .operand_order import apply

    order = row["operand_order"]
    selector = primary["selector"]
    if order["fxc_sha256"] != digest(raw) or order["fxc_sha256"] != primary["rebuilt_sha256"]:
        raise ToolchainError(f"{selector}: mismatched operand order inputs")
    emitted = apply(raw, tuple(map(tuple, order["swaps"])))
    if emitted.splits != order["splits"] or digest(emitted.bytecode) != row["rebuilt_sha256"]:
        raise ToolchainError(f"{selector}: emitted bytes changed since validation")
    return emitted.bytecode


def _candidates(primary):
    if "restored" in primary:
        row = primary["restored"]
        if (row["status"] not in SUCCESS - {"conditional"}
                or not row["ordered_only"] or row["assumptions"]):
            raise ToolchainError("ordered output lacks a proof without swaps")
        common = ("selector", "original_sha256", "source_sha256", "compiler_flags", "profile")
        if (row["operand_order"]["fxc_sha256"] != primary["rebuilt_sha256"]
                or any(primary[k] != row[k] for k in common)):
            raise ToolchainError(f"{primary['selector']}: mismatched operand order inputs")
    yield primary, "devices"
    if "restored" in primary:
        yield primary["restored"], "restored_devices"


def _harness_key(harness):
    root = Path(__file__).parent
    scripts = ("iteration_devices.py", "gpu_fuzz.py", "material_fixture.py", "game_samplers.py",
               "reflect.py", "recipes/common.py", "hlsl.py", "features.py", "slice_hlsl.py",
               "specialize_calls.py")
    fixtures = {p.name: digest(p.read_bytes()) for p in (root / "recipes/assets").glob("*.hlsl")
                if p.name.endswith(("_fixture.hlsl", "_varyings.hlsl"))}
    return key(digest(harness.read_bytes()), fixtures,
               {name: digest((root / name).read_bytes()) for name in scripts})


def test_devices(store, corpus, manifest, rows, versions, device, cases, shared, preview, semantic,
                 progress: Progress | None = None, game_samplers: str | None = None, jobs: int = 1):
    harness = repository_root() / "build/gpu_diff/sm-gpu-diff.exe"
    if not harness.is_file():
        raise ToolchainError("run scripts/build-gpu-harness.ps1 to enable device checks")
    executable = _harness_key(harness)
    summary = Counter()
    devices = ["warp", "hardware"] if device == "both" else [device]
    total = len(devices) * (len(rows) + sum("restored" in row for row in rows))
    identities = {name: _identity(harness, name == "warp", game_samplers) for name in devices}
    exported = {}
    if preview:
        exported = {r["selector"]: r["source"] for r in
                    json.loads((preview / "index.json").read_bytes())["shaders"]}

    def collect(row, outputs, name, token, job=None, *, result=None):
        hit = job is None
        if not hit:
            report = job.result()
            if (report["baseline_dxbc_sha256"] != row["original_sha256"]
                    or report["candidate_dxbc_sha256"] != row["rebuilt_sha256"]):
                raise ToolchainError(f"{row['selector']}: device inputs changed since validation")
            result = report["comparison"]
        if result.get("adapter") != identities[name]["adapter"] or result.get("driver") != name:
            raise ToolchainError("adapter changed during testing")
        verify_samplers(result, game_samplers)
        if result["passed"] and (
            not result.get("bitwise") or result.get("tested_cases") != cases
            or not result.get("compared_values")
            or result.get("exact_values") != result["compared_values"]
        ):
            raise ToolchainError(f"{row['selector']}: incomplete bitwise comparison")
        if not result["passed"]:
            summary["failed"] += 1
        elif not hit and token is not None:
            store.write("device", token, result)
        summary["hits" if hit else "executed"] += 1
        outputs[name] = {"cached": hit, "comparison": result}
        if progress:
            progress("compared on devices", summary["hits"] + summary["executed"] + summary["skipped"], total)

    # Keep SQLite on the calling thread. Only immutable program inputs cross
    # to the harness workers. Bound the outstanding bytes even on full runs.
    pending = deque()
    workers = min(4, jobs)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for primary in rows:
            if primary["status"] not in SUCCESS:
                summary["skipped"] += len(devices)
                continue
            selector, module = primary["selector"], primary["source_name"]
            vertex, shader = select_fuzz_shader(manifest, module, selector)
            if vertex:
                Source.read(corpus, vertex, "")
            if shader["dxbc_sha256"] != primary["original_sha256"]:
                raise ToolchainError(f"{selector}: original DXBC changed since validation")
            raw = None
            for row, field in _candidates(primary):
                primary[field] = {}
                candidate = None
                for name, info in identities.items():
                    token = None
                    result = None
                    # An unknown driver version cannot authorize cross-run reuse.
                    if store is not None and not info["id"].endswith("-0"):
                        token = key(versions[0], executable, info, name, game_samplers, SEED, cases,
                                    module, selector, primary["rebuilt_sha256"], row["original_sha256"],
                                    row["rebuilt_sha256"], shader["defines"], shader.get("semantic_execution"),
                                    vertex and vertex["dxbc_sha256"])
                        result = store.read("device", token)
                    if result is not None:
                        collect(row, primary[field], name, token, result=result)
                        continue
                    if raw is None:
                        raw = _compiler_bytes(store, versions, primary, shader, corpus, shared,
                                              preview, semantic, exported, summary)
                    if candidate is None:
                        candidate = raw
                        if row is not primary:
                            candidate = _ordered_bytes(raw, primary, row)
                            summary["emitted"] += 1
                    job = pool.submit(
                        compare_shader, corpus, vertex, shader, candidate, cases=cases, seed=SEED,
                        harness=harness, warp=name == "warp", bitwise=True, game_samplers=game_samplers,
                    )
                    pending.append((row, primary[field], name, token, job))
                    if len(pending) >= 2 * workers:
                        collect(*pending.popleft())
        while pending:
            collect(*pending.popleft())
    return {**summary, "cases": cases, "seed": SEED, "adapters": identities}
