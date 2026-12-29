"""Recognize and validate the cloud ray-march and temporal resolve passes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe


def apply_post_clouds_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="post_clouds",
        draw=FullscreenPass("clouds", {5: "projection", 12: "cloud"}),
        includes=("sky_atmosphere",), triangle=True,
    )
