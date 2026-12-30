"""Lift distant ground-cover strips with the same tint and seed as the near mesh."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import GBUFFER_HELPERS, MeshPipeline, apply_material_recipe

CLUTTER_IMPOSTOR = MeshPipeline(
    "main_clutter_impostor_varyings",
    (
        "material_paint", "material_ground_normal", "material_clutter",
        "material_noise", "main_clutter_impostor_vertex",
    ),
    (*GBUFFER_HELPERS, "main_clutter_impostor_pixel"),
)


def apply_main_clutter_impostor_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_clutter_impostor", pipeline=CLUTTER_IMPOSTOR,
    )
