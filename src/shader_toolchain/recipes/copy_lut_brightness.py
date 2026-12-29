"""Recognize and emit the combinatorial final color-grading pass."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe


def apply_copy_lut_brightness_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="copy_lut_brightness",
        draw=FullscreenPass(
            "color-grade", {5: "projection", 12: "color-grade"}, size=(16, 16), smooth=False,
        ),
        pixel_asset="copy_lut_brightness",
    )
