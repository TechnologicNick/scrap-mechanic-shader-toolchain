"""Rebuild existing semantic modules and their shared includes in isolation."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

from ..hlsl import (
    FACTORED_MARKER, FEATURE_MARKER, LOCAL_INCLUDE, SHARED_MARKER, hlsl_token_sha256,
    load_semantic_variants,
)
from ..reconstruct import ToolchainError
from ..sbc import D3DCompiler
from . import REGISTRY


def _headers(root: Path) -> Iterator[Path]:
    return (
        path for path in root.rglob("*")
        if path.suffix.lower() in {".h", ".hlsli", ".hlsl"} and path.is_file()
    )


def _snapshot(corpus: Path) -> dict[Path, bytes]:
    """Detect editor saves made while a long validation is running."""
    paths = [
        corpus / "manifest.json", *_headers(corpus / "semantic"),
        *(corpus / "metadata" / "semantic-variants").glob("*.json"),
    ]
    return {path.relative_to(corpus): hashlib.sha256(path.read_bytes()).digest() for path in paths}


def _consumers(root: Path, changed: set[Path]) -> set[str]:
    """Find includes of includes as well as modules that import a helper directly."""
    if not changed:
        return set()
    reverse: dict[Path, set[Path]] = {}
    for path in _headers(root):
        for name in LOCAL_INCLUDE.findall(path.read_text(encoding="utf-8")):
            reverse.setdefault((path.parent / name).resolve(), set()).add(path)
    pending = list(changed)
    visited = set()
    while pending:
        path = pending.pop()
        if path not in visited:
            visited.add(path)
            pending.extend(reverse.get(path, ()))
    return {path.stem for path in visited if path.parent == root}


def _check_fingerprints(root: Path, name: str, shaders: list[dict]) -> None:
    records = [s for s in shaders if s.get("semantic_hlsl_path")]
    if not records:
        return
    definitions = {s["selector"]: s["defines"] for s in records}
    bodies = load_semantic_variants(root / f"{name}.hlsl", root, definitions)
    for record in records:
        selector = record["selector"]
        if hlsl_token_sha256(bodies[selector]) != record["semantic_hlsl_token_sha256"]:
            raise ToolchainError(
                f"{name} {selector} contains edits. Save them before refreshing, or explicitly "
                f"select {name} with --replace-edits to regenerate it."
            )


def _retired_entries(corpus: Path, staging: Path, refreshed: dict[str, list[dict]]) -> set[Path]:
    """Retire only generated selector entries superseded by a shared module.

    The old fingerprints have already been checked. Keep unrelated files,
    entries with personal notes, and includes still referenced by other passes.
    """
    candidates = set()
    for name, records in refreshed.items():
        module = Path("semantic", name + ".hlsl")
        previous = corpus / module
        if not previous.is_file() or not (corpus / "semantic/include" / name).is_dir():
            continue
        old = previous.read_text(encoding="utf-8")
        new = (staging / module).read_text(encoding="utf-8")
        if FACTORED_MARKER not in old or SHARED_MARKER not in new:
            continue
        includes = set(LOCAL_INCLUDE.findall(old))
        for record in records:
            selector = record["selector"]
            path = f"include/{name}/{selector}.hlsl"
            if not re.fullmatch(r"SM_SHADER_[0-9A-F]{16}", selector) or path not in includes:
                continue
            entry = corpus / "semantic" / path
            if not entry.is_file() or entry.resolve() != entry:
                continue
            source = entry.read_text(encoding="utf-8")
            prefix = f"// {' '.join(record['defines'])}\n{FEATURE_MARKER}\n// SM_ENTRY_POINTS mainPS\n"
            rest = re.sub(r"^// SM_SPECIALIZE_HELPERS [12]\n", "", source.removeprefix(prefix))
            if source.startswith(prefix) and rest.startswith('#include "../') and not (
                "//" in rest or "/*" in rest
            ):
                candidates.add(entry)
    if not candidates:
        return set()
    # Consider the tree as it will look after publication. An edited module
    # can still include a legacy entry even if the original owner no longer does.
    for root in (corpus, staging):
        for path in _headers(root / "semantic"):
            relative = path.relative_to(root)
            if root == corpus and (staging / relative).is_file():
                continue
            for name in LOCAL_INCLUDE.findall(path.read_text(encoding="utf-8")):
                candidates.discard((corpus / relative.parent / name).resolve())
    return {path.relative_to(corpus) for path in candidates}


def _publish(
    staging: Path, corpus: Path, files: list[Path], *, previous_files: dict[Path, bytes] | None = None,
    retired: set[Path] | None = None,
) -> None:
    """Replace each file atomically, publishing the manifest last. Roll back on I/O failure."""
    backup = staging / "previous"
    published = []
    try:
        for relative in files:
            dest = corpus / relative
            if not dest.resolve().is_relative_to(corpus):
                raise ToolchainError(f"refusing to write outside corpus: {relative}")
            src = staging / relative
            contents = dest.read_bytes() if dest.is_file() else None
            if previous_files is not None:
                digest = hashlib.sha256(contents).digest() if contents is not None else None
                if digest != previous_files.get(relative):
                    raise ToolchainError(f"{relative} changed during refresh. Keeping the edit.")
            if retired and relative in retired:
                previous = backup / relative
                previous.parent.mkdir(parents=True, exist_ok=True)
                dest.replace(previous)
                published.append(relative)
                continue
            if contents is not None:
                if contents == src.read_bytes():
                    continue
                previous = backup / relative
                previous.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, previous)
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.replace(dest)
            published.append(relative)
    except BaseException:
        for relative in reversed(published):
            previous = backup / relative
            if previous.exists():
                previous.replace(corpus / relative)
            else:
                (corpus / relative).unlink()
        raise
    for directory in {(corpus / path).parent for path in published if retired and path in retired}:
        try:
            directory.rmdir()  # Only empty generated directories.
        except OSError:
            pass


def refresh_recipes(
    corpus: Path, modules: list[str], *, replace_edits: bool = False, revalidate_all: bool = False
) -> list[dict]:
    """Generate fresh helpers, including every consumer of a changed shared file."""
    requested = set(modules)
    if not requested or requested - REGISTRY.keys():
        raise ToolchainError(f"expected registered shader modules, got {modules!r}")
    corpus = corpus.resolve()
    previous_files = _snapshot(corpus)
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    records = manifest["shaders"]
    results = {r["name"]: r for r in manifest["summary"].get("semantic_recipes", [])}
    blobs = [b""] * (max(r["bundle_index"] for r in records) + 1)
    compiler = D3DCompiler()
    refreshed: dict[str, list[dict]] = {}
    with tempfile.TemporaryDirectory(dir=corpus.parent, prefix=".semantic-") as directory:
        staging = Path(directory)
        # Start with an empty semantic tree. Copy-once helpers must come from
        # the current package, even when reapplying a previously run recipe.
        shutil.copytree(corpus / "hlsl", staging / "hlsl")
        pending = requested.copy()
        while pending:
            for name in sorted(pending):
                shaders = [s for s in records if s["source_name"] == name]
                if not shaders or name not in REGISTRY:
                    raise ToolchainError(f"missing shader records or recipe for {name}")
                if name not in requested or not replace_edits:
                    _check_fingerprints(corpus / "semantic", name, shaders)
                for record in shaders:
                    if revalidate_all:
                        record.pop("semantic_validation_sha256", None)
                    data = (corpus / record["dxbc_path"]).read_bytes()
                    if hashlib.sha256(data).hexdigest() != record["dxbc_sha256"]:
                        raise ToolchainError(f"DXBC hash differs for {record['selector']}")
                    blobs[record["bundle_index"]] = data
                result = REGISTRY[name](staging, records, blobs, compiler)
                if result is None:
                    raise ToolchainError(f"{name} recipe did not recognize this corpus")
                results[name] = result
                refreshed[name] = shaders
            changed = set()
            for path in _headers(staging / "semantic" / "include"):
                current = corpus / path.relative_to(staging)
                if current.is_file() and path.read_bytes() != current.read_bytes():
                    changed.add(current)
            pending = _consumers(corpus / "semantic", changed) - refreshed.keys()

        # Catch two recipes writing different versions of the same helper.
        for name, shaders in refreshed.items():
            _check_fingerprints(staging / "semantic", name, shaders)
        manifest["summary"]["semantic_recipes"] = [
            results[name] for name in REGISTRY if name in results
        ] + [record for name, record in results.items() if name not in REGISTRY]
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        files = sorted(
            path.relative_to(staging) for folder in ("semantic", "metadata")
            for path in (staging / folder).rglob("*") if path.is_file()
        )
        retired = _retired_entries(corpus, staging, refreshed)
        _publish(
            staging, corpus, [*files, *sorted(retired), Path("manifest.json")],
            previous_files=previous_files, retired=retired,
        )
    return [results[name] for name in refreshed]
