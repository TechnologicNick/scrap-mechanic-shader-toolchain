"""Lift billboard construction, lighting and technique-driven particle blending."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import CLUSTER_HELPERS, MeshPipeline, apply_material_recipe

PARTICLES = MeshPipeline(
    "main_particles_varyings",
    (
        "material_fog", "shadow_filter", "material_shadows", *CLUSTER_HELPERS,
        "main_particles_lights", "main_particles_vertex",
    ),
    ("main_particles_pixel",),
)


def apply_main_particles_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler, source_name="main_particles", pipeline=PARTICLES,
    )
