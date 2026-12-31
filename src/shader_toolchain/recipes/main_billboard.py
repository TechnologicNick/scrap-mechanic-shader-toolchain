"""Project camera-facing and screen-aligned quads with depth-tested overlays."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import MeshPipeline, apply_material_recipe

BILLBOARD = MeshPipeline(
    "main_billboard_varyings",
    ("main_billboard_vertex",),
    ("material_overlay", "material_tint", "main_billboard_pixel"),
    "commonPS",
)


def apply_main_billboard_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_billboard", pipeline=BILLBOARD,
    )
