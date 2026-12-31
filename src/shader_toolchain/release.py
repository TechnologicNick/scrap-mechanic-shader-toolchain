"""Fresh release checks that never read development artifacts."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .artifacts import digest
from .export import archive_sources, export_library
from .iteration import passes_check
from .iteration_devices import test_devices
from .progress import report_progress
from .proof.order import require_ordered_raw
from .publish import publish_new
from .reconstruct import ToolchainError, output_digest


def release(args):
    """Package only the exact, complete module selection checked in this run."""
    if any((args.quick is not None, args.selector, args.preview, args.watch, args.shared,
            args.assets_ref, args.report, args.device)):
        raise ToolchainError("--release takes complete corpus modules and runs both devices")
    if args.ordered_only and args.restore_order:
        raise ToolchainError("--ordered-only cannot be combined with --restore-order")
    if args.program_exact and args.restore_order:
        raise ToolchainError("--program-exact checks raw FXC and cannot be combined with --restore-order")
    if args.timeout_ms != 5000:
        raise ToolchainError("--release uses the viewer's standard solver timeout")
    if args.jobs < 1 or args.cases < 1:
        raise ToolchainError("jobs and cases must be positive")
    corpus = args.corpus.resolve()
    target = args.release.resolve()
    if args.release.is_symlink() or target.exists() or target.is_relative_to(corpus):
        raise ToolchainError("release needs a new directory outside the corpus")
    node = shutil.which("node")
    if not node:
        raise ToolchainError("--release requires Node.js for the independent DXBC checker")
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((corpus / "manifest.json").read_bytes())
    original = output_digest(corpus / "semantic")
    selected = [s for s in manifest["shaders"]
                if not args.modules or s["source_name"] in args.modules]
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        root = Path(temp) / "release"
        viewer = root / "library"
        print("Compiling and checking the exported HLSL with both solvers", file=sys.stderr, flush=True)
        fp32 = not (args.ordered_only or args.program_exact)
        export_library(corpus, viewer, modules=args.modules, viewer=True,
                       jobs=args.jobs, cross_check=True, fp32=fp32,
                       ordered_only=args.ordered_only, restore_order=args.restore_order,
                       verify_shared=True, progress=report_progress)
        report = json.loads((viewer / "proofs.json").read_bytes())
        rows = report["shaders"]
        if (len(rows) != len(selected)
                or {s["selector"] for s in selected} != {s["selector"] for s in rows}
                or (fp32 and report["summary"]["fp32"]["conditional_remaining"])
                or report["summary"]["unresolved"]):
            raise ToolchainError("missing or unresolved shaders in release")
        if args.program_exact:
            for row in rows:
                if not passes_check(row, True):
                    raise ToolchainError(f"{row['selector']}: --program-exact rejected raw FXC ({row['status']})")
        if args.ordered_only:
            for row in rows:
                require_ordered_raw(row["selector"], row)
        changed = sum("restored" in row for row in rows)
        if args.restore_order and changed != report["summary"]["statuses"].get("conditional", 0):
            raise ToolchainError("some shaders still depend on operand swaps")
        print("Rechecking DXBC and source files with Node.js", file=sys.stderr, flush=True)
        independent = subprocess.run(
            [node, str(viewer / "_reader/check-library.js"),
             "--corpus", str(corpus), "--shared", str(corpus / "semantic"),
             *([] if args.modules else ["--require-all"]),
             *(["--ordered-only"] if args.ordered_only else []),
             *(["--restored"] if args.restore_order else []), str(viewer)],
            capture_output=True, text=True, check=False,
        )
        if independent.returncode:
            raise ToolchainError("independent check failed: " + independent.stderr[:1000])
        checked = json.loads(independent.stdout)
        if (checked["open"] or checked["snapshots"] != len(rows)
                or checked["matchedCorpus"] != len(rows) or checked["checkedDisplay"] != len(rows)
                or args.program_exact and checked["exact"] + checked["program"] != len(rows)
                or (args.ordered_only or args.restore_order) and checked["conditional"]
                or args.restore_order and checked["restored"] != changed):
            raise ToolchainError("independent checker left open obligations")
        print("Checking both archived source trees against the verified FXC output", file=sys.stderr, flush=True)
        shared = report["shared"]
        archive = archive_sources(corpus, root / "sources.zip", modules=args.modules, standalone=True)
        with zipfile.ZipFile(root / "sources.zip") as packed:
            files = sorted(p.relative_to(viewer).as_posix() for p in (viewer / "shared").rglob("*") if p.is_file())
            if sorted(p for p in packed.namelist() if p.startswith("shared/")) != files:
                raise ToolchainError("archive shared files differ from the selected include trees")
            for path in files:
                if packed.read(path) != (viewer / path).read_bytes():
                    raise ToolchainError(f"{path} differs from the verified shared tree")
            index = json.loads((viewer / "index.json").read_bytes())
            for row in index["shaders"]:
                for path in (row["source"], row["bindings"], *row["libraries"]):
                    if packed.read("standalone/" + path) != (viewer / path).read_bytes():
                        raise ToolchainError(f"{path} differs from the validated viewer")
        print(f"Testing {len(rows) + changed} programs on hardware and WARP", file=sys.stderr, flush=True)
        devices = test_devices(None, corpus, manifest, rows, None, "both", args.cases,
                               None, viewer, None, report_progress, args.game_samplers, args.jobs)
        if devices.get("failed") or devices.get("executed") != 2 * (len(rows) + changed):
            raise ToolchainError("incomplete or failed release device comparisons")
        if original != output_digest(corpus / "semantic") or manifest != json.loads(
            (corpus / "manifest.json").read_bytes()
        ):
            raise ToolchainError("corpus inputs changed during release")
        summary = {
            "variants": len(rows), "statuses": report["summary"]["statuses"],
            "matched_shared": len(shared),
            "restore_order": args.restore_order, "ordered_only": args.ordered_only, "changed": changed,
            "program_exact": args.program_exact,
            "independent": checked, "devices": devices, "sources_sha256": archive["sha256"],
            "proofs_sha256": digest((viewer / "proofs.json").read_bytes()),
        }
        (root / "release.json").write_text(json.dumps({
            "summary": summary, "shared": shared,
            "comparisons": {r["selector"]: r["devices"] for r in rows},
            "restored_comparisons": {
                r["selector"]: r["restored_devices"] for r in rows if "restored" in r
            },
        }, indent=2) + "\n", encoding="utf-8")
        publish_new(root, target)
    print(json.dumps(summary, indent=2))
    return 0
