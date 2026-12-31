"""Compile the selected HLSL and validate the resulting DXBC without fallback."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ..export import _selected_modules
from ..library import open_library
from ..materialize import expand_semantic_records, filter_semantic_records
from ..publish import publish_new
from ..reconstruct import ToolchainError
from ..reflect import ShaderReflector
from ..sbc import PROFILES, D3DCompiler, variant_flags
from .bindings import SHADER_FIELDS, Bindings
from .crosscheck import require_cvc5
from .order import Restoration, restore
from .solver import SUCCESS, Evidence, verify_bytecodes
from .tokens import Unsupported

DEFAULT_WORKERS = min(8, os.cpu_count() or 1)


@dataclass
class Source:
    shader: dict
    original: bytes
    hlsl: str
    # Only viewer exports request location probes. Their file order is the
    # tab order, separate from the expanded HLSL used for verification.
    files: dict[str, str] | None = None

    @classmethod
    def read(cls, corpus: Path, record: dict, hlsl: str) -> Source:
        key = record["selector"]
        if not re.fullmatch(r"SM_SHADER_[0-9A-F]{16}", key):
            raise ToolchainError(f"invalid selector {key!r}")
        path = (corpus / record["dxbc_path"]).resolve()
        if not path.is_relative_to(corpus / "dxbc"):
            raise ToolchainError(f"{key} references bytecode outside the DXBC directory")
        bytecode = path.read_bytes()
        if hashlib.sha256(bytecode).hexdigest() != record["dxbc_sha256"]:
            raise ToolchainError(f"DXBC hash differs for {key}")
        return cls({k: record[k] for k in SHADER_FIELDS if k in record}, bytecode, hlsl)


@dataclass
class Comparison:
    source: Source
    rebuilt: bytes | None
    evidence: Evidence
    locations: dict | None = None
    restored: Restoration | None = None

    def bind(self, bindings: Bindings) -> None:
        bindings.check(
            self.source.shader, self.source.original, self.rebuilt,
            self.restored.bytecode if self.restored else None,
        )

    def write(self, root: Path) -> None:
        directory = root / self.source.shader["selector"].removeprefix("SM_SHADER_")
        directory.mkdir()
        (directory / "input.hlsl").write_bytes(self.source.hlsl.encode())
        (directory / "original.dxbc").write_bytes(self.source.original)
        if self.rebuilt is not None:
            (directory / "rebuilt.dxbc").write_bytes(self.rebuilt)
        (directory / "result.json").write_bytes(_json(self.evidence.record))
        if self.evidence.smt2:
            (directory / "query.smt2").write_bytes(self.evidence.smt2.encode())
        if self.evidence.proof:
            (directory / "z3.proof").write_bytes(self.evidence.proof.encode())
        if self.evidence.witness:
            (directory / "witness.smt2").write_bytes(self.evidence.witness.encode())
        if self.restored:
            ordered = directory / "restored"
            ordered.mkdir()
            (ordered / "rebuilt.dxbc").write_bytes(self.restored.bytecode)
            if self.restored.evidence.smt2:
                (ordered / "query.smt2").write_bytes(self.restored.evidence.smt2.encode())
            if self.restored.evidence.proof:
                (ordered / "z3.proof").write_bytes(self.restored.evidence.proof.encode())


def _json(obj: object) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode()


@cache
def _native() -> tuple[D3DCompiler, ShaderReflector]:
    return D3DCompiler(), ShaderReflector()


def _check(
    source: Source, options: dict, restore_order: bool = False,
) -> tuple[bytes | None, Evidence, dict | None, Restoration | None]:
    compiler, reflector = _native()
    shader = source.shader
    try:
        rebuilt = compiler.compile_variant(source.hlsl, shader)
    except RuntimeError as error:
        rebuilt = None
        evidence = Evidence({
            "status": "compile-error", "reason": str(error).rstrip("\0 \r\n"),
            "original_sha256": hashlib.sha256(source.original).hexdigest(), "assumptions": [],
        })
    else:
        evidence = verify_bytecodes(source.original, rebuilt, reflector=reflector, **options)
    details = {
        **shader,
        "profile": PROFILES[shader["stage"]],
        "compiler_flags": variant_flags(shader),
        "source_sha256": hashlib.sha256(source.hlsl.encode()).hexdigest(),
    }
    evidence.record.update(details, ordered_only=options["ordered_only"])
    if evidence.proof:
        evidence.record["proof_sha256"] = hashlib.sha256(evidence.proof.encode()).hexdigest()
    locations = None
    if source.files and rebuilt:
        # Run expensive /Zi instrumentation in the same bounded worker pool
        # after validating the release bytes. It never feeds the prover.
        from ..source_map import source_map

        locations = source_map(compiler, shader, source.hlsl, rebuilt, source.files)
    restored = None
    if restore_order and evidence.record["status"] == "conditional" and rebuilt is not None:
        try:
            restored = restore(
                source.original, rebuilt, reflector=reflector, locations=locations,
                timeout_ms=options["timeout_ms"], keep_proof=options["keep_proof"],
                cross_check=options["cross_check"],
            )
        except Unsupported as error:
            raise ToolchainError(f"{shader['selector']}: {error}") from error
        restored.evidence.record.update(details, ordered_only=True)
        evidence.record["restored"] = restored.evidence.record
    return rebuilt, evidence, locations, restored


def comparisons(
    sources: Iterable[Source], *, jobs: int = DEFAULT_WORKERS, timeout_ms: int = 5000,
    ordered_only: bool = False, keep_proof: bool = False, cross_check: bool = False,
    restore_order: bool = False,
) -> Iterator[Comparison]:
    """Bound memory even for thousands of large, independent SSA graphs."""
    if jobs < 1 or timeout_ms < 1:
        raise ToolchainError("jobs and timeout must be positive")
    if ordered_only and restore_order:
        raise ToolchainError("--ordered-only checks raw FXC. Use --restore-order alone to check both.")
    if cross_check:
        require_cvc5()
    options = dict(
        ordered_only=ordered_only, keep_proof=keep_proof, timeout_ms=timeout_ms, cross_check=cross_check,
    )
    if jobs == 1:
        for source in sources:
            yield Comparison(source, *_check(source, options, restore_order))
        return
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        pending = deque()
        for source in sources:
            pending.append((source, pool.submit(_check, source, options, restore_order)))
            if len(pending) >= 3 * jobs:
                first, result = pending.popleft()
                yield Comparison(first, *result.result())
        for first, result in pending:
            yield Comparison(first, *result.result())


def summarize_restored(rows: list[dict]) -> dict:
    """Keep the original classification even when a stronger backend is available."""
    outputs = [row.get("restored", row) for row in rows]
    changed = [row["operand_order"] for row in outputs if "operand_order" in row]
    return {
        "statuses": Counter(row["status"] for row in outputs),
        "changed": len(changed),
        "instructions": sum(len(plan["swaps"]) for plan in changed),
        "splits": sum(plan["splits"] for plan in changed),
        "obligations": sum(r.get("obligations", 0) for r in outputs),
        "loops": sum(r.get("loops", 0) for r in outputs),
        "cross_checked": sum(r.get("cross_check", {}).get("checked", False) for r in outputs),
    }


def summarize(rows: list[dict]) -> dict:
    by_module = defaultdict(Counter)
    statuses, assumptions, instances = Counter(), Counter(), Counter()
    for row in rows:
        by_module[row["source_name"]][row["status"]] += 1
        statuses[row["status"]] += 1
        assumptions.update(row["assumptions"])
        instances.update(row.get("symmetry_instances", {}))
    return {
        "modules": len(by_module),
        "variants": len(rows),
        "by_module": dict(by_module),
        "statuses": statuses,
        "layouts": Counter(r["layout"]["kind"] for r in rows if "layout" in r),
        "assumptions": assumptions,
        "symmetry_instances": instances,
        "obligations": sum(r.get("obligations", 0) for r in rows),
        "loops": sum(r.get("loops", 0) for r in rows),
        "cross_checked": sum(r.get("cross_check", {}).get("checked", False) for r in rows),
        "unresolved": sum(count for key, count in statuses.items() if key not in SUCCESS),
        **({"restored": summarize_restored(rows)} if any("restored" in r for r in rows) else {}),
    }


def _output(path: Path, corpus: Path) -> Path:
    if path.exists() or path.is_symlink():
        raise ToolchainError(f"output path already exists: {path}")
    if path.resolve().is_relative_to(corpus):
        raise ToolchainError("write proof results outside the reconstructed corpus")
    return path.resolve()


def prove_corpus(
    corpus: Path, *, modules: list[str] | None = None, selector: str | None = None,
    stage: str | None = None, required_defines: list[str] | None = None,
    excluded_defines: list[str] | None = None, library: Path | None = None,
    shared: Path | None = None, report: Path | None = None, evidence: Path | None = None,
    jobs: int | None = None, timeout_ms: int = 5000, ordered_only: bool = False,
    keep_proof: bool = False, cross_check: bool = False,
    fp32: bool = False, original_cache: Path | None = None,
    rebuilt_cache: Path | None = None, require_all: bool = False,
    restore_order: bool = False, restored_cache: Path | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    corpus = corpus.resolve()
    if keep_proof and not evidence:
        raise ToolchainError("--proof-tree requires --evidence DIR")
    if report:
        report = _output(report, corpus)
    if evidence:
        evidence = _output(evidence, corpus)
        if report and (report.is_relative_to(evidence) or evidence.is_relative_to(report)):
            raise ToolchainError("the evidence directory already includes report.json, use a separate --report")
    records, groups = _selected_modules(corpus, modules)
    files = open_library(records, library=library, shared=shared)
    if selector is not None:
        selector = "SM_SHADER_" + selector.upper().removeprefix("SM_SHADER_")
    selected = {}
    seen = set()
    for name, group in groups.items():
        matches = filter_semantic_records(
            group, selector=selector, stage=stage, required_defines=required_defines,
            excluded_defines=excluded_defines,
        )
        matches = [r for r in matches if files is None or r["selector"] in files]
        for record in matches:
            if record["selector"] in seen:
                raise ToolchainError(f"duplicate shader selector {record['selector']}")
            seen.add(record["selector"])
        if matches:
            selected[name] = matches
    if not seen:
        raise ToolchainError("no shaders match the selected sources and filters")
    manifest = json.loads((corpus / "manifest.json").read_bytes()) if (
        original_cache or rebuilt_cache or restored_cache
    ) else {"shaders": records}
    bindings = Bindings(seen, manifest, original_cache, rebuilt_cache, require_all, restored_cache)

    def sources() -> Iterator[Source]:
        for name, matches in selected.items():
            group = groups[name]
            if files is None:
                for record in group:
                    path = (corpus / record["semantic_hlsl_path"]).resolve()
                    if not path.is_relative_to(corpus / "semantic"):
                        raise ToolchainError(f"module outside semantic directory: {path}")
                bodies = expand_semantic_records(
                    corpus, group, selector={record["selector"] for record in matches},
                )
            for record in sorted(matches, key=lambda s: s["selector"]):
                key = record["selector"]
                hlsl = files.read(key) if files is not None else bodies[key]
                yield Source.read(corpus, record, hlsl)

    rows = []
    jobs = min(len(seen), jobs if jobs is not None else DEFAULT_WORKERS)
    if evidence:
        evidence.parent.mkdir(parents=True, exist_ok=True)
    with (tempfile.TemporaryDirectory(dir=evidence.parent) if evidence else nullcontext()) as temp:
        dest = Path(temp) / "evidence" if temp else None
        if dest:
            dest.mkdir()
        for item in comparisons(
            sources(), jobs=jobs, timeout_ms=timeout_ms,
            ordered_only=ordered_only, keep_proof=keep_proof, cross_check=cross_check,
            restore_order=restore_order or restored_cache is not None,
        ):
            item.bind(bindings)
            if dest:
                item.write(dest)
            rows.append(item.evidence.record)
            if progress:
                progress(len(rows), len(seen))
        summary = summarize(rows)
        summary["source"] = "standalone" if library else "shared" if shared else "semantic"
        result = {"format_version": 1, "summary": summary, "shaders": rows}
        bindings.report(result)
        if fp32:
            from .fp32 import coverage, prove_laws

            result["fp32"] = prove_laws(
                evidence=dest / "fp32" if dest else None, cross_check=cross_check,
                timeout_ms=timeout_ms, keep_proof=keep_proof,
            )
            summary["fp32"] = coverage(rows, result["fp32"])
        if dest and evidence:
            (dest / "report.json").write_bytes(_json(result))
            _output(evidence, corpus)
            publish_new(dest, evidence)
        if report:
            report.parent.mkdir(parents=True, exist_ok=True)
            with report.open("xb") as file:
                file.write(_json(result))
    return result
