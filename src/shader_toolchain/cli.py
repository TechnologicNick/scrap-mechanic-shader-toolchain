"""Command-line interface for the Scrap Mechanic shader toolchain."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .build import build_cache
from .compare import compare_caches
from .export import archive_sources, export_library
from .game_samplers import FILTERS
from .gpu_fuzz import fuzz_semantic_shader, select_fuzz_shader
from .library import open_library
from .materialize import filter_semantic_records, materialize_semantic_variant, semantic_records
from .progress import report_progress
from .reconstruct import ToolchainError, reconstruct, verify_output
from .sbc import FormatError


def add_source_options(parser: argparse.ArgumentParser) -> None:
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument(
        "--library", type=Path, metavar="DIR", help="read standalone files from sm-shaders export",
    )
    inputs.add_argument(
        "--shared", type=Path, metavar="DIR",
        help="compile shared modules from DIR with the original definitions and entry points",
    )


def add_game_samplers(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--game-samplers", choices=FILTERS,
        help="bind the renderer's sampler table with this s3 texture filtering setting",
    )


def add_selector(parser: argparse.ArgumentParser, description: str = "select one shader") -> None:
    def normalize(value: str) -> str:
        key = value.upper().removeprefix("SM_SHADER_")
        if len(key) != 16 or any(c not in "0123456789ABCDEF" for c in key):
            raise argparse.ArgumentTypeError("expected a 16-digit hex ID, optionally prefixed with SM_SHADER_")
        return "SM_SHADER_" + key

    parser.add_argument("--selector", type=normalize, metavar="ID",
                        help=f"{description} by 16-digit hex ID or full SM_SHADER_ selector")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sm-shaders",
        description="Reconstruct, read and verify Scrap Mechanic shader caches on Windows.",
        epilog="Try sm-shaders reconstruct shaders.sbc output --no-decompilers",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="incremental development checks for shared shaders")
    check.add_argument("modules", nargs="*", help="module names (default all)")
    check.add_argument("--corpus", type=Path, default=Path("output"))
    check.add_argument("--assets-ref", metavar="COMMIT",
                       help="overlay tracked HLSL asset edits relative to the corpus revision")
    check.add_argument("--shared", type=Path, help="compile a shared tree directly through FXC")
    add_selector(check)
    check.add_argument("--cache", type=Path, default=Path("build/iteration.sqlite3"))
    check.add_argument("--report", type=Path, help="write a new development report")
    check.add_argument("--quick", type=int, nargs="?", const=12, metavar="N",
                       help="sample N permutations per module plus prior failures (default 12)")
    check.add_argument("--release", type=Path, metavar="DIR",
                       help="fresh whole-module checks, both devices, viewer and HLSL ZIP")
    check.add_argument("--strict", action="store_true", help="require cvc5 as a second solver")
    check.add_argument("--program-exact", action="store_true",
                       help="require matching raw FXC program bytes and runtime interface")
    check.add_argument("--ordered-only", action="store_true", help="reject floating-point swaps")
    check.add_argument("--restore-order", action="store_true",
                       help="also restore operand order and check the emitted program")
    check.add_argument("--timeout-ms", type=int, default=5000)
    check.add_argument("-j", "--jobs", type=int, default=4)
    check.add_argument("--preview", type=Path, help="new offline viewer directory (live with --watch)")
    check.add_argument("--device", choices=("warp", "hardware", "both"),
                       help="also check D3D11 output bits, reusing successful device runs")
    check.add_argument("--cases", type=int, default=64, help="cases per device comparison")
    add_game_samplers(check)
    check.add_argument("--watch", action="store_true", help="keep workers alive and recheck edits")
    reconstruct_parser = commands.add_parser(
        "reconstruct", help="extract and lift shaders.sbc into 80 HLSL modules"
    )
    reconstruct_parser.add_argument("cache", type=Path, help="path to the game's release shaders.sbc")
    reconstruct_parser.add_argument("output", type=Path, help="new directory for the reconstructed files")
    reconstruct_parser.add_argument(
        "--no-decompilers", action="store_true",
        help="use Windows reflection for bindings and skip the raw decompiler output",
    )
    reconstruct_parser.add_argument("--3dmigoto", type=Path, dest="migoto", help="path to cmd_Decompiler.exe")
    reconstruct_parser.add_argument("--dxdecompiler", type=Path, help="path to the fallback DXDecompilerCmd.exe")
    verify_parser = commands.add_parser(
        "verify", help="validate and hash a reconstructed HLSL corpus"
    )
    verify_parser.add_argument("output", type=Path)
    standings = commands.add_parser(
        "standings", help="make an offline index that follows one or more local viewer exports",
    )
    standings.add_argument("output", type=Path, help="new directory for the standings index")
    standings.add_argument(
        "--library", action="append", nargs=2, metavar=("NAME", "DIR"), required=True,
        help="label and directory of an export made with --viewer (repeatable)",
    )
    materialize_parser = commands.add_parser(
        "materialize",
        help="write one semantic permutation without generated selector dispatch",
    )
    materialize_parser.add_argument("corpus", type=Path)
    materialize_parser.add_argument("module")
    materialize_parser.add_argument("output", type=Path, nargs="?")
    add_selector(materialize_parser)
    materialize_parser.add_argument("--stage", choices=("vertex", "pixel", "compute"))
    materialize_parser.add_argument(
        "--split-bindings", action="store_true",
        help="write the material resource layouts to a neighboring .bindings.hlsl include",
    )
    materialize_parser.add_argument(
        "--define",
        dest="defines",
        action="append",
        default=[],
        help="require an exact recovered definition (repeatable)",
    )
    materialize_parser.add_argument(
        "--without", action="append", default=[],
        help="exclude an exact recovered definition (repeatable)",
    )
    materialize_parser.add_argument(
        "--list", action="store_true", help="list selectors instead of writing HLSL"
    )
    export_parser = commands.add_parser(
        "export", help="write standalone HLSL, bindings and a searchable variant index"
    )
    export_parser.add_argument("corpus", type=Path)
    export_parser.add_argument("output", type=Path)
    export_parser.add_argument(
        "-m", "--module", action="append", help="select one module (repeatable, default all)"
    )
    export_parser.add_argument("--stage", choices=("vertex", "pixel", "compute"))
    export_parser.add_argument(
        "--viewer", action="store_true",
        help="add an offline browser with original vs rebuilt DXBC diffs and proofs",
    )
    export_parser.add_argument("-j", "--jobs", type=int, help="compiler and solver processes for --viewer")
    export_parser.add_argument(
        "--ordered-only", action="store_true", help="publish a viewer only if raw FXC passes without operand swaps",
    )
    export_parser.add_argument(
        "--restore-order", action="store_true", help="include separate ordered backend proofs in --viewer",
    )
    export_parser.add_argument(
        "--verify-shared", action="store_true",
        help="include the shared tree and require identical FXC output to each standalone shader",
    )
    export_parser.add_argument(
        "--cvc5", action="store_true", help="independently check the viewer's SMT proofs with cvc5",
    )
    export_parser.add_argument(
        "--probe-fp32", choices=("hardware", "warp", "both"),
        help="include synthetic device measurements in the offline proof viewer",
    )
    export_parser.add_argument(
        "--probe-glass", choices=("hardware", "warp", "both"),
        help="capture frame-first glass alpha comparisons and single-swap controls in an ordered viewer",
    )
    export_parser.add_argument("--harness", type=Path, help="override the D3D11 probe executable")
    export_parser.add_argument(
        "--define", action="append", help="require a recovered definition (repeatable)"
    )
    export_parser.add_argument(
        "--without", action="append", help="exclude a recovered definition (repeatable)"
    )
    archive_parser = commands.add_parser(
        "archive", help="package shared HLSL and its required headers in a source-only ZIP"
    )
    archive_parser.add_argument("corpus", type=Path)
    archive_parser.add_argument("output", type=Path)
    archive_parser.add_argument("-m", "--module", action="append", help="select a module (repeatable)")
    archive_parser.add_argument(
        "--standalone", action="store_true", help="also include each specialized shader and its bindings",
    )
    build_parser = commands.add_parser(
        "build", help="compile an HLSL corpus back into shaders.sbc"
    )
    build_parser.add_argument("corpus", type=Path)
    build_parser.add_argument("output", type=Path)
    add_source_options(build_parser)
    build_parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        help="parallel compiler workers (default: all logical CPUs)",
    )
    build_parser.add_argument(
        "--recompile-all",
        action="store_true",
        help="research mode: send unchanged branches through D3DCompile too",
    )
    build_parser.add_argument(
        "--allow-dxbc-fallback",
        action="store_true",
        help="with --recompile-all, use exact DXBC when compilation fails",
    )
    build_parser.add_argument(
        "--allow-interface-changes",
        action="store_true",
        help="allow edited shaders to change reflected runtime ABI",
    )
    build_parser.add_argument(
        "--strict",
        action="store_true",
        help="deprecated alias for --recompile-all",
    )
    build_parser.add_argument(
        "--ordered-only", action="store_true",
        help="compile every shader and reject any raw FXC output requiring operand swaps",
    )
    build_parser.add_argument(
        "--byte-exact", action="store_true",
        help="compile every shader and require exact FXC program bytes, unpacked DXBC and full SBC SHA-256",
    )
    build_parser.add_argument(
        "--restore-order", action="store_true",
        help="compile every shader and require an ordered proof after optional operand swaps",
    )
    compare_parser = commands.add_parser(
        "compare", help="compare shader assembly and runtime ABI between two caches"
    )
    compare_parser.add_argument("baseline", type=Path)
    compare_parser.add_argument("candidate", type=Path)
    compare_parser.add_argument("--report", type=Path)
    compare_parser.add_argument("--diff-dir", type=Path)
    prove = commands.add_parser(
        "prove", help="recompile HLSL and prove DXBC equivalence for all input words in the SM5 model",
    )
    prove.add_argument("corpus", type=Path)
    prove.add_argument("-m", "--module", action="append", help="select a module (repeatable)")
    add_selector(prove)
    prove.add_argument("--stage", choices=("vertex", "pixel", "compute"))
    prove.add_argument("--define", action="append", help="require an exact definition (repeatable)")
    prove.add_argument("--without", action="append", help="exclude an exact definition (repeatable)")
    add_source_options(prove)
    prove.add_argument("-j", "--jobs", type=int, help="compiler and solver processes (default up to 8)")
    prove.add_argument("--timeout-ms", type=int, default=5000, help="per solver check (default 5000)")
    prove.add_argument(
        "--cvc5", action="store_true",
        help="require checked cvc5 refutations and cross-check saved counterexamples",
    )
    prove.add_argument(
        "--ordered-only", action="store_true",
        help="disable floating-point operand symmetry (memory order is always checked)",
    )
    prove.add_argument(
        "--restore-order", action="store_true",
        help="also emit and strictly verify operand-reordered DXBC for conditional results",
    )
    prove.add_argument("--report", type=Path, help="write all results to a new JSON file")
    prove.add_argument(
        "--evidence", type=Path, metavar="DIR",
        help="save the source, both DXBC files, SMT-LIB queries and results in a new directory",
    )
    prove.add_argument(
        "--proof-tree", action="store_true",
        help="also save Z3 refutations or concrete SMT counterexamples under --evidence",
    )
    replay_parser = commands.add_parser(
        "replay", help="recompile and re-prove a saved evidence directory, library or viewer download",
    )
    replay_parser.add_argument("evidence", type=Path)
    replay_parser.add_argument(
        "--corpus", type=Path, help="check the original bytes and shader identity against this corpus",
    )
    replay_parser.add_argument(
        "--shared", type=Path, help="also require a shared HLSL tree to compile to the verified FXC bytes",
    )
    add_selector(replay_parser)
    replay_parser.add_argument("-j", "--jobs", type=int, help="compiler and solver processes (up to 8 by default)")
    replay_parser.add_argument("--timeout-ms", type=int, default=10000, help="per solver check")
    replay_parser.add_argument("--cvc5", action="store_true", help="also check a new cvc5 refutation")
    replay_parser.add_argument("--report", type=Path, help="write the fresh results to a new JSON file")
    for checker in (prove, replay_parser, export_parser):
        checker.add_argument(
            "--original-cache", type=Path, help="bind the original DXBC and descriptors to a shaders.sbc file",
        )
        checker.add_argument(
            "--rebuilt-cache", type=Path, help="check the packed shaders and all cache dispatch metadata",
        )
        checker.add_argument(
            "--restored-cache", type=Path, help="bind the separately verified ordered output to a cache",
        )
        checker.add_argument(
            "--require-all", action="store_true", help="require every key from the reference corpus or cache",
        )
    for parser_with_proofs in (export_parser, prove, replay_parser):
        parser_with_proofs.add_argument(
            "--fp32", action="store_true",
            help="prove the arithmetic symmetry laws for a binary32 reference policy",
        )
    laws_parser = commands.add_parser(
        "prove-fp32", help="prove just the binary32 reference arithmetic laws",
    )
    laws_parser.add_argument("--evidence", type=Path, help="write the SMT-LIB lemmas to a new directory")
    laws_parser.add_argument("--proof-tree", action="store_true", help="also write the Z3 proof trees")
    laws_parser.add_argument("--cvc5", action="store_true", help="independently solve the lemmas in cvc5")
    laws_parser.add_argument("--timeout-ms", type=int, default=10000, help="per solver check")
    probe = commands.add_parser(
        "probe-fp32", help="measure SM5 operand swaps on synthetic D3D11 compute shaders",
    )
    probe.add_argument("--device", choices=("hardware", "warp", "both"), default="both")
    probe.add_argument("--harness", type=Path)
    probe.add_argument("--evidence", type=Path, help="save shaders, proofs and raw words in a new directory")
    probe.add_argument("--cvc5", action="store_true", help="also check the conditional proofs with cvc5")
    glass = commands.add_parser(
        "probe-glass", help="measure a final max operand swap on a transparent glass pixel shader",
    )
    glass.add_argument("corpus", type=Path)
    add_selector(glass, "select a glass variant with a frame-first alpha max (default EC21452B378AE81B)")
    glass.add_argument("--device", choices=("hardware", "warp", "both"), default="both")
    glass.add_argument("--harness", type=Path)
    glass.add_argument("--evidence", type=Path, help="save proofs, binaries and draw captures in a new directory")
    glass.add_argument("--cvc5", action="store_true", help="cross-check the shader and control proofs with cvc5")
    probes = commands.add_parser(
        "check-probes", help="verify saved device captures and explain the glass max without a GPU",
    )
    probes.add_argument("input", type=Path, help="viewer, probe ZIP or capture directory")
    probes.add_argument("--corpus", type=Path, help="also match the glass shader and shared HLSL to a corpus")
    probes.add_argument("--evidence", type=Path, help="save the checks and glass SMT queries in a new directory")
    probes.add_argument("--cvc5", action="store_true", help="also check the regenerated queries with cvc5")
    probes.add_argument("--timeout-ms", type=int, default=10000, help="per glass solver check")
    fuzz_parser = commands.add_parser(
        "gpu-fuzz", help="differentially fuzz exact and semantic shaders on D3D11"
    )
    fuzz_parser.add_argument("corpus", type=Path)
    fuzz_parser.add_argument("--shader", default="post_fxaa", dest="source_name")
    add_selector(fuzz_parser)
    add_source_options(fuzz_parser)
    fuzz_parser.add_argument("--cases", type=int, default=256)
    fuzz_parser.add_argument(
        "--seed", type=lambda value: int(value, 0), default=0x534D465841413031
    )
    fuzz_parser.add_argument("--width", type=int, default=64)
    fuzz_parser.add_argument("--height", type=int, default=64)
    fuzz_parser.add_argument("--absolute-tolerance", type=float, default=0.0)
    fuzz_parser.add_argument("--relative-tolerance", type=float, default=0.0)
    fuzz_parser.add_argument("--ulp-tolerance", type=int, default=0)
    fuzz_parser.add_argument(
        "--bitwise", action="store_true",
        help="require identical readback bits including zero signs and NaN payloads",
    )
    fuzz_parser.add_argument(
        "--failure-dir", type=Path, default=Path("gpu-fuzz-failure")
    )
    fuzz_parser.add_argument("--harness", type=Path)
    add_game_samplers(fuzz_parser)
    fuzz_parser.add_argument(
        "--prove", action="store_true", help="also require translation validation of the tested bytes",
    )
    fuzz_parser.add_argument(
        "--restore-order", action="store_true",
        help="test the strictly verified ordered backend output on the device",
    )
    device = fuzz_parser.add_mutually_exclusive_group()
    device.add_argument("--warp", action="store_true")
    device.add_argument(
        "--driver-defaults", action="store_true",
        help="allow hardware driver threading optimizations for comparison",
    )
    fuzz_parser.add_argument(
        "--skip-corpus-verification",
        action="store_true",
        help="skip corpus verification when a trusted parent process already ran it",
    )
    fuzz_parser.add_argument("--report", type=Path)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "check":
            from .iteration import run

            try:
                if args.release:
                    from .release import release
                    return release(args)
                return run(args)
            except KeyboardInterrupt:
                return 130
        if args.command == "reconstruct":
            summary = reconstruct(
                args.cache,
                args.output,
                migoto=args.migoto,
                dx_decompiler=args.dxdecompiler,
                no_decompilers=args.no_decompilers,
            )
            print(json.dumps(summary, indent=2, sort_keys=True))
            return 0
        if args.command == "verify":
            print(json.dumps(verify_output(args.output), indent=2, sort_keys=True))
            return 0
        if args.command == "standings":
            from .standings import write_standings

            print(write_standings(args.output, [(name, Path(path)) for name, path in args.library]))
            return 0
        if args.command == "export":
            result = export_library(
                args.corpus, args.output, modules=args.module, stage=args.stage,
                required_defines=args.define, excluded_defines=args.without, viewer=args.viewer,
                jobs=args.jobs, cross_check=args.cvc5, fp32=args.fp32, probe_device=args.probe_fp32,
                glass_device=args.probe_glass, harness=args.harness,
                restore_order=args.restore_order, ordered_only=args.ordered_only, verify_shared=args.verify_shared,
                original_cache=args.original_cache,
                rebuilt_cache=args.rebuilt_cache, restored_cache=args.restored_cache,
                require_all=args.require_all, progress=report_progress,
            )
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        if args.command == "archive":
            result = archive_sources(
                args.corpus, args.output, modules=args.module, standalone=args.standalone,
            )
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        if args.command == "materialize":
            filters = dict(
                selector=args.selector, required_defines=args.defines,
                excluded_defines=args.without, stage=args.stage,
            )
            if args.list:
                records = filter_semantic_records(semantic_records(args.corpus, args.module), **filters)
                print(json.dumps([
                    {
                        "selector": record["selector"],
                        "stage": record["stage"],
                        "entry_point": record["entry_point"],
                        "defines": record["defines"],
                    }
                    for record in records
                ], indent=2, sort_keys=True))
                return 0
            if args.output is None:
                raise ToolchainError("materialize needs OUTPUT unless --list is used")
            result = materialize_semantic_variant(
                args.corpus,
                args.module,
                args.output,
                **filters,
                split_bindings=args.split_bindings,
            )
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        if args.command == "build":
            summary = build_cache(
                args.corpus,
                args.output,
                recompile_all=args.recompile_all or args.strict,
                restore_order=args.restore_order, ordered_only=args.ordered_only,
                byte_exact=args.byte_exact,
                allow_dxbc_fallback=args.allow_dxbc_fallback,
                allow_interface_changes=args.allow_interface_changes,
                library=args.library,
                shared=args.shared,
                jobs=args.jobs,
                progress=lambda completed, total: print(
                    f"compiled {completed}/{total}", file=sys.stderr
                ),
                validation_progress=report_progress,
            )
            print(json.dumps(summary, indent=2, sort_keys=True))
            return 0
        if args.command == "compare":
            summary = compare_caches(
                args.baseline,
                args.candidate,
                report_path=args.report,
                diff_dir=args.diff_dir,
            )
            print(json.dumps(summary, indent=2, sort_keys=True))
            return 0
        if args.command == "check-probes":
            from .probe_replay import check_probes

            result = check_probes(
                args.input, corpus=args.corpus, evidence=args.evidence,
                cross_check=args.cvc5, timeout_ms=args.timeout_ms,
            )
            print(json.dumps(result, indent=2))
            glass = [result["glass"], *result.get("additional_glass", [])] if "glass" in result else []
            return 2 if any(d["restored"] for r in glass for d in r["differences"].values()) else 0
        if args.command == "probe-glass":
            from .glass_probe import EXAMPLE, probe_glass

            result = probe_glass(
                args.corpus, selector=args.selector or EXAMPLE, evidence=args.evidence,
                device=args.device, harness=args.harness, cross_check=args.cvc5,
            )
            summary = {k: v for k, v in result.items() if k != "devices"}
            summary["devices"] = {
                name: {k: v for k, v in row.items() if k != "cases"}
                for name, row in result["devices"].items()
            }
            print(json.dumps(summary, indent=2))
            return 2 if any(d["differences"]["restored"] for d in result["devices"].values()) else 0
        if args.command == "probe-fp32":
            from .fp_probe import probe_fp32

            result = probe_fp32(
                evidence=args.evidence, device=args.device, harness=args.harness, cross_check=args.cvc5,
            )
            print(json.dumps(result["devices"], indent=2))
            return 0
        if args.command == "prove-fp32":
            from .proof.fp32 import prove_laws

            result = prove_laws(
                evidence=args.evidence, timeout_ms=args.timeout_ms,
                keep_proof=args.proof_tree, cross_check=args.cvc5,
            )
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        if args.command in ("prove", "replay"):
            from .proof.batch import prove_corpus

            cache_options = dict(
                original_cache=args.original_cache, rebuilt_cache=args.rebuilt_cache,
                restored_cache=args.restored_cache, require_all=args.require_all,
            )

            def progress(done: int, total: int) -> None:
                report_progress("checked", done, total)

            if args.command == "replay":
                from .proof.replay import replay
                if args.report and args.report.exists():
                    raise ToolchainError(f"report path already exists: {args.report}")
                result = replay(
                    args.evidence, corpus=args.corpus, selector=args.selector, jobs=args.jobs, shared=args.shared,
                    timeout_ms=args.timeout_ms, cross_check=args.cvc5, fp32=args.fp32, progress=progress,
                    shared_progress=report_progress,
                    **cache_options,
                )
                if args.report:
                    args.report.parent.mkdir(parents=True, exist_ok=True)
                    with args.report.open("x", encoding="utf-8", newline="\n") as file:
                        json.dump(result, file, indent=2, sort_keys=True)
                        file.write("\n")
            else:
                result = prove_corpus(
                    args.corpus, modules=args.module, stage=args.stage, selector=args.selector,
                    required_defines=args.define, excluded_defines=args.without,
                    library=args.library, shared=args.shared, jobs=args.jobs, timeout_ms=args.timeout_ms,
                    ordered_only=args.ordered_only, restore_order=args.restore_order,
                    keep_proof=args.proof_tree, report=args.report,
                    evidence=args.evidence, progress=progress, cross_check=args.cvc5, fp32=args.fp32,
                    **cache_options,
                )
            summary = result["summary"]
            if summary["variants"] == 1 and args.command == "prove":
                display = dict(result["shaders"][0])
                if args.rebuilt_cache or args.original_cache or args.restored_cache:
                    display["artifacts"] = {
                        k: v for k, v in summary.items() if "cache" in k or "packed" in k
                    }
                if "fp32" in summary:
                    display["fp32"] = summary["fp32"]
            else:
                display = {k: v for k, v in summary.items() if k != "by_module"}
                if summary["unresolved"]:
                    from .proof.diagnostic import difference_hint
                    from .proof.solver import SUCCESS
                    examples = []
                    for row in result["shaders"]:
                        if row["status"] in SUCCESS:
                            continue
                        keys = ("selector", "status", "reason", "abi_differences")
                        example = {k: row[k] for k in keys if k in row}
                        if hint := difference_hint(row):
                            example["difference"] = hint
                        examples.append(example)
                        if len(examples) == 8:
                            break
                    display["unresolved_examples"] = examples
            print(json.dumps(display, indent=2, sort_keys=True))
            return 2 if summary["unresolved"] else 0
        if args.command == "gpu-fuzz":
            sources = manifest = None
            if args.library or args.shared:
                manifest = json.loads((args.corpus / "manifest.json").read_text(encoding="utf-8"))
                library = open_library(manifest["shaders"], library=args.library, shared=args.shared)
                _, shader = select_fuzz_shader(manifest, args.source_name, args.selector)
                sources = {shader["selector"]: library.read(shader["selector"])}
            report = fuzz_semantic_shader(
                args.corpus,
                source_name=args.source_name,
                pixel_selector=args.selector,
                cases=args.cases,
                seed=args.seed,
                width=args.width,
                height=args.height,
                absolute_tolerance=args.absolute_tolerance,
                relative_tolerance=args.relative_tolerance,
                ulp_tolerance=args.ulp_tolerance,
                bitwise=args.bitwise,
                game_samplers=args.game_samplers,
                failure_dir=args.failure_dir,
                harness=args.harness,
                warp=args.warp,
                driver_defaults=args.driver_defaults,
                prove=args.prove,
                restore_order=args.restore_order,
                verify_corpus=not args.skip_corpus_verification,
                manifest=manifest,
                expanded_sources=sources,
            )
            rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
            if args.report:
                if args.report.exists():
                    raise ToolchainError(f"report path already exists: {args.report}")
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(rendered, encoding="utf-8", newline="\n")
            print(rendered, end="")
            if args.prove:
                from .proof.solver import SUCCESS

                if report["validation"]["status"] not in SUCCESS:
                    return 2
            return 0 if report["comparison"]["passed"] else 2
    except (OSError, FormatError, RuntimeError, ToolchainError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
