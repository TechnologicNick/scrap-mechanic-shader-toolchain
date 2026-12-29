"""Compare value dependencies of original and recompiled SM5 output lanes."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

from shader_toolchain.dataflow import TraceComparison, compare_traces
from shader_toolchain.materialize import (
    expand_semantic_records,
    select_semantic_record,
    semantic_records,
)
from shader_toolchain.recipes.common import semantic_worker_count
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.reflect import ShaderReflector, abi_differences
from shader_toolchain.sbc import D3DCompiler


@cache
def _worker() -> tuple[D3DCompiler, ShaderReflector]:
    return D3DCompiler(), ShaderReflector()


def compare(path: Path, shader: dict, source: str) -> tuple[list[str], TraceComparison]:
    compiler, reflector = _worker()
    original = path.read_bytes()
    candidate = compiler.compile_variant(source, shader)
    fields = abi_differences(reflector.abi(original), reflector.abi(candidate))
    return fields, compare_traces(original, candidate, compiler)


def check_one(job: tuple[Path, dict, str]) -> dict:
    path, shader, source = job
    row = {k: shader[k] for k in ("source_name", "stage", "selector", "entry_point")}
    try:
        fields, traces = compare(path, shader, source)
    except (OSError, RuntimeError, ValueError) as error:
        return {**row, "passed": False, "error": str(error)}
    return {
        **row, "passed": traces.matches and not fields,
        "abi_differences": fields, "changed_lanes": traces.changed,
        "lane_count": len(traces.lanes),
        "original_loops": traces.before.loops, "candidate_loops": traces.after.loops,
    }


def batch(args: argparse.Namespace) -> int:
    # Each worker owns a compiler and a value graph. Expand shared headers
    # once per module and release the graphs in the workers after comparison.
    rows = []
    jobs = args.jobs if args.jobs is not None else semantic_worker_count(8)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for name in args.module:
            records = semantic_records(args.corpus, name)
            selected = [
                s for s in records
                if s["stage"] in ("pixel", "vertex")
                and (not args.stage or args.stage == s["stage"])
                and all(flag in s["defines"] for flag in args.define or [])
            ]
            if not selected:
                raise ToolchainError(f"{name} has no matching SM5 vertex or pixel shaders")
            sources = expand_semantic_records(args.corpus, records)
            work = (
                (args.corpus / s["dxbc_path"], s, sources[s["selector"]])
                for s in selected
            )
            results = list(pool.map(check_one, work, chunksize=4))
            failures = [r for r in results if not r["passed"]]
            loops = sum(bool(r.get("original_loops") or r.get("candidate_loops")) for r in results)
            print(f"{name} matched {len(results) - len(failures)}/{len(results)}, "
                  f"{loops} with two-iteration loop traces", flush=True)
            for row in failures[:args.limit]:
                print("  ", row["selector"], row.get("error") or {
                    field: row[field] for field in (
                        "abi_differences", "changed_lanes", "original_loops", "candidate_loops"
                    )
                })
            rows.extend(results)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    return 0 if all(row["passed"] for row in rows) else 2


def inspect_one(args: argparse.Namespace) -> int:
    records = semantic_records(args.corpus, args.module[0])
    shader = select_semantic_record(
        records, selector=args.selector, required_defines=args.define
    )
    if shader["stage"] not in ("vertex", "pixel"):
        raise ToolchainError("only SM5 vertex and pixel shaders are supported")
    selector = shader["selector"]
    source = expand_semantic_records(args.corpus, records, selector=selector)[selector]
    fields, traces = compare(args.corpus / shader["dxbc_path"], shader, source)
    graph, before, after = traces.graph, traces.before, traces.after
    print(selector, shader["stage"], shader["entry_point"])
    if fields:
        print("Changed ABI fields", ", ".join(fields))
    if before.loops or after.loops:
        print(f"Mask loops (original {before.loops}, recompiled {after.loops}). "
              "Traced up to two iterations per loop.")
    if args.lane and args.lane not in traces.lanes:
        raise ToolchainError("available lanes " + ", ".join(traces.lanes))
    producers = {}
    for lane in [args.lane] if args.lane else traces.lanes:
        left = before.outputs.get(lane, graph.undefined)
        right = after.outputs.get(lane, graph.undefined)
        print(f"  {lane:<24} {'same' if left == right else 'changed'}")
        if args.lane:
            print("    original  ", graph.format(left))
            print("    recompiled", graph.format(right))
        for pair in graph.differences(left, right):
            producers.setdefault(pair, lane)
    for (a, b), lane in list(producers.items())[:args.limit]:
        print(f"\n{lane}\n  - {graph.format(a)}\n  + {graph.format(b)}")
    if len(producers) > args.limit:
        print(f"{len(producers) - args.limit} additional producer differences")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("module", nargs="+")
    parser.add_argument("--selector")
    parser.add_argument("--define", action="append")
    parser.add_argument("--lane", help="trace one component, e.g. SV_TARGET0.x or discard0")
    parser.add_argument("--limit", type=int, default=8, help="maximum producer pairs or failures")
    parser.add_argument("--all", action="store_true", help="check all matching variants")
    parser.add_argument("--stage", choices=("vertex", "pixel"))
    parser.add_argument("--jobs", type=int)
    parser.add_argument("--report", type=Path, help="write all per-variant results as JSON")
    args = parser.parse_args()
    if args.all and (args.selector or args.lane):
        parser.error("--selector and --lane require a single variant")
    if not args.all and (
        len(args.module) != 1 or args.stage or args.jobs is not None or args.report
    ):
        parser.error("multiple modules, --stage, --jobs and --report require --all")
    if args.jobs is not None and not 1 <= args.jobs <= 61:
        parser.error("--jobs must be between 1 and 61")
    try:
        return batch(args) if args.all else inspect_one(args)
    except (ToolchainError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
