"""Shared emission and validation machinery for semantic shader recipes."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..hlsl import (
    load_semantic_variants,
    render_factored_module,
    render_shared_module,
)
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


def ensure_recovered_cbuffer_include(
    staging: Path,
    source_name: str,
    cbuffer_name: str,
    filename: str,
) -> None:
    """Reuse an exact reflected cbuffer declaration from the mechanical lift."""
    include_dir = staging / "semantic" / "include"
    include_dir.mkdir(parents=True, exist_ok=True)
    path = include_dir / filename
    if path.exists():
        return
    module = (staging / "hlsl" / f"{source_name}.hlsl").read_text(
        encoding="utf-8"
    )
    marker = f"cbuffer {cbuffer_name}"
    start = module.find(marker)
    if start < 0:
        raise RuntimeError(f"{source_name} does not declare {cbuffer_name}")
    opening = module.find("{", start)
    depth = 0
    end = None
    for index in range(opening, len(module)):
        if module[index] == "{":
            depth += 1
        elif module[index] == "}":
            depth -= 1
            if depth == 0:
                end = index + 1
                break
    if end is None:
        raise RuntimeError(f"unterminated {cbuffer_name} declaration")
    path.write_text(
        "// Exact declaration recovered from DXBC reflection.\n"
        + module[start:end]
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


def replace_cbuffer_with_include(
    source: str, cbuffer_name: str, filename: str
) -> str:
    """Replace one balanced cbuffer declaration with its recovered ABI include."""
    marker = f"cbuffer {cbuffer_name}"
    start = source.find(marker)
    if start < 0:
        raise RuntimeError(f"semantic source does not declare {cbuffer_name}")
    opening = source.find("{", start)
    if opening < 0:
        raise RuntimeError(f"{cbuffer_name} declaration has no body")
    depth = 0
    end = None
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                end = index + 1
                break
    if end is None:
        raise RuntimeError(f"unterminated {cbuffer_name} declaration")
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
    bodies: dict[str, str] | None = None,
    executions: dict[str, dict[str, Any]] | None = None,
    shared_source: str | None = None,
) -> dict[str, Any]:
    """Emit, compile, reflect, and fingerprint one complete semantic module."""
    if (shared_source is None) == (bodies is None):
        raise ValueError(f"{recipe_name} requires exactly one shared source or set of bodies")
    semantic_root = staging / "semantic"
    semantic_root.mkdir(parents=True, exist_ok=True)
    module_path = semantic_root / f"{recipe_name}.hlsl"
    if shared_source is not None:
        module = render_shared_module(recipe_name, shared_source)
    else:
        assert bodies is not None
        variants = [
            {**shader, "hlsl": bodies[shader["selector"]]} for shader in shaders
        ]
        module = render_factored_module(recipe_name, variants)
    module_path.write_text(module, encoding="utf-8", newline="\n")
    definitions = {shader["selector"]: shader["defines"] for shader in shaders}
    expanded = load_semantic_variants(module_path, semantic_root, definitions)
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
            "semantic_module_kind": "shared" if shared_source is not None else "factored",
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
