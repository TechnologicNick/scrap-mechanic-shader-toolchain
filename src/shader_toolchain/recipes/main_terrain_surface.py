"""Lift tiled ground geometry and the paint stack shared with the editor."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import GBUFFER_HELPERS, MeshPipeline, apply_material_recipe

SURFACE = MeshPipeline(
    "terrain_surface_varyings",
    ("main_terrain_surface_vertex",),
    (*GBUFFER_HELPERS, "terrain_surface_common", "main_terrain_surface_pixel"),
)


def apply_main_terrain_surface_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_terrain_surface", pipeline=SURFACE,
    )
