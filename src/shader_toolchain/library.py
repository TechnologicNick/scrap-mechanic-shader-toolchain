"""Compile edits from an exported library or an unpacked shared source tree."""

from __future__ import annotations

import json
from pathlib import Path

from .hlsl import SharedModule, resolve_local_includes, semantic_module_variants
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


class SharedLibrary:
    """Snapshot the supplied modules, borrowing only descriptors from the corpus.

    An archive can contain a subset of the modules. Look up every include in
    the archive itself so an incomplete tree cannot borrow a different helper.
    """

    def __init__(self, path: Path, records: list[dict]):
        names = {p.stem for p in path.glob("*.hlsl")}
        if not names:
            raise ToolchainError(f"no shared HLSL modules in {path}")
        grouped: dict[str, list[dict]] = {}
        self.rows: dict[str, dict] = {}
        for shader in records:
            name = shader["source_name"]
            if name in names and shader.get("semantic_hlsl_path"):
                grouped.setdefault(name, []).append(shader)
                self.rows[shader["selector"]] = shader
        self.modules: dict[str, SharedModule] = {}
        files: dict[str, str] = {}
        for name in sorted(grouped):
            module = SharedModule.read(path, name)
            for relative, source in module.files.items():
                if files.setdefault(relative, source) != source:
                    raise ToolchainError(f"shared file changed while loading: {relative}")
            self.modules[name] = module
        # A header may live beside its including module. Only treat a
        # top-level file as an unknown module if no known module reaches it.
        if unknown := {name for name in names - grouped.keys() if f"{name}.hlsl" not in files}:
            raise ToolchainError(f"unknown shared HLSL modules: {', '.join(sorted(unknown))}")
        self._grouped = grouped

    def __contains__(self, selector: str) -> bool:
        return selector in self.rows

    def read(self, selector: str) -> str:
        """Compile through FXC with the real feature guards and entry point."""
        if selector not in self:
            raise ToolchainError(f"{selector} is missing from the shared HLSL tree")
        shader = self.rows[selector]
        return self.modules[shader["source_name"]].compiler_source(shader["defines"])

    def specialized(self) -> dict[str, str]:
        """Compare only active code with each variant's original fingerprint."""
        result = {}
        for name, records in self._grouped.items():
            result.update(semantic_module_variants(
                self.modules[name].expanded,
                {s["selector"]: s["defines"] for s in records},
                entry_points={s["selector"]: s["entry_point"] for s in records},
            ))
        return result


def open_library(
    records: list[dict], *, library: Path | None, shared: Path | None,
) -> SourceLibrary | SharedLibrary | None:
    if library is not None and shared is not None:
        raise ToolchainError("choose either --library or --shared")
    if shared is not None:
        return SharedLibrary(shared, records)
    if library is not None:
        return SourceLibrary(library, records)
    return None
