"""Opt-in, incremental D3D11 bit comparisons for the development loop."""
from __future__ import annotations

import json
import os
import subprocess
from collections import Counter
from pathlib import Path

from .artifacts import digest, key
from .game_samplers import verify_samplers
from .gpu_fuzz import fuzz_semantic_shader, select_fuzz_shader
from .hlsl import SharedModule, resolve_local_includes
from .progress import Progress
from .proof.batch import Source
from .proof.solver import SUCCESS
from .reconstruct import ToolchainError, repository_root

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


def test_devices(store, corpus, manifest, rows, versions, device, cases, shared, preview, semantic,
                 progress: Progress | None = None, game_samplers: str | None = None):
    harness = repository_root() / "build/gpu_diff/sm-gpu-diff.exe"
    if not harness.is_file():
        raise ToolchainError("run scripts/build-gpu-harness.ps1 to enable device checks")
    executable = key(digest(harness.read_bytes()), digest(Path(__file__).read_bytes()),
                     digest(Path(__file__).with_name("gpu_fuzz.py").read_bytes()),
                     {p.name: digest(p.read_bytes()) for p in
                      (Path(__file__).parent / "recipes/assets").glob("*_fixture.hlsl")})
    summary = Counter()
    devices = ["warp", "hardware"] if device == "both" else [device]
    total = len(devices) * (len(rows) + sum("restored" in row for row in rows))
    identities = {name: _identity(harness, name == "warp", game_samplers) for name in devices}
    exported = {}
    if preview:
        exported = {r["selector"]: r["source"] for r in
                    json.loads((preview / "index.json").read_bytes())["shaders"]}
    for primary, row, field in _candidates(rows):
        if primary["status"] not in SUCCESS:
            summary["skipped"] += len(devices)
            continue
        ordered = row is not primary
        if ordered and (row["status"] not in SUCCESS - {"conditional"} or row["assumptions"]):
            raise ToolchainError("ordered output lacks a proof without swaps")
        selector, module = row["selector"], row["source_name"]
        vertex, shader = select_fuzz_shader(manifest, module, selector)
        if vertex:
            Source.read(corpus, vertex, "")
        primary[field] = {}
        expanded = None
        for name, info in identities.items():
            token = key(versions and versions[0], executable, info, name, game_samplers, SEED, cases, module, selector,
                        primary["rebuilt_sha256"], row["original_sha256"], row["rebuilt_sha256"],
                        shader["defines"], shader.get("semantic_execution"),
                        vertex and vertex["dxbc_sha256"])
            # Unknown driver version cannot authorize any cross-run reuse.
            reusable = store is not None and not info["id"].endswith("-0")
            result = store.read("device", token) if reusable else None
            hit = result is not None
            if not hit:
                if expanded is None:
                    if preview:
                        path = preview / exported[selector]
                        expanded = {selector: resolve_local_includes(
                            path.read_text(encoding="utf-8"), path, preview
                        )}
                    elif shared:
                        expanded = {selector: SharedModule.read(shared, module).compiler_source(shader["defines"])}
                    elif semantic:
                        from .iteration import _bodies
                        expanded = _bodies(SharedModule.read(semantic, module), [shader], False)
                report = fuzz_semantic_shader(
                    corpus, source_name=module, pixel_selector=selector, cases=cases, seed=SEED,
                    harness=harness, warp=name == "warp", bitwise=True, verify_corpus=False,
                    game_samplers=game_samplers,
                    manifest=manifest, expanded_sources=expanded, restore_order=ordered,
                )
                fxc = report.get("fxc_validation", {}).get("rebuilt_sha256")
                if (report["baseline_dxbc_sha256"] != row["original_sha256"]
                        or report["candidate_dxbc_sha256"] != row["rebuilt_sha256"]
                        or ordered and fxc != primary["rebuilt_sha256"]):
                    raise ToolchainError(f"{selector}: device inputs changed since validation")
                result = report["comparison"]
                if result.get("adapter") != info["adapter"]:
                    raise ToolchainError("adapter changed during testing")
                if result["passed"] and (
                    not result.get("bitwise") or result.get("tested_cases") != cases
                    or not result.get("compared_values")
                    or result.get("exact_values") != result["compared_values"]
                ):
                    raise ToolchainError(f"{selector}: incomplete bitwise comparison")
                if result["passed"] and reusable:
                    store.write("device", token, result)
            verify_samplers(result, game_samplers)
            summary["hits" if hit else "executed"] += 1
            if not result["passed"]:
                summary["failed"] += 1
            primary[field][name] = {"cached": hit, "comparison": result}
            if progress:
                progress("compared on devices", summary["hits"] + summary["executed"], total)
    return {**summary, "cases": cases, "seed": SEED, "adapters": identities}


def _candidates(rows):
    for primary in rows:
        yield primary, primary, "devices"
        if "restored" in primary:
            yield primary, primary["restored"], "restored_devices"
