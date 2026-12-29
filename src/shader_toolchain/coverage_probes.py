"""Check observable shader paths with temporary in-memory edits."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable, Iterator
from pathlib import Path

from .gpu_fuzz import fuzz_semantic_shader
from .materialize import expand_semantic_records
from .reconstruct import ToolchainError, verify_output


Probe = tuple[str, str, str, str]  # label, selector, original text, replacement
CASCADE = {
    "packed_encode": "return 0.123456791;",
    "packed_decode": "return float3(16384.0, 8192.0, 4096.0);",
    "cascade_contribution": (
        "result.indirect = float3(16384.0, 8192.0, 4096.0); "
        "result.weight = 2048.0; return result;"
    ),
    "cascade_accumulate": (
        "accumulatedIndirect = float3(16384.0, 8192.0, 4096.0); "
        "accumulatedWeight = 2048.0; return;"
    ),
    "cascade_perimeter": (
        "result.indirect = float3(16384.0, 8192.0, 4096.0); "
        "result.weight = 2048.0; return result;"
    ),
    "bilateral_weights": "return float4(16384.0, 8192.0, 4096.0, 2048.0);",
    "far_depth_exit": "return float2(0.25, 0.75);",
}
PASS_CANARIES = {
    "PS_FINAL": ("final_resolve", "return float2(0.25, 0.75);"),
    "PS_DOWN_RES": ("downsample", "return float2(0.25, 0.75);"),
    "default": ("parent_upscale", "return float2(0.25, 0.75);"),
}
VOLUMETRIC = {
    "cone_mask": "radiance = float3(16384.0, 8192.0, 4096.0);",
    "cone_intersection": "return float3(16384.0, 8192.0, 4096.0);",
    "cone_march": "return float3(16384.0, 8192.0, 4096.0);",
    "cone_cookie": "attenuation += 16384.0;",
    "cone_shadow": "attenuation += 16384.0;",
}


def marker_probes(module: str, records: list[dict]) -> Iterator[Probe]:
    """Visit every cascade pass and both volumetric quality levels."""
    expected = {"ssgi_cascade": 4, "post_volumetric": 2}.get(module)
    if expected is None:
        return
    pixels = [s for s in records if s["stage"] == "pixel"]
    if len(pixels) != expected:
        raise ToolchainError(f"expected {expected} {module} pixel selectors, found {len(pixels)}")
    for shader in pixels:
        if module == "ssgi_cascade":
            flag = next(
                (k for k in ("PS_FINAL", "PS_DOWN_RES") if k in shader["defines"]), "default",
            )
            name, code = PASS_CANARIES[flag]
            markers = {**CASCADE, name: code}
        else:
            markers = VOLUMETRIC
        for label, statement in markers.items():
            marker = f"// SM_COVERAGE_CANARY: {label}"
            yield label, shader["selector"], marker, f"{marker}\n    {statement}"


def check_probes(
    corpus: Path, manifest: dict, cases: int, warp: bool, module: str,
    edits: Iterable[Probe] = (),
) -> list[dict]:
    """Require a passing unmodified shader before accepting any detected edit."""
    records = [s for s in manifest["shaders"] if s["source_name"] == module]
    probes = [*edits, *marker_probes(module, records)]
    if not probes:
        raise ToolchainError(f"missing probes for {module}")
    sources = expand_semantic_records(corpus, records)
    checked = set()
    results = []
    for label, selector, original, edit in probes:
        options = dict(
            source_name=module, pixel_selector=selector, cases=cases, warp=warp,
            verify_corpus=False, manifest=manifest, expanded_sources=sources,
        )
        if selector not in checked:
            baseline = fuzz_semantic_shader(corpus, **options)["comparison"]
            if not baseline["passed"] or baseline["tested_cases"] != cases:
                raise ToolchainError(f"{selector} fails before the {label} probe")
            checked.add(selector)
        report = fuzz_semantic_shader(corpus, source_replacements={original: edit}, **options)
        comparison = report["comparison"]
        reached = not comparison["passed"]
        replay = comparison.get("replay")
        if reached and replay and (
            replay["baseline_changed_values"] or replay["candidate_changed_values"]
            or not replay["pair_differing_values"]
        ):
            raise ToolchainError(f"{selector} {label} probe is unstable on replay: {replay}")
        results.append({
            "module": module, "selector": selector, "path": label, "reached": reached,
            "first_case": comparison.get("failed_case"),
            "max_absolute_error": comparison["max_absolute_error"],
            "differing_values": comparison.get("differing_values", 0),
        })
        print(f"{'REACHED' if reached else 'MISSED '} {selector} {label}", flush=True)
    return results


def check_canaries(module: str) -> int:
    """Preserve the focused scripts' command line and report format."""
    parser = argparse.ArgumentParser(description=f"Check {module} path coverage")
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--cases", type=int, default=256)
    parser.add_argument("--warp", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    verify_output(args.corpus, verify_hlsl_fingerprints=False)
    manifest = json.loads((args.corpus / "manifest.json").read_text(encoding="utf-8"))
    results = [
        {"selector": r["selector"], "branch": r["path"], "reached": r["reached"],
         "differing_values": r["differing_values"]}
        for r in check_probes(args.corpus, manifest, args.cases, args.warp, module)
    ]
    passed = all(row["reached"] for row in results)
    summary = {"passed": passed, "cases": args.cases, "results": results}
    rendered = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(rendered, encoding="utf-8", newline="\n")
    if not passed:
        print(rendered, end="")
        return 2
    print(f"PASS all {module} coverage canaries reached")
    return 0
