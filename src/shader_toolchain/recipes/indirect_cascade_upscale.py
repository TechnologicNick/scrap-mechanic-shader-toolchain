"""Recover the joint depth filter, sun shadows and temporal upscaling passes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe

UPSCALE_PASSES = (
    "indirect_upscale_features",
    "view_position",
    "material_ground_normal",
    "shadow_filter",
    "material_shadows",
    "indirect_upscale_spatial",
    "indirect_upscale_temporal",
    "indirect_upscale_lighting",
)


def apply_indirect_cascade_upscale_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="indirect_cascade_upscale",
        draw=FullscreenPass(
            "indirect-upscale", {0: "material", 5: "projection", 12: "material"},
            size=(16, 12),
        ),
        includes=UPSCALE_PASSES,
        independent_entries=True,
    )
