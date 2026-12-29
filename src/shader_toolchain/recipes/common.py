"""Shared emission and validation machinery for semantic shader recipes."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from ..hlsl import load_semantic_records, render_shared_module
from ..material_fixture import material_execution, pixel_output_layout
from ..reflect import ShaderReflector
from .validation import validate_variants


def semantic_worker_count(task_count: int) -> int:
    """Choose the bounded semantic validation pool size."""
    configured = os.environ.get("SM_SHADERS_JOBS")
    try:
        requested = int(configured) if configured is not None else (os.cpu_count() or 1)
    except ValueError as error:
        raise RuntimeError("SM_SHADERS_JOBS must be an integer") from error
    if requested < 1:
        raise RuntimeError("SM_SHADERS_JOBS must be at least one")
    return min(requested, task_count) if task_count else 0


def asset(name: str) -> str:
    return (Path(__file__).parent / "assets" / name).read_text(encoding="utf-8")


def ensure_asset_include(staging: Path, filename: str) -> None:
    """Copy a shared semantic helper into the generated include directory."""
    include_dir = staging / "semantic" / "include"
    include_dir.mkdir(parents=True, exist_ok=True)
    path = include_dir / filename
    if not path.exists():
        path.write_text(asset(filename), encoding="utf-8", newline="\n")


def write_recovered_cbuffer(staging: Path, filename: str, declaration: str) -> None:
    """Share only declarations with the same physical layout and field names."""
    include_dir = staging / "semantic" / "include"
    include_dir.mkdir(parents=True, exist_ok=True)
    path = include_dir / filename
    contents = f"// Exact declaration recovered from DXBC reflection.\n{declaration}\n"
    # A pass with the buffer optimized away can still include its declaration
    # from the checked-in assets. Generation order must not select the layout.
    template = Path(__file__).parent / "assets" / filename
    if template.is_file() and template.read_text(encoding="utf-8") != contents:
        raise RuntimeError(f"recovered cbuffer differs from the shared asset {filename}")
    if path.exists():
        if path.read_text(encoding="utf-8") != contents:
            raise RuntimeError(f"conflicting recovered cbuffer declarations for {filename}")
        return
    path.write_text(contents, encoding="utf-8", newline="\n")


def _cbuffer_span(source: str, cbuffer_name: str) -> tuple[int, int]:
    """Locate a complete reflected buffer, including nested structures."""
    match = re.search(rf"^cbuffer {re.escape(cbuffer_name)}\b", source, re.MULTILINE)
    if not match:
        raise RuntimeError(f"source does not declare {cbuffer_name}")
    start = match.start()
    opening = source.find("{", start)
    if opening < 0:
        raise RuntimeError(f"{cbuffer_name} declaration has no body")
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return start, index + 1
    raise RuntimeError(f"unterminated {cbuffer_name} declaration")


def ensure_recovered_cbuffer_include(
    staging: Path,
    source_name: str,
    cbuffer_name: str,
    filename: str,
) -> None:
    """Reuse an exact reflected cbuffer declaration from the mechanical lift."""
    module = (staging / "hlsl" / f"{source_name}.hlsl").read_text(
        encoding="utf-8"
    )
    start, end = _cbuffer_span(module, cbuffer_name)
    write_recovered_cbuffer(staging, filename, module[start:end])


def replace_cbuffer_with_include(
    source: str, cbuffer_name: str, filename: str
) -> str:
    """Replace one balanced cbuffer declaration with its recovered ABI include."""
    start, end = _cbuffer_span(source, cbuffer_name)
    while end < len(source) and source[end] in " \t\r\n":
        end += 1
    return source[:start] + f'#include "include/{filename}"\n\n' + source[end:]


def emit_validated_module(
    staging: Path,
    shaders: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
    *,
    recipe_name: str,
    shared_source: str,
    executions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Emit, compile, reflect, and fingerprint one complete semantic module."""
    semantic_root = staging / "semantic"
    semantic_root.mkdir(parents=True, exist_ok=True)
    module_path = semantic_root / f"{recipe_name}.hlsl"
    module = render_shared_module(recipe_name, shared_source)
    module_path.write_text(module, encoding="utf-8", newline="\n")
    expanded = load_semantic_records(module_path, semantic_root, shaders)
    metadata_dir = staging / "metadata" / "semantic-variants"
    metadata_dir.mkdir(parents=True, exist_ok=True)
    (metadata_dir / f"{recipe_name}.json").write_text(
        json.dumps(
            [
                {
                    "selector": shader["selector"],
                    "stage": shader["stage"],
                    "entry_point": shader["entry_point"],
                    "defines": shader["defines"],
                }
                for shader in sorted(shaders, key=lambda item: item["selector"])
            ],
            indent=2,
            sort_keys=True,
        ) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    results = validate_variants(
        recipe_name, shaders, expanded, blobs, semantic_worker_count(len(shaders)),
    )
    assembly_exact = 0
    for shader, result in zip(shaders, results, strict=True):
        assembly_exact += int(result["semantic_assembly_exact"])
        shader.update({
            "semantic_recipe": recipe_name,
            "semantic_hlsl_path": f"semantic/{recipe_name}.hlsl",
            "semantic_module_kind": "shared",
            **result,
        })
        execution = (executions or {}).get(shader["selector"])
        if execution is None and shader["stage"] == "vertex":
            execution = material_execution(shader, blobs[shader["bundle_index"]])
        elif execution and shader["stage"] == "pixel" and execution["kind"] != "mesh_pixel":
            abi = ShaderReflector().abi(blobs[shader["bundle_index"]])
            execution = {**execution, **pixel_output_layout(abi["outputs"])}
        if execution:
            shader["semantic_execution"] = execution
    return {
        "name": recipe_name,
        "shader_count": len(shaders),
        "assembly_exact_count": assembly_exact,
    }
