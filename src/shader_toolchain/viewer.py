"""Build a self-contained, file://-compatible browser for exported HLSL."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from importlib.resources import files
from pathlib import Path

from .compare import normalized_assembly
from .reconstruct import ToolchainError
from .reflect import ShaderReflector, linkage_mismatch
from .sbc import D3DCompiler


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


def write_viewer(corpus: Path, root: Path, records: list[dict], rows: list[dict]) -> None:
    """Prepare a catalogue and one lazily loaded source bundle per module."""
    assets = files("shader_toolchain").joinpath("reader")
    data = root / "_reader"
    data.mkdir()
    for path in (root / "index.html", data / "viewer.css", data / "code.js", data / "viewer.js"):
        path.write_bytes(assets.joinpath(path.name).read_bytes())

    compiler = D3DCompiler()
    reflector = ShaderReflector()
    originals = {s["selector"]: s for s in records}
    groups = defaultdict(list)
    for row in rows:
        groups[row["source_name"]].append(row)
    catalog = []
    for name, variants in groups.items():
        module = _Module()
        for row in variants:
            selector = row["selector"]
            original = originals[selector]
            path = (corpus / original["dxbc_path"]).resolve()
            if not path.is_relative_to(corpus / "dxbc"):
                raise ToolchainError(f"{selector} references bytecode outside the DXBC directory")
            bytecode = path.read_bytes()
            if hashlib.sha256(bytecode).hexdigest() != original["dxbc_sha256"]:
                raise ToolchainError(f"DXBC hash differs for {selector}")

            abi = reflector.abi(bytecode, include_bindings=True)
            assembly = normalized_assembly(bytecode, compiler).splitlines()
            first = next((i for i, line in enumerate(assembly)
                          if line.strip() and not line.startswith("//")), len(assembly))
            paths = [row["source"], row["bindings"], *row["libraries"]]
            module.code[selector] = [
                *(module.text((root / p).read_text(encoding="utf-8")) for p in paths),
                module.text("\n".join(assembly[first:])),
                module.text("\n".join(assembly[:first]).rstrip()),
            ]
            catalog.append({
                **{k: v for k, v in row.items() if k != "hlsl_token_sha256"},
                "signature": module.signature(row["stage"], abi),
            })
        _script(data / f"module-{name}.js", "loadShaderModule", {
            "name": name, "lines": list(module.lines), "code": module.code, "links": module.links(),
        })
    _script(data / "catalog.js", "loadShaderCatalog", catalog)
