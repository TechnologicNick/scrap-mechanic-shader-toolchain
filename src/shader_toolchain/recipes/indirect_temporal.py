"""Recognize and emit temporal validity and SSGI history shaders."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe


def apply_indirect_temporal_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="indirect_temporal",
        draw=FullscreenPass(
            "indirect-temporal", {5: "projection", 9: "hdr"},
            mips={"tHzb": 3, "tPrevHzb": 3},
        ),
        includes=("view_position", "indirect_common", "ssgi_codec", "indirect_hdr"),
        pixel_asset="indirect_temporal",
    )
