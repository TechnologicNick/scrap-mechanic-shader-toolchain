"""Reproduce the claim from the captured FXC input and both byte streams.

A bundle is a reproducible experiment, not a signature. The optional corpus
binds its original shader and descriptor to an independent local copy.
Neither saved SMT commands nor saved proof terms are executed.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path

from ..hlsl import resolve_local_includes
from ..progress import Progress
from ..reconstruct import ToolchainError
from .batch import DEFAULT_WORKERS, Source, comparisons, summarize
from .bindings import SHADER_FIELDS, Bindings
from .shared import check_shared
from .solver import SUCCESS


def _digest(row: dict, key: str, data: bytes) -> None:
    if hashlib.sha256(data).hexdigest() != row.get(key + "_sha256"):
        raise ToolchainError(f"{row['selector']}: {key} SHA-256 mismatch")


def _unpack(
    data: dict, row: dict, bindings: Bindings, report: dict | None = None,
) -> tuple[bytes, bytes, bytes, bytes]:
    if data["record"] != row:
        raise ToolchainError(f"{row['selector']}: result differs from the report")
    ordered = None
    if "restored" in data.get("packing", {}) and row["status"] == "conditional" and "restored" not in row:
        raise ToolchainError(f"{row['selector']}: missing restored program for cache capture")
    if "restored" in row or "restored" in data:
        restored = row["restored"]
        candidate = data["restored"]
        ordered = base64.b64decode(candidate["rebuilt"]["binary"], validate=True)
        _digest(restored, "rebuilt", ordered)
        if candidate["query"] or "query_sha256" in restored:
            _digest(restored, "query", candidate["query"].encode())
    before = base64.b64decode(data["original"]["binary"], validate=True)
    after = base64.b64decode(data["rebuilt"]["binary"], validate=True)
    bindings.verify_capture(row["selector"], data.get("packing", {}), before, after, ordered, report)
    return data["input"].encode(), before, after, data["query"].encode()


def _viewer(
    root: Path, row: dict, entry: dict, bindings: Bindings, report: dict,
) -> tuple[bytes, bytes, bytes, bytes]:
    """Read the inert payload and check it still describes the on-disk export."""
    key = row["selector"][10:]
    script = (root / "_reader" / "diff" / f"{key}.js").read_text(encoding="utf-8").strip()
    if not script.startswith("loadShaderDiff(") or not script.endswith(");"):
        raise ToolchainError(f"{key}: invalid viewer payload")
    envelope = json.loads(script[len("loadShaderDiff("):-2])
    if envelope["id"] != key:
        raise ToolchainError(f"{key}: wrong viewer payload")
    data = json.loads(gzip.decompress(base64.b64decode(envelope["gzip"], validate=True)))
    file = (root / entry["source"]).resolve()
    if not file.is_relative_to(root) or file.suffix.lower() != ".hlsl":
        raise ToolchainError(f"{key}: invalid library path")
    expanded = resolve_local_includes(file.read_text(encoding="utf-8"), file, root)
    if expanded != data["input"]:
        raise ToolchainError(f"{key}: the exported HLSL changed after validation")
    if any(entry.get(k) != row.get(k) for k in SHADER_FIELDS):
        raise ToolchainError(f"{key}: the library shader descriptor changed")
    return _unpack(data, row, bindings, report)


def _directory(root: Path, row: dict) -> tuple[bytes, bytes, bytes, bytes]:
    if json.loads((root / "result.json").read_bytes()) != row:
        raise ToolchainError(f"{row['selector']}: result differs from the report")
    if "proof_sha256" in row:
        _digest(row, "proof", (root / "z3.proof").read_bytes())
    ordered = root / "restored"
    if "restored" in row or ordered.exists():
        extra = row["restored"]
        _digest(extra, "rebuilt", (ordered / "rebuilt.dxbc").read_bytes())
        if "query_sha256" in extra or (ordered / "query.smt2").exists():
            _digest(extra, "query", (ordered / "query.smt2").read_bytes())
        if "proof_sha256" in extra:
            _digest(extra, "proof", (ordered / "z3.proof").read_bytes())
    query = root / "query.smt2"
    return (
        (root / "input.hlsl").read_bytes(), (root / "original.dxbc").read_bytes(),
        (root / "rebuilt.dxbc").read_bytes(), query.read_bytes() if query.exists() else b"",
    )


def _index(rows: list[dict]) -> dict[str, dict]:
    by_key = {row["selector"]: row for row in rows}
    if not by_key or len(by_key) != len(rows) or not all(
        re.fullmatch(r"SM_SHADER_[0-9A-F]{16}", key) for key in by_key
    ):
        raise ToolchainError("missing, invalid or duplicate replay selector")
    return by_key


def _load(root: Path) -> tuple[dict[str, dict], Callable, dict | None, tuple[Path, dict] | None]:
    if root.is_file() and root.name in {"report.json", "proofs.json", "result.json"}:
        root = root.parent
    if root.is_file():
        bundle = json.loads(root.read_bytes())
        return _index([bundle["record"]]), lambda row, b: _unpack(bundle, row, b), bundle.get("fp32"), None
    if (root / "result.json").is_file():
        row = json.loads((root / "result.json").read_bytes())
        return _index([row]), lambda row, _: _directory(root, row), None, None
    viewer = (root / "proofs.json").is_file()
    report = json.loads((root / ("proofs.json" if viewer else "report.json")).read_bytes())
    rows = _index(report["shaders"])
    if report["format_version"] != 1 or report["summary"]["variants"] != len(rows):
        raise ToolchainError("invalid proof report version or variant count")
    laws = report.get("fp32")
    if laws:
        from .fp32 import lemmas

        folder = root / "fp32"
        if json.loads((folder / "laws.json").read_bytes()) != laws:
            raise ToolchainError("FP32 results differ from the report")
        for lemma in lemmas():
            saved = (folder / f"{lemma.name}.smt2").read_bytes()
            if saved != lemma.query.encode():
                raise ToolchainError(f"{lemma.name}: FP32 query changed")
            proof = laws["lemmas"][lemma.name].get("proof_sha256")
            if proof and hashlib.sha256((folder / f"{lemma.name}.proof").read_bytes()).hexdigest() != proof:
                raise ToolchainError(f"{lemma.name}: FP32 proof hash mismatch")
    if viewer:
        index = _index(json.loads((root / "index.json").read_bytes())["shaders"])
        if index.keys() != rows.keys():
            raise ToolchainError("library selectors differ from proof report")
        embedded = None
        if "shared" in report or "matched_shared" in report["summary"]:
            if report["shared"].keys() != rows.keys() or report["summary"]["matched_shared"] != len(rows):
                raise ToolchainError("incomplete shared source report")
            shared = root / "shared"
            if shared.resolve().parent != root or shared.resolve() != shared:
                raise ToolchainError("invalid shared source directory")
            embedded = shared, report["shared"]
        return rows, lambda row, b: _viewer(root, row, index[row["selector"]], b, report), laws, embedded
    return rows, lambda row, _: _directory(root / row["selector"][10:], row), laws, None


def replay(
    root: Path, *, corpus: Path | None = None, selector: str | None = None,
    jobs: int | None = None, timeout_ms: int = 10000, cross_check: bool = False,
    fp32: bool = False, original_cache: Path | None = None,
    rebuilt_cache: Path | None = None, require_all: bool = False, restored_cache: Path | None = None,
    shared: Path | None = None,
    progress: Callable[[int, int], None] | None = None,
    shared_progress: Progress | None = None,
) -> dict:
    """Rebuild the archived HLSL and require byte-for-byte identical queries."""
    try:
        rows, load, saved_laws, embedded = _load(root.resolve())
        if selector:
            key = "SM_SHADER_" + selector.upper().removeprefix("SM_SHADER_")
            if key not in rows:
                raise ToolchainError(f"selector missing from evidence: {key}")
            rows = {key: rows[key]}
        manifest = None
        if corpus:
            corpus = corpus.resolve()
            manifest = json.loads((corpus / "manifest.json").read_bytes())
            originals = _index(manifest["shaders"])
        bindings = Bindings(set(rows), manifest, original_cache, rebuilt_cache, require_all, restored_cache)
        restore_order = restored_cache is not None or any("restored" in row for row in rows.values())
        if restore_order and any(
            (row["status"] == "conditional") != ("restored" in row) for row in rows.values()
        ):
            raise ToolchainError("missing or unexpected restored compiler result")
        modes = {row["ordered_only"] for row in rows.values()}
        if len(modes) != 1 or type(next(iter(modes))) is not bool:
            raise ToolchainError("inconsistent validation modes")

        def sources() -> Iterator[Source]:
            for key, row in rows.items():
                if row["status"] not in SUCCESS:
                    raise ToolchainError(f"{key}: no successful equivalence claim to replay")
                source, before, after, query = load(row, bindings)
                _digest(row, "source", source)
                _digest(row, "original", before)
                _digest(row, "rebuilt", after)
                if query or "query_sha256" in row:
                    _digest(row, "query", query)
                shader = {k: row[k] for k in SHADER_FIELDS if k in row}
                item = Source(shader, before, source.decode("utf-8"))
                if corpus and (
                    key not in originals or item != Source.read(corpus, originals[key], item.hlsl)
                ):
                    raise ToolchainError(f"{key}: original shader differs from the reference corpus")
                yield item

        fresh = []
        for comparison in comparisons(
            sources(), jobs=min(len(rows), DEFAULT_WORKERS if jobs is None else jobs),
            ordered_only=modes.pop(), timeout_ms=timeout_ms, cross_check=cross_check,
            restore_order=restore_order,
        ):
            actual = comparison.evidence.record
            saved = rows[actual["selector"]]
            # Solver versions and proof trees may differ. The exact compiled
            # program, generated formula and every stated condition must match.
            variable = {"solver", "proof_rule", "proof_sha256", "cross_check"}
            if "restored" in saved:
                # The path from HLSL to the second binary must be reproducible.
                # Derive the plan afresh. Never apply instructions from a bundle.
                new, old = actual["restored"], saved["restored"]
                fields = (old.keys() | new.keys()) - variable
                if "layout" not in old:
                    fields.discard("layout")
                if any(new.get(k) != old.get(k) for k in fields):
                    raise ToolchainError(f"{saved['selector']}: restored proof or operand plan differs")
                variable.add("restored")
            # The instruction-level explanation is additional evidence. Old
            # bundles predate it. Reproduce every layout claim that is present.
            if "layout" not in saved:
                variable.add("layout")
            # Earlier snapshots have no per-operation counts. They still
            # require a matching SMT hash and a fresh audit of every premise.
            if "symmetry_instances" not in saved:
                variable.add("symmetry_instances")
            changed = sorted(
                k for k in (actual.keys() | saved.keys()) - variable if actual.get(k) != saved.get(k)
            )
            # Early viewer exports inlined each operand swap in its SSA
            # definition. Accept only the exact old query regenerated from
            # these same bytes, after proving the new, explicit form.
            if (
                changed == ["query_sha256"] and comparison.evidence.inlined_sha256
                and saved["query_sha256"] == comparison.evidence.inlined_sha256
            ):
                changed.clear()
                actual["previous_query_sha256"] = saved["query_sha256"]
            # A proof using fewer equations also justifies the old claim.
            # Match both the exact historic bytes and the extra premises.
            previous = comparison.evidence.previous
            if (
                previous and set(changed) <= {"assumptions", "query_sha256", "symmetry_instances"}
                and saved.get("query_sha256") in previous["hashes"]
                and saved["assumptions"] == previous["assumptions"]
                and saved.get("symmetry_instances", previous["symmetry_instances"])
                == previous["symmetry_instances"]
            ):
                changed.clear()
                actual["previous_query_sha256"] = saved["query_sha256"]
            if changed:
                raise ToolchainError(
                    f"{saved['selector']}: replay differs in {', '.join(changed)}. "
                    + actual.get("reason", "Regenerate the evidence if the toolchain changed.")
                )
            comparison.bind(bindings)
            fresh.append(actual)
            if progress:
                progress(len(fresh), len(rows))
        summary = summarize(fresh)
        summary.update({"source": "replay", "matched_corpus": corpus is not None})
        result = {"format_version": 1, "summary": summary, "shaders": fresh}
        bindings.report(result)
        if embedded:
            directory, stored = embedded
            actual = check_shared(
                directory, fresh, jobs or DEFAULT_WORKERS, progress=shared_progress,
                phase="verified embedded shared HLSL",
            )
            if actual != {key: stored[key] for key in rows}:
                raise ToolchainError("embedded shared inputs differ from the proof report")
            result["shared"] = actual
            summary["matched_shared"] = len(actual)
        if shared is not None and (not embedded or shared.resolve() != embedded[0]):
            if embedded:
                result["embedded_shared"] = result["shared"]
                summary["matched_embedded_shared"] = len(result["shared"])
            result["shared"] = check_shared(shared, fresh, jobs or DEFAULT_WORKERS, progress=shared_progress)
            summary["matched_shared"] = len(result["shared"])
        if fp32 or saved_laws:
            from .fp32 import coverage, prove_laws

            laws = prove_laws(cross_check=cross_check, timeout_ms=timeout_ms)
            if saved_laws and (
                saved_laws["profile"] != laws["profile"] or saved_laws["policy"] != laws["policy"]
                or saved_laws["lemmas"].keys() != laws["lemmas"].keys()
                or any(
                    saved_laws["lemmas"][name][field] != record[field]
                    for name, record in laws["lemmas"].items()
                    for field in ("query_sha256", "solver_result", "requires")
                )
            ):
                raise ToolchainError("replayed FP32 lemmas differ from the saved evidence")
            result["fp32"] = laws
            summary["fp32"] = coverage(fresh, laws)
        return result
    except (AttributeError, TypeError, KeyError, EOFError, zlib.error) as error:
        raise ToolchainError(f"invalid replay evidence: {error}") from error
