"""Read standalone shader edits without changing a shared semantic module."""

from __future__ import annotations

import json
from pathlib import Path

from .hlsl import resolve_local_includes
from .reconstruct import ToolchainError


class SourceLibrary:
    """Map files in a full or filtered export back to their original selectors."""

    def __init__(self, path: Path, records: list[dict]):
        self.root = path.resolve()
        index = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
        if index.get("format_version") != 1 or not index.get("shaders"):
            raise ToolchainError(f"unrecognized or empty HLSL library: {path}")
        by_key = {s["selector"]: s for s in records if s.get("semantic_hlsl_path")}
        self.rows: dict[str, dict] = {}
        for row in index["shaders"]:
            key = row.get("selector")
            if key not in by_key or key in self.rows:
                raise ToolchainError(f"unknown or duplicate library selector: {key}")
            shader = by_key[key]
            if any(row.get(k) != shader[k] for k in ("source_name", "stage", "entry_point", "defines")):
                raise ToolchainError(f"{key}: library shader descriptor differs from the corpus")
            if "dxbc_sha256" in row and row["dxbc_sha256"] != shader.get("dxbc_sha256"):
                raise ToolchainError(f"{key}: library does not match the original DXBC")
            baseline = row.get("semantic_hlsl_token_sha256", row.get("hlsl_token_sha256"))
            if not baseline or baseline != shader.get("semantic_hlsl_token_sha256"):
                raise ToolchainError(f"{key}: library was exported from different semantic HLSL")
            self.rows[key] = row

    def __contains__(self, selector: str) -> bool:
        return selector in self.rows

    def read(self, selector: str) -> str:
        """Read the actual HLSL, including edits made after export."""
        if selector not in self:
            raise ToolchainError(f"{selector} is missing from the selected HLSL library")
        relative = self.rows[selector].get("source")
        if not isinstance(relative, str):
            raise ToolchainError(f"{selector}: missing library source path")
        file = (self.root / relative).resolve()
        if not file.is_relative_to(self.root) or file.suffix.lower() != ".hlsl":
            raise ToolchainError(f"{selector}: invalid library path {relative!r}")
        return resolve_local_includes(file.read_text(encoding="utf-8"), file, self.root)
