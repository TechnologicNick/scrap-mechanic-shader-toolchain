"""Build a self-contained, file://-compatible browser for exported HLSL."""

from __future__ import annotations

import hashlib
import json
import re
import struct
import tempfile
import zipfile
from collections import defaultdict
from contextlib import closing
from importlib.resources import files
from pathlib import Path

from .compare import normalized_assembly
from .features import specialize_features
from .hlsl import FEATURE_MARKER, LOCAL_INCLUDE, SharedModule
from .progress import Progress
from .proof.batch import DEFAULT_WORKERS, comparisons, summarize
from .proof.bindings import Bindings
from .proof.order import require_ordered_raw
from .proof.shared import check_shared, snapshot_module
from .reconstruct import ToolchainError
from .reflect import ShaderReflector, linkage_mismatch
from .sbc import D3DCompiler
from .viewer_diff import diff_payload, exported_source, swap_sites


class _Module:
    """Intern repeated lines and signature layouts across a module's permutations."""

    def __init__(self) -> None:
        self.lines: dict[str, int] = {}
        self.code: dict[str, list[list[int]]] = {}
        self.layouts: dict[str, dict[str, int]] = {"vertex": {}, "pixel": {}}

    def text(self, source: str) -> list[int]:
        return [self.lines.setdefault(line, len(self.lines)) for line in source.splitlines()]

    def signature(self, stage: str, abi: dict) -> int | None:
        if stage == "compute":
            return None
        rows = abi["inputs" if stage == "pixel" else "outputs"]
        key = json.dumps(rows, sort_keys=True)
        return self.layouts[stage].setdefault(key, sum(map(len, self.layouts.values())))

    def links(self) -> dict[int, list[int]]:
        # Check each distinct interface pair once. Shader flags alone cannot
        # tell whether VS and PS place an interpolator in the same register.
        matches = defaultdict(list)
        inputs = [(json.loads(key), idx) for key, idx in self.layouts["pixel"].items()]
        for key, vertex in self.layouts["vertex"].items():
            outputs = json.loads(key)
            for rows, pixel in inputs:
                if linkage_mismatch(outputs, rows) is None:
                    matches[vertex].append(pixel)
                    matches[pixel].append(vertex)
        return matches


def _script(path: Path, function: str, data: object) -> None:
    # Plain scripts work when opening index.html directly. No server, fetch
    # permissions or network access are required. HLSL is always inert data.
    encoded = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    path.write_text(f"{function}({encoded});\n", encoding="utf-8", newline="\n")


def _branch_masks(
    source: SharedModule, definitions: dict[str, list[str]],
) -> dict[str, list[tuple[int, int, str]]]:
    """Keep original line numbers while reusing the compiler's feature selection.

    Feed each run of ordinary HLSL to the feature pass as a single number.
    Preserve directive order across includes. If the pass defers to FXC, every
    number survives, so no lines are dimmed. A repeated include is active if
    any of its inclusion sites is active.
    """
    guards: dict[str, list[tuple[int, int, str]]] = {name: [] for name in source.files}
    if FEATURE_MARKER not in source.expanded or any(
        marker in source.expanded for marker in ("/*", "\\\n", "// SM_LIBRARY_BEGIN")
    ):
        return guards
    runs: dict[tuple[str, int, int], int] = {}
    program = []

    def visit(path: str) -> None:
        def mark(start: int, end: int) -> None:
            if start <= end:
                program.append(str(runs.setdefault((path, start, end), len(runs))))

        lines = source.files[path].splitlines()
        start = 1
        for number, line in enumerate(lines, 1):
            if not line.lstrip().startswith("#"):
                continue
            mark(start, number - 1)
            if include := LOCAL_INCLUDE.fullmatch(line):
                mark(number, number)
                visit(source.links[path][include[1]])
            else:
                if line.lstrip().startswith("#define"):
                    mark(number, number)
                program.append(line)
            start = number + 1
        mark(start, len(lines))

    visit(next(iter(source.files)))
    masks = [0] * len(runs)
    selected = specialize_features("\n".join(program), definitions)
    for index, key in enumerate(definitions):
        bit = 1 << index
        for line in selected[key].splitlines():
            if line.isdecimal():
                masks[int(line)] |= bit
    width = len(definitions)
    for (path, start, end), mask in zip(runs, masks, strict=True):
        if mask != (1 << width) - 1:
            guards[path].append((start, end, format(mask, f"0{width}b")[::-1]))
    return guards


def _shared_sources(module: _Module, source: SharedModule, variants: list[dict]) -> list[dict]:
    files = {path: i for i, path in enumerate(source.files)}
    guards = _branch_masks(source, {s["selector"]: s["defines"] for s in variants})
    return [
        {
            "path": path, "lines": module.text(text), "guards": guards[path],
            **({"finalNewline": False} if not text.endswith("\n") else {}),
            "includes": {name: files[target] for name, target in source.links[path].items()},
        }
        for path, text in source.files.items()
    ]


def _archive_probes(path: Path, dest: Path, checks: Path | None = None) -> None:
    with zipfile.ZipFile(dest, "x", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(path.rglob("*")):
            if file.is_file():
                archive.write(file, file.relative_to(path))
        if checks:
            for file in sorted(checks.iterdir()):
                archive.write(file, "checks/" + file.name)


def _device_tests(root: Path, device: str | None, cross_check: bool, harness: Path | None = None) -> None:
    """Keep empirical measurements out of the proof report and replay bundle."""
    data = None
    if device:
        from .fp_probe import probe_fp32

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "probes"
            data = probe_fp32(device=device, cross_check=cross_check, evidence=path, harness=harness)
            for name, row in data["devices"].items():
                for op, record in row["operations"].items():
                    # The first three lanes echo the inputs checked by the
                    # probe. Keep only the two result columns in the reader.
                    record["words"] = [
                        [v[0] for v in struct.iter_unpack("<12xI", (path / op / name / file).read_bytes())]
                        for file in ("baseline.bin", "candidate.bin")
                    ]
            _archive_probes(path, root / "fp32-probes.zip")
    _script(root / "_reader" / "devices.js", "loadDeviceProbes", data)


def _bind_glass(path: Path, data: dict, report: dict) -> str | None:
    """Tie empirical results to both viewer programs and their precise SMT queries."""
    selector = data["selector"]
    programs = data["programs"]
    row = next((r for r in report["shaders"] if r["selector"] == selector), None)
    control = data.get("control")
    if not row or (not control and "restored" not in row):
        raise ToolchainError("glass comparison missing from the ordered viewer")
    folder = path / "proof" / selector[10:]
    saved = json.loads((folder / "result.json").read_bytes())
    if (programs["original"] != row["original_sha256"] or programs["fxc"] != row["rebuilt_sha256"]
            or programs["restored"] != row.get("restored", row)["rebuilt_sha256"]
            or saved.get("query_sha256") != row.get("query_sha256")
            or ("restored" in saved) != ("restored" in row)
            or saved.get("restored", {}).get("query_sha256") != row.get("restored", {}).get("query_sha256")
            or "shared" in report and saved["source_sha256"] != report["shared"][selector]["source_sha256"]):
        raise ToolchainError("glass probe differs from the verified export")
    # Bind the scalar assumption by its instruction, even when other max
    # swaps are present. A one-swap control has its own SSA namespace.
    query = (path / "control.smt2" if control else folder / "query.smt2").read_bytes()
    if hashlib.sha256(query).hexdigest() != (control or row)["query_sha256"]:
        which = "control query" if control else "query"
        raise ToolchainError(f"glass {which} differs from the verified export")
    match = re.search(
        rf"(?m)^; rebuilt DWORD {data['offset']}\n[^;]*; symmetry of max at (v\d+),", query.decode(),
    )
    if not match:
        raise ToolchainError("missing glass alpha swap in the verified query")
    return None if control else match[1]


def _glass_examples(
    corpus: Path, root: Path, device: str, cross_check: bool, harness: Path | None,
    sites: dict[str, str | None], progress: Progress | None = None,
) -> None:
    from .glass_probe import EXAMPLE, archive_name, probe_glass
    from .probe_replay import check_probes, displayed_reasoning

    if not sites:
        raise ToolchainError("--probe-glass needs a frame-first max feeding both glass alpha outputs")
    report = json.loads((root / "proofs.json").read_bytes())
    captures = []
    for selector in sorted(sites, key=lambda s: (s[10:] != EXAMPLE, s)):
        with tempfile.TemporaryDirectory() as temp:
            path, checks = Path(temp) / "glass", Path(temp) / "checks"
            data = probe_glass(
                corpus, selector=selector, device=device, cross_check=cross_check, harness=harness, evidence=path,
            )
            if any(result["differences"]["restored"] for result in data["devices"].values()):
                raise ToolchainError(f"{selector}: restored glass draw differs, inspect probe-glass --evidence")
            premise = _bind_glass(path, data, report)
            if data["selector"] != selector or premise != sites[selector]:
                raise ToolchainError(f"{selector}: captured a different glass alpha equation")
            result = check_probes(path, corpus=corpus, cross_check=cross_check, evidence=checks)
            _archive_probes(path, root / archive_name(selector), checks)
            captures.append({
                **data, "premise": premise, "reasoning": displayed_reasoning(result["glass"]["reasoning"]),
            })
        if progress:
            progress("checked glass captures", len(captures), len(sites))
    _script(root / "_reader" / "glass-data.js", "loadGlassProbe", captures)


def write_viewer(
    corpus: Path, root: Path, records: list[dict], rows: list[dict], *, jobs: int | None = None,
    cross_check: bool = False, fp32: bool = False,
    probe_device: str | None = None, restore_order: bool = False, ordered_only: bool = False,
    glass_device: str | None = None, harness: Path | None = None,
    bindings: Bindings | None = None, verify_shared: bool = False,
    progress: Progress | None = None,
) -> dict:
    """Prepare lazy source bundles and validate the on-disk export via FXC."""
    glass_sites: dict[str, str | None] | None = {} if glass_device else None
    if glass_device:
        from .glass_probe import is_transparent_glass

        if not any(map(is_transparent_glass, rows)):
            raise ToolchainError("--probe-glass needs a transparent glass shader in the export")
    originals, groups, sources, laws = prepare_viewer(
        corpus, root, records, rows, cross_check=cross_check, fp32=fp32, probe_device=probe_device, harness=harness,
    )
    if jobs is None:
        jobs = DEFAULT_WORKERS if len(rows) >= DEFAULT_WORKERS else 1
    with closing(comparisons(
        sources, jobs=min(jobs, len(rows)), cross_check=cross_check, restore_order=restore_order,
        ordered_only=ordered_only,
    )) as results:
        summary = _publish(corpus, root, originals, groups, results, laws, bindings=bindings,
                           shared_jobs=jobs if verify_shared else None, progress=progress,
                           glass_sites=glass_sites, ordered_only=ordered_only)
    if glass_device:
        _glass_examples(corpus, root, glass_device, cross_check, harness, glass_sites, progress)
    return summary


def _bind_shared(
    root: Path, report: dict, catalog: list[dict], jobs: int, progress: Progress | None = None,
) -> None:
    """Connect the shared tab to the very same binary proofs as the standalone tab."""
    if report["summary"]["unresolved"]:
        raise ToolchainError("shared verification needs successful standalone proofs")
    verified = check_shared(root / "shared", report["shaders"], jobs, progress=progress)
    for row in catalog:
        row["sharedInput"] = verified[row["selector"]]["source_sha256"]
    report["shared"] = verified
    report["summary"]["matched_shared"] = len(verified)


def _publish(corpus: Path, root: Path, originals: dict, groups: dict, results, laws: dict | None,
             cached_diff=None, semantic=None, *, bindings: Bindings | None = None,
             shared_jobs: int | None = None, progress: Progress | None = None,
             glass_sites: dict[str, str | None] | None = None, ordered_only: bool = False) -> dict:
    if glass_sites is not None:
        from .glass_probe import is_transparent_glass
        from .proof.glass import alpha_premise, frame_first_max

    data = root / "_reader"
    compiler = D3DCompiler()
    reflector = ShaderReflector()
    catalog, proofs = [], []
    total = sum(map(len, groups.values()))
    lines: dict[str, int] = {}
    swaps = {}
    for name, variants in groups.items():
        module = _Module()
        shared = []
        if originals[variants[0]["selector"]].get("semantic_module_kind") == "shared":
            source = SharedModule.read(semantic or corpus / "semantic", name)
            shared = _shared_sources(module, source, variants)
            if shared_jobs is not None:
                snapshot_module(root / "shared", source)
        elif shared_jobs is not None:
            raise ToolchainError(f"{name} has no shared module")
        for column, row in enumerate(variants):
            selector = row["selector"]
            item = next(results)
            bytecode = item.source.original
            proof = item.evidence.record
            if proof["selector"] != selector:
                raise RuntimeError("DXBC comparisons returned in the wrong order")
            if ordered_only:
                require_ordered_raw(selector, proof)
            packing = {}
            if bindings:
                item.bind(bindings)
                packing = bindings.capture(selector)
            proofs.append(proof)
            if glass_sites is not None and is_transparent_glass(row):
                if site := alpha_premise(item.evidence):
                    glass_sites[selector] = site
                elif frame_first_max(bytecode) is not None:
                    glass_sites[selector] = None
            if sites := swap_sites(item, lines):
                swaps[selector[10:]] = sites
            abi = reflector.abi(bytecode, include_bindings=True)
            listing = normalized_assembly(bytecode, compiler)

            def make_payload():
                return diff_payload(item, compiler, listing, packing=packing)

            payload = cached_diff(item, make_payload) if cached_diff else make_payload()
            _script(data / "diff" / f"{selector[10:]}.js", "loadShaderDiff", payload)
            assembly = listing.splitlines()
            first = next((i for i, line in enumerate(assembly)
                          if line.strip() and not line.startswith("//")), len(assembly))
            assert item.source.files is not None
            module.code[selector] = [
                *(module.text(source) for source in item.source.files.values()),
                module.text("\n".join(assembly[first:])),
                module.text("\n".join(assembly[:first]).rstrip()),
            ]
            catalog.append({
                **{k: v for k, v in row.items() if not k.endswith("sha256")},
                "signature": module.signature(row["stage"], abi),
                "column": column,
                "validation": proof["status"],
                **({"layout": proof["layout"]["kind"]} if "layout" in proof else {}),
                **({"packed": {
                    side: entry["record"]["packed_matches_original"] for side, entry in packing.items()
                }} if packing else {}),
                "hasSourceMap": bool(item.locations),
                "assumptions": proof["assumptions"],
                "obligations": proof.get("obligations", 0),
                "loops": proof.get("loops", 0),
                "crossChecked": proof.get("cross_check", {}).get("checked", False),
                **({"restored": {
                    "status": proof["restored"]["status"],
                    "instructions": len(proof["restored"]["operand_order"]["swaps"]),
                    "splits": proof["restored"]["operand_order"]["splits"],
                    "obligations": proof["restored"].get("obligations", 0),
                    "crossChecked": proof["restored"].get("cross_check", {}).get("checked", False),
                }} if item.restored else {}),
            })
            if progress:
                progress("generated DXBC diffs", len(catalog), total)
        _script(data / f"module-{name}.js", "loadShaderModule", {
            "name": name, "lines": list(module.lines), "code": module.code, "links": module.links(),
            "shared": shared,
        })
    _script(data / "swaps.js", "loadShaderSwaps", {"lines": list(lines), "sites": swaps})
    summary = summarize(proofs)
    summary["source"] = "development-preview" if cached_diff else "standalone"
    report = {"format_version": 1, "summary": summary, "shaders": proofs}
    if shared_jobs is not None:
        _bind_shared(root, report, catalog, shared_jobs, progress)
    _script(data / "catalog.js", "loadShaderCatalog", catalog)
    if bindings:
        bindings.report(report)
    if laws:
        from .proof.fp32 import coverage

        summary["fp32"] = coverage(proofs, laws)
        report["fp32"] = laws
    (root / "proofs.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n",
    )
    return summary


def prepare_viewer(
    corpus: Path, root: Path, records: list[dict], rows: list[dict], *,
    cross_check: bool = False, fp32: bool = False, probe_device: str | None = None,
    harness: Path | None = None,
):
    """Share viewer assets and exact on-disk inputs between development and fresh exports."""
    assets = files("shader_toolchain").joinpath("reader")
    data = root / "_reader"
    data.mkdir()
    (data / "diff").mkdir()
    laws = None
    if fp32:
        from .proof.fp32 import prove_laws

        laws = prove_laws(evidence=root / "fp32", cross_check=cross_check)
    _script(data / "fp32.js", "loadFloatLaws", laws)
    _device_tests(root, probe_device, cross_check, harness)
    _script(data / "glass-data.js", "loadGlassProbe", None)
    scripts = (
        "viewer.css", "code.js", "source.js", "names.js", "diff.js", "trace.js",
        "binary.js", "words.js", "execute.js", "lift.js", "layout.js", "check.js",
        "check-library.js", "local.js", "probes.js", "glass.js", "packing.js", "summary.js", "viewer.js",
    )
    for path in (root / "index.html", *(data / p for p in scripts)):
        path.write_bytes(assets.joinpath(path.name).read_bytes())

    originals = {s["selector"]: s for s in records}
    groups = defaultdict(list)
    for row in rows:
        groups[row["source_name"]].append(row)
    sources = (
        exported_source(corpus, root, originals[row["selector"]], row)
        for variants in groups.values() for row in variants
    )
    return originals, groups, sources, laws
