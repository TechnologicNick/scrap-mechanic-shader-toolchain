"""Draw debug meshes and lines with depth fades or striped visualization."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import MeshPipeline, apply_material_recipe

DEBUG_DRAWER = MeshPipeline(
    "main_debug_drawer_varyings",
    ("main_debug_drawer_vertex",),
    ("main_debug_drawer_pixel",),
)


def apply_main_debug_drawer_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_debug_drawer", pipeline=DEBUG_DRAWER,
    )
