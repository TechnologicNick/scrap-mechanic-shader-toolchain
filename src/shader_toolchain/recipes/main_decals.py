"""Project decal volumes into selected diffuse, normal and material targets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import MeshPipeline, apply_material_recipe

DECALS = MeshPipeline(
    "main_decals_varyings",
    ("main_decals_vertex",),
    ("material_targets", "material_ground_normal", "material_paint", "main_decals_pixel"),
)


def apply_main_decals_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_decals", pipeline=DECALS,
    )
