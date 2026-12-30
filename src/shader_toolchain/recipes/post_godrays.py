"""Recognize and emit the two readable god-ray integration modes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe


def apply_post_godrays_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="post_godrays",
        draw=FullscreenPass(
            "godrays", {5: "projection", 9: "hdr", 12: "godrays"},
            mips={"tWaterNormal": 3},
        ),
        includes=("view_position", "shadow_filter", "water_caustics"),
    )
