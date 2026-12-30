"""Bind a standalone proof to an independently compiled shared HLSL tree."""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

from ..hlsl import SharedModule
from ..reconstruct import ToolchainError
from ..sbc import D3DCompiler


def check_shared(
    root: Path, records: list[dict], jobs: int, *, archive: ZipFile | None = None,
) -> dict[str, dict[str, str]]:
    """Check the exact FXC input to the existing proofs, before operand restoration.

    Directly compile the entry points with the supplied feature guards and
    includes. No specialization pass, standalone files or iteration cache.
    """
    modules = {}
    files = {}
    for name in sorted({record["source_name"] for record in records}):
        module = modules[name] = SharedModule.read(root, name)
        for path, text in module.files.items():
            if files.setdefault(path, text) != text:
                raise ToolchainError(f"shared file changed while loading: {path}")

    if archive is not None:
        entries = [p for p in archive.namelist() if p.startswith("shared/")]
        if sorted(entries) != sorted("shared/" + path for path in files):
            raise ToolchainError("archive shared files differ from the selected include trees")
        for path, text in files.items():
            if archive.read("shared/" + path) != text.encode():
                raise ToolchainError(f"shared archive source differs: {path}")

    compiler = D3DCompiler()

    def compare(record: dict) -> tuple[str, dict[str, str]]:
        key = record["selector"]
        source = modules[record["source_name"]].compiler_source(record["defines"])
        try:
            candidate = compiler.compile_variant(source, record)
        except RuntimeError as error:
            raise ToolchainError(f"{key}: shared compilation failed: {error}") from error
        digest = hashlib.sha256(candidate).hexdigest()
        if digest != record["rebuilt_sha256"]:
            raise ToolchainError(
                f"{key}: shared FXC output differs from the verified program. "
                "Use prove --shared to validate these sources separately."
            )
        return key, {"source_sha256": hashlib.sha256(source.encode()).hexdigest(), "rebuilt_sha256": digest}

    with ThreadPoolExecutor(max_workers=min(jobs, len(records))) as pool:
        return dict(pool.map(compare, records))
