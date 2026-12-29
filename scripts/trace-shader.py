"""Compare SM5 output lanes, compute memory effects and synchronization."""

from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

from shader_toolchain.dataflow import TraceComparison, compare_traces
from shader_toolchain.hlsl import SharedModule
from shader_toolchain.library import SourceLibrary
from shader_toolchain.materialize import (
    expand_semantic_records,
    select_semantic_record,
)
from shader_toolchain.recipes.common import semantic_worker_count
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


@cache
def _worker() -> tuple[D3DCompiler, ShaderReflector]:
    return D3DCompiler(), ShaderReflector()


def compare(path: Path, shader: dict, source: str) -> tuple[list[str], TraceComparison]:
    compiler, reflector = _worker()
    original = path.read_bytes()
    if hashlib.sha256(original).hexdigest() != shader.get("dxbc_sha256"):
        raise ToolchainError(f"{shader['selector']}: original DXBC differs from the manifest")
    candidate = compiler.compile_variant(source, shader)
    fields = reflector.runtime_differences(original, candidate)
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
        "loop_values": traces.loop_values, "changed_loop_tests": traces.changed_loops,
    }


def sources_for(args: argparse.Namespace, name: str, selected: list[dict]) -> dict[str, str]:
    if args.library:
        return {s["selector"]: args.library.read(s["selector"]) for s in selected}
    if args.shared:
        module = SharedModule.read(args.shared, name)
        return {s["selector"]: module.compiler_source(s["defines"]) for s in selected}
    key = selected[0]["selector"] if len(selected) == 1 else None
    return expand_semantic_records(args.corpus, args.records[name], selector=key)


def batch(args: argparse.Namespace) -> int:
    # Each worker owns a compiler and a value graph. Expand shared headers
    # once per module and release the graphs in the workers after comparison.
    rows = []
    jobs = args.jobs if args.jobs is not None else semantic_worker_count(8)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for name in args.module:
            records = args.records[name]
            selected = [
                s for s in records
                if (not args.stage or args.stage == s["stage"])
                and all(flag in s["defines"] for flag in args.define or [])
            ]
            if not selected:
                raise ToolchainError(f"{name} has no matching SM5 shaders")
            sources = sources_for(args, name, selected)
            work = (
                (args.corpus / s["dxbc_path"], s, sources[s["selector"]])
                for s in selected
            )
            results = list(pool.map(check_one, work, chunksize=4))
            failures = [r for r in results if not r["passed"]]
            loops = sum(bool(r.get("original_loops") or r.get("candidate_loops")) for r in results)
            print(f"{name} matched {len(results) - len(failures)}/{len(results)}, "
                  f"{loops} with loop recurrences", flush=True)
            for row in failures[:args.limit]:
                print("  ", row["selector"], row.get("error") or {
                    field: row[field] for field in (
                        "abi_differences", "changed_lanes", "original_loops", "candidate_loops",
                        "changed_loop_tests",
                    )
                })
            rows.extend(results)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    return 0 if all(row["passed"] for row in rows) else 2


def inspect_one(args: argparse.Namespace) -> int:
    records = args.records[args.module[0]]
    shader = select_semantic_record(
        records, selector=args.selector, required_defines=args.define
    )
    selector = shader["selector"]
    source = sources_for(args, args.module[0], [shader])[selector]
    fields, traces = compare(args.corpus / shader["dxbc_path"], shader, source)
    graph, before, after = traces.graph, traces.before, traces.after
    print(selector, shader["stage"], shader["entry_point"])
    if fields:
        print("Changed ABI fields", ", ".join(fields))
    if before.loops or after.loops:
        print(f"Loops (original {before.loops}, recompiled {after.loops}). "
              f"Compared {traces.loop_values} distinct loop-carried values.")
        for index in traces.changed_loops[:args.limit]:
            print(f"  changed loop test [{index}]")
            for label, program in (("original", before), ("recompiled", after)):
                if index < len(program.loop_tests):
                    print(f"    {label:<10}", graph.format(program.loop_tests[index]))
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
    return 0 if traces.matches and not fields else 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("module", nargs="*")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--library", type=Path, help="trace standalone files from sm-shaders export")
    inputs.add_argument(
        "--shared", type=Path, metavar="DIR",
        help="compile shared modules directly from DIR with the original definitions and entry points",
    )
    parser.add_argument("--selector")
    parser.add_argument("--define", action="append")
    parser.add_argument("--lane", help="inspect one result, e.g. SV_TARGET0.x, discard0, u0 or g0")
    parser.add_argument("--limit", type=int, default=8, help="maximum producer pairs or failures")
    parser.add_argument("--all", action="store_true", help="check all matching variants")
    parser.add_argument("--stage", choices=("vertex", "pixel", "compute"))
    parser.add_argument("--jobs", type=int)
    parser.add_argument("--report", type=Path, help="write all per-variant results as JSON")
    args = parser.parse_args()
    if args.all and (args.selector or args.lane):
        parser.error("--selector and --lane require a single variant")
    if not args.all and (
        len(args.module) > 1 or args.stage or args.jobs is not None or args.report
    ):
        parser.error("multiple modules, --stage, --jobs and --report require --all")
    if args.jobs is not None and not 1 <= args.jobs <= 61:
        parser.error("--jobs must be between 1 and 61")
    if not args.all and not args.module:
        parser.error("select a module or use --all")
    try:
        manifest = json.loads((args.corpus / "manifest.json").read_text(encoding="utf-8"))
        args.records = {}
        if args.library:
            args.library = SourceLibrary(args.library, manifest["shaders"])
        for shader in manifest["shaders"]:
            if not shader.get("semantic_hlsl_path"):
                continue
            if args.library and shader["selector"] not in args.library:
                continue
            args.records.setdefault(shader["source_name"], []).append(shader)
        if not args.module:
            args.module = sorted(
                name for name, records in args.records.items()
                if any((not args.stage or s["stage"] == args.stage)
                       and all(f in s["defines"] for f in args.define or []) for s in records)
            )
        if not args.module or any(m not in args.records for m in args.module):
            raise ToolchainError("no matching semantic records for the requested modules")
        for records in args.records.values():
            records.sort(key=lambda s: s["selector"])
        return batch(args) if args.all else inspect_one(args)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
