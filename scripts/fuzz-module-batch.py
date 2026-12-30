"""Compare a range of selectors or whole semantic modules with recovered DXBC."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from shader_toolchain.cli import add_game_samplers, add_source_options
from shader_toolchain.gpu_fuzz import fuzz_semantic_shader
from shader_toolchain.library import open_library
from shader_toolchain.materialize import expand_semantic_records
from shader_toolchain.proof.solver import SUCCESS
from shader_toolchain.reconstruct import ToolchainError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("module", nargs="+")
    parser.add_argument("--start", type=int, default=0, help="zero-based offset per module")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--count", type=int, default=10)
    size.add_argument(
        "--all", action="store_true", help="all remaining selectors, including vertex shaders"
    )
    parser.add_argument("--cases", type=int, default=256)
    parser.add_argument("--seed", type=lambda value: int(value, 0), default=0x534D465841413031)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--stage", choices=("vertex", "pixel", "compute"))
    parser.add_argument("--bitwise", action="store_true", help="require identical readback bits")
    parser.add_argument("--prove", action="store_true", help="require a proof for each tested program")
    parser.add_argument("--restore-order", action="store_true",
                        help="also restore operand order and test the verified ordered program")
    add_source_options(parser)
    add_game_samplers(parser)
    device = parser.add_mutually_exclusive_group()
    device.add_argument("--warp", action="store_true")
    device.add_argument("--driver-defaults", action="store_true")
    parser.add_argument("--report", type=Path, help="save per-selector results as JSON")
    args = parser.parse_args()
    if min(args.cases, args.jobs, args.count) <= 0 or args.start < 0:
        parser.error("cases, jobs and count must be positive and start must be non-negative")
    if len(set(args.module)) != len(args.module):
        parser.error("each module can be selected once")
    manifest = json.loads((args.corpus / "manifest.json").read_text(encoding="utf-8"))
    library = open_library(manifest["shaders"], library=args.library, shared=args.shared)
    results = []
    for name in args.module:
        records = [s for s in manifest["shaders"] if s["source_name"] == name]
        selectors = [
            s for s in records
            if (s["stage"] == args.stage if args.stage else args.all or s["stage"] != "vertex")
            and (library is None or s["selector"] in library)
        ]
        stop = None if args.all else args.start + args.count
        selected = selectors[args.start:stop]
        if not selected:
            parser.error(f"{name} has no shaders in the requested range")
        semantic = [s for s in records if s.get("semantic_hlsl_path")]
        if not all(s.get("semantic_hlsl_path") for s in selected):
            parser.error(f"{name} includes a shader without a semantic source")
        # A single selector can be cheaper than expanding a whole large module.
        if library:
            sources = {s["selector"]: library.read(s["selector"]) for s in selected}
        else:
            sources = expand_semantic_records(args.corpus, semantic) if len(selected) > 1 else None

        def run(shader: dict) -> dict:
            row = {k: shader[k] for k in ("source_name", "stage", "selector")}
            try:
                report = fuzz_semantic_shader(
                    args.corpus, source_name=name, pixel_selector=shader["selector"],
                    cases=args.cases, seed=args.seed, warp=args.warp, verify_corpus=False,
                    driver_defaults=args.driver_defaults, bitwise=args.bitwise,
                    game_samplers=args.game_samplers,
                    prove=args.prove, restore_order=args.restore_order,
                    manifest=manifest, expanded_sources=sources,
                )
                if report["baseline_dxbc_sha256"] != shader["dxbc_sha256"]:
                    raise ToolchainError("the baseline DXBC differs from the manifest")
                comparison = report["comparison"]
                passed = comparison["passed"] and comparison["tested_cases"] == args.cases
                if args.bitwise and passed and (
                    not comparison.get("bitwise") or not comparison.get("compared_values")
                    or comparison.get("exact_values") != comparison["compared_values"]
                ):
                    raise ToolchainError("incomplete bitwise comparison")
                if args.prove or args.restore_order:
                    proof = report["validation"]
                    if (proof["original_sha256"] != report["baseline_dxbc_sha256"]
                            or proof["rebuilt_sha256"] != report["candidate_dxbc_sha256"]):
                        raise ToolchainError("validation does not describe the tested DXBC")
                    row["validation"] = proof
                    if "fxc_validation" in report:
                        row["fxc_validation"] = report["fxc_validation"]
                    if proof["status"] not in SUCCESS or (
                        args.restore_order and (proof["status"] == "conditional" or proof["assumptions"])
                    ):
                        passed = False
                        print(f"UNPROVED {name} {shader['selector']} {proof['status']}", flush=True)
                if not comparison["passed"] or comparison["tested_cases"] != args.cases:
                    case = comparison.get("failed_case", "?")
                    output = comparison.get("worst_output") or comparison.get("failed_semantic")
                    replay = comparison.get("replay", {})
                    print(
                        f"FAIL {name} {shader['selector']} case={case} output={output} "
                        f"max_ulp={comparison.get('max_ulp_error')} replay={replay}", flush=True,
                    )
                return {
                    **row, "passed": passed, "comparison": comparison,
                    "baseline_dxbc_sha256": report["baseline_dxbc_sha256"],
                    "candidate_dxbc_sha256": report["candidate_dxbc_sha256"],
                }
            except (OSError, RuntimeError, ValueError) as error:
                print(f"ERROR {name} {shader['selector']} {error}", flush=True)
                return {**row, "passed": False, "error": str(error)}

        with ThreadPoolExecutor(max_workers=args.jobs) as executor:
            rows = []
            for row in executor.map(run, selected):
                rows.append(row)
                if len(rows) % 100 == 0:
                    print(f"{name} {len(rows)}/{len(selected)}", flush=True)
        passed = sum(r["passed"] for r in rows)
        values = sum(r.get("comparison", {}).get("compared_values", 0) for r in rows)
        print(
            f"{'PASS' if passed == len(rows) else 'FAIL'} {name} selectors {args.start + 1}-"
            f"{args.start + len(rows)} matched={passed} values={values}", flush=True,
        )
        results.extend(rows)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 0 if all(row["passed"] for row in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
