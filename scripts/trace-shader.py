"""Compare value dependencies of original and recompiled SM5 output lanes."""

from __future__ import annotations

import argparse
from pathlib import Path

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.materialize import (
    expand_semantic_records,
    select_semantic_record,
    semantic_records,
)
from shader_toolchain.reflect import ShaderReflector, abi_differences
from shader_toolchain.sbc import D3DCompiler


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("module")
    parser.add_argument("--selector")
    parser.add_argument("--define", action="append")
    parser.add_argument("--lane", help="trace one component, e.g. SV_TARGET0.x or discard0")
    parser.add_argument("--limit", type=int, default=8, help="maximum producer pairs to print")
    args = parser.parse_args()
    records = semantic_records(args.corpus, args.module)
    shader = select_semantic_record(
        records, selector=args.selector, required_defines=args.define
    )
    if shader["stage"] not in ("vertex", "pixel"):
        parser.error("only SM5 vertex and pixel shaders are supported")
    selector = shader["selector"]
    source = expand_semantic_records(args.corpus, records, selector=selector)[selector]
    compiler = D3DCompiler()
    original = (args.corpus / shader["dxbc_path"]).read_bytes()
    candidate = compiler.compile_variant(source, shader)
    reflector = ShaderReflector()
    changed = abi_differences(reflector.abi(original), reflector.abi(candidate))
    if changed:
        print("Changed ABI fields", ", ".join(changed))

    graph = ValueGraph()
    try:
        before, after = [
            graph.trace(compiler.to_assembly(code, hex_literals=True).decode("utf-8"))
            for code in (original, candidate)
        ]
    except ValueError as error:
        parser.error(str(error))
    print(selector, shader["stage"], shader["entry_point"])
    if before.loops or after.loops:
        print(f"Mask loops (original {before.loops}, recompiled {after.loops}). "
              "Only the first iteration is traced.")
    lanes = sorted(before.outputs.keys() | after.outputs.keys())
    if args.lane and args.lane not in lanes:
        parser.error("available lanes " + ", ".join(lanes))
    producers = {}
    for lane in [args.lane] if args.lane else lanes:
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


if __name__ == "__main__":
    raise SystemExit(main())
