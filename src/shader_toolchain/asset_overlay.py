"""Preview tracked HLSL edits inside a disposable copy of the semantic sources."""
from __future__ import annotations

import io
import re
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from .reconstruct import ToolchainError, repository_root

ASSETS = Path("src/shader_toolchain/recipes/assets")


@lru_cache(maxsize=2)
def baseline(commit: str) -> dict[str, str]:
    archive = subprocess.run(
        ["git", "archive", "--format=tar", commit, "--", ASSETS.as_posix()],
        cwd=repository_root(), capture_output=True, check=False,
    )
    if archive.returncode:
        raise ToolchainError(archive.stderr.decode(errors="replace"))
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as files:
        return {Path(f.name).name: files.extractfile(f).read().decode().replace("\r\n", "\n")
                for f in files if f.isfile() and f.name.endswith(".hlsl")}


def resolve_commit(ref: str) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"],
        cwd=repository_root(), capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise ToolchainError(f"unknown Git commit for the generated assets: {ref}")
    return result.stdout.strip()


def substitute(files, changes):
    """Match only entire blocks of lines, including every shared consumer."""
    spans = {}
    for name, (old, new) in changes.items():
        matched = False
        for path, text in files.items():
            block = old.strip()
            if not block or block not in text:
                continue
            for match in re.finditer(r"(?m)^" + re.escape(block) + "$", text):
                spans.setdefault(path, []).append((*match.span(), new.rstrip()))
                matched = True
        if not matched:
            raise ToolchainError(f"no complete match for {name} in the corpus, check --assets-ref")
    result = dict(files)
    for path, edits in spans.items():
        text = files[path]
        last = len(text)
        for start, end, value in sorted(edits, reverse=True):
            if end > last:
                raise ToolchainError(f"overlapping recipe assets in {path}")
            text = text[:start] + value + text[end:]
            last = start
        result[path] = text
    return result


@contextmanager
def overlay(corpus: Path, commit: str):
    old = baseline(commit)
    root = repository_root() / ASSETS
    current = {p.name: p.read_text(encoding="utf-8") for p in root.glob("*.hlsl")}
    if current.keys() != old.keys():
        raise ToolchainError("added or removed recipe assets need a recipe refresh")
    changes = {name: (text, current[name]) for name, text in old.items() if current[name] != text}
    if any(name.endswith("_fixture.hlsl") for name in changes):
        raise ToolchainError("fixture edits require a fresh execution test outside --assets-ref")
    semantic = corpus / "semantic"
    if not changes:
        yield semantic
        return
    files = {path.relative_to(semantic): path.read_text(encoding="utf-8")
             for path in semantic.rglob("*") if path.suffix.lower() in {".hlsl", ".hlsli", ".h"}}
    with tempfile.TemporaryDirectory(prefix="sm-asset-check-") as temp:
        for path, text in substitute(files, changes).items():
            target = Path(temp) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        yield Path(temp)
