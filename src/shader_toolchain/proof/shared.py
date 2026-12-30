"""Bind a standalone proof to an independently compiled shared HLSL tree."""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..hlsl import SharedModule
from ..progress import Progress
from ..reconstruct import ToolchainError
from ..sbc import D3DCompiler


def snapshot_module(root: Path, module: SharedModule) -> None:
    """Write the same normalized source text used to populate the reader."""
    for path, text in module.files.items():
        file = root / path
        if file.exists():
            if file.read_bytes() != text.encode():
                raise ToolchainError(f"shared file changed while exporting: {path}")
        else:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(text.encode())


def check_shared(
    root: Path, records: list[dict], jobs: int, *, progress: Progress | None = None,
    phase: str = "verified shared HLSL",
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
        verified = {}
        for key, hashes in pool.map(compare, records):
            verified[key] = hashes
            if progress:
                progress(phase, len(verified), len(records))
        return verified
