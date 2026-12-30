"""Lift spherical impostors, their baked view frames and the dithered G-buffer pass."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import GBUFFER_HELPERS, MeshPipeline, apply_material_recipe

IMPOSTOR = MeshPipeline(
    "main_impostor_varyings",
    ("main_impostor_frames", "main_impostor_vertex"),
    ("material_paint", "material_ground_normal", *GBUFFER_HELPERS, "main_impostor_pixel"),
)


def apply_main_impostor_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_impostor", pipeline=IMPOSTOR,
    )
