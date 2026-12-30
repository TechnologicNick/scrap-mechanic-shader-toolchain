"""Recover palette-based voxel chunk rendering, including parallax depth."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import GBUFFER_HELPERS, MeshPipeline, apply_material_recipe

TERRAIN = MeshPipeline(
    "main_voxel_terrain_varyings",
    ("material_ground_normal", "main_voxel_terrain_vertex"),
    (
        *GBUFFER_HELPERS, "main_voxel_terrain_projection", "main_voxel_terrain_parallax",
        "main_voxel_terrain_sampling", "main_voxel_terrain_palette", "main_voxel_terrain_pixel",
    ),
)


def apply_main_voxel_terrain_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler, source_name="main_voxel_terrain", pipeline=TERRAIN,
    )
