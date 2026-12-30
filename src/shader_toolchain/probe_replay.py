"""Recompute the evidence displayed by the offline device panels without a GPU.

No probe is an input to shader validation. These checks establish consistency
of the captured data. Authenticating the device that produced it is outside
their scope. Only freshly generated SMT queries go to a solver.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
import tempfile
import zipfile
from pathlib import Path

from . import fp_probe, glass_probe
from .material_fixture import material_vertex
from .proof.batch import Source, comparisons
from .proof.bindings import SHADER_FIELDS
from .proof.glass import explain
from .proof.shared import check_shared
from .publish import publish_new
from .reconstruct import ToolchainError
from .sbc import D3DCompiler
from .viewer import _bind_glass


def _equal(left, right, what: str) -> None:
    if left != right:
        raise ToolchainError(f"{what} differs from the captured evidence")


def _claim(record: dict) -> dict:
    # Solver names and proof tree sizes can change between runs. Check all
    # claims, assumptions, binary hashes and exact query bytes independently.
    return {
        k: _claim(v) if k == "restored" else v for k, v in record.items()
        if k not in {"solver", "cross_check"}
    }


def _read(path) -> dict:
    return json.loads(path.read_bytes())


def _script(reader: Path, file: str, function: str) -> dict | None:
    text = (reader / file).read_text(encoding="utf-8").strip()
    if not text.startswith(function + "(") or not text.endswith(");"):
        raise ToolchainError(f"invalid data in {file}")
    return json.loads(text[len(function) + 1:-2])


def _devices(report: dict) -> dict:
    devices = report["devices"]
    if report["format_version"] != 1 or not devices or not devices.keys() <= {"hardware", "warp"}:
        raise ToolchainError("invalid device probe report")
    return devices


def _float(root, cross_check: bool) -> tuple[dict, dict]:
    saved = _read(root / "devices.json")
    devices = _devices(saved)
    _equal(saved["input_words"], [fp_probe._word(v) for v in fp_probe.WORDS], "FP32 input grid")
    _equal(saved["probes"].keys(), fp_probe.OPERATIONS.keys(), "FP32 probes")
    summary = {}
    compiler = D3DCompiler()
    with tempfile.TemporaryDirectory() as temp:
        for op in fp_probe.OPERATIONS:
            directory = Path(temp) / op
            directory.mkdir()
            check = fp_probe._compile(compiler, op, directory, cross_check)
            _equal(_claim(check), _claim(saved["probes"][op]), f"{op} proof")
            for file in directory.iterdir():
                _equal(file.read_bytes(), (root / op / file.name).read_bytes(), f"{op}/{file.name}")
    for name, device in devices.items():
        stats = {"cases": 0, "differing": 0}
        _equal(device["operations"].keys(), fp_probe.OPERATIONS.keys(), f"{name} operations")
        for op, record in device["operations"].items():
            folder = root / op / name
            comparison = _read(folder / "comparison.json")
            _equal(comparison["adapter"], device["adapter"], f"{name} adapter")
            actual = fp_probe._check_readback(op, folder, name, comparison)
            _equal(actual, record, f"{name} {op} measurements")
            for key in stats:
                stats[key] += actual[key]
            # Reconstruct the viewer payload from the captured fourth lanes.
            record["words"] = [
                [v for v, in struct.iter_unpack("<12xI", (folder / f).read_bytes())]
                for f in ("baseline.bin", "candidate.bin")
            ]
        for key in stats:
            _equal(stats[key], device[key], f"{name} {key}")
        summary[name] = stats
    return saved, summary


def _glass(
    root, cross_check: bool, output: Path, corpus: Path | None, viewer: Path | None, timeout_ms: int,
) -> tuple[dict, dict]:
    saved = _read(root / "glass.json")
    selector = saved["selector"]
    if not re.fullmatch(r"SM_SHADER_[0-9A-F]{16}", selector):
        raise ToolchainError("invalid glass selector")
    folder = root / "proof" / selector[10:]
    record = _read(folder / "result.json")
    _equal([record], _read(root / "proof" / "report.json")["shaders"], "glass proof")
    _equal(record["selector"], selector, "glass selector")
    _equal(saved["seed"], hex(glass_probe._SEED), "glass seed")
    if record["source_name"] not in glass_probe._MATERIALS or record["stage"] != "pixel":
        raise ToolchainError("expected a glass material pixel shader")
    source = Source(
        {k: record[k] for k in SHADER_FIELDS}, (folder / "original.dxbc").read_bytes(),
        (folder / "input.hlsl").read_bytes().decode(),
    )
    if corpus is not None:
        corpus = corpus.resolve()
        matches = [s for s in _read(corpus / "manifest.json")["shaders"] if s["selector"] == selector]
        if len(matches) != 1 or Source.read(corpus, matches[0], source.hlsl) != source:
            raise ToolchainError("glass shader differs from the corpus")
        shared = check_shared(corpus / "semantic", [record], jobs=1)
        _equal(shared[selector]["source_sha256"], record["source_sha256"], "glass shared HLSL")
    check, = comparisons(
        [source], jobs=1, cross_check=cross_check, restore_order=True, timeout_ms=timeout_ms,
    )
    if not check.rebuilt or not check.restored:
        raise ToolchainError("could not reproduce the ordered glass proof")
    _equal(_claim(check.evidence.record), _claim(record), "glass validation")
    for directory, evidence in [(folder, check.evidence), (folder / "restored", check.restored.evidence)]:
        _equal(evidence.smt2.encode(), (directory / "query.smt2").read_bytes(), "glass proof query")
    plan = check.restored.evidence.record["operand_order"]["swaps"]
    isolated, offset = glass_probe._isolate(check.rebuilt, plan)
    _equal(offset, saved["offset"], "glass max offset")
    slot = glass_probe._glass_slot(source.original)
    _equal(slot, saved.get("glass_buffer_slot", 0), "CB_GLASS slot")
    vertex = material_vertex(D3DCompiler(), record["defines"], record["source_name"])
    _equal(vertex, (root / "vertex.dxbc").read_bytes(), "glass vertex fixture")
    _equal(hashlib.sha256(vertex).hexdigest(), saved["vertex_sha256"], "glass vertex hash")
    programs = {
        "original": source.original, "fxc": check.rebuilt, "isolated": isolated,
        "restored": check.restored.bytecode,
    }
    _equal({k: hashlib.sha256(v).hexdigest() for k, v in programs.items()}, saved["programs"], "glass hashes")
    _equal(check.rebuilt, (folder / "rebuilt.dxbc").read_bytes(), "raw glass DXBC")
    _equal(check.restored.bytecode, (folder / "restored" / "rebuilt.dxbc").read_bytes(), "ordered glass DXBC")
    _equal(isolated, (root / "last-max.dxbc").read_bytes(), "single-swap glass DXBC")
    report = _read(viewer / "proofs.json") if viewer else {"shaders": [check.evidence.record]}
    site = _bind_glass(root, saved, report)
    counts = {}
    for name, device in _devices(saved).items():
        actual = glass_probe._summarize(root, name, slot)
        _equal(actual, device, f"{name} glass draws")
        counts[name] = actual["differences"]
    reasoning = explain(check.evidence, site, cross_check=cross_check, timeout_ms=timeout_ms, output=output)
    return {**saved, "premise": site}, {
        "selector": selector, "offset": offset, "matched_corpus": corpus is not None,
        "programs": saved["programs"], "differences": counts, "reasoning": reasoning,
    }


def _check(path: Path, viewer: Path | None, corpus: Path | None, output: Path, both: bool, ms: int) -> dict:
    def inspect(root) -> tuple[str, dict, dict]:
        is_glass = (root / "glass.json").is_file()
        if is_glass == (root / "devices.json").is_file():
            raise ToolchainError("expected one glass or FP32 capture")
        if is_glass:
            return "glass", *_glass(root, both, output, corpus, viewer, ms)
        return "fp32", *_float(root, both)

    def capture(file: Path):
        if file.is_dir():
            return inspect(file)
        with zipfile.ZipFile(file) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ToolchainError("duplicate probe archive entries")
            # No archive names are decoded as local paths or extracted.
            return inspect(zipfile.Path(archive))

    result = {"format_version": 1, "cross_checked": both}
    if viewer:
        reader = viewer / "_reader"
        for key, file, script, function in (
            ("glass", "glass-probe.zip", "glass-data.js", "loadGlassProbe"),
            ("fp32", "fp32-probes.zip", "devices.js", "loadDeviceProbes"),
        ):
            data = _script(reader, script, function) if (reader / script).exists() else None
            if data is None and not (viewer / file).exists():
                continue
            kind, actual, summary = capture(viewer / file)
            _equal(kind, key, file)
            _equal(actual, data, script)
            result[key] = summary
        if not ({"glass", "fp32"} & result.keys()):
            raise ToolchainError("the viewer contains no device probes")
    else:
        key, _, summary = capture(path)
        result[key] = summary
    if corpus and "glass" not in result:
        raise ToolchainError("--corpus requires a glass probe")
    return result


def check_probes(
    path: Path, *, corpus: Path | None = None, evidence: Path | None = None,
    cross_check: bool = False, timeout_ms: int = 10000,
) -> dict:
    """Check a viewer, a downloaded ZIP, or a probe's evidence directory."""
    if timeout_ms <= 0:
        raise ToolchainError("timeout must be positive")
    viewer = path if (path / "proofs.json").is_file() else None
    if evidence:
        if evidence.exists() or evidence.is_symlink() or any(
            root and evidence.resolve().is_relative_to(root.resolve()) for root in (path, corpus)
        ):
            raise ToolchainError("probe checks need a new output directory outside the inputs")
        evidence.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=evidence.parent if evidence else None) as temp:
        output = Path(temp) / "checks"
        output.mkdir()
        try:
            result = _check(path, viewer, corpus, output, cross_check, timeout_ms)
        except (AttributeError, IndexError, KeyError, TypeError, EOFError, zipfile.BadZipFile) as error:
            raise ToolchainError(f"invalid device evidence: {error}") from error
        if evidence:
            (output / "checks.json").write_bytes((json.dumps(result, indent=2, sort_keys=True) + "\n").encode())
            publish_new(output, evidence)
        return result
