"""Recognize the final deferred-lighting composition permutations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe


def apply_post_composition_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="post_composition",
        draw=FullscreenPass(
            "composition", {5: "projection", 12: "composition-fog"}, size=(32, 24),
            mips={"tWaterNormal": 3, "taReflection": 6},
        ),
        includes=("view_position", "material_tags", "material_ground_normal", "probe_uv",
                  "material_fog", "water_caustics"),
        flag="SM_COMPOSITION",
    )
