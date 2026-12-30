"""Recognize and emit the depth-aware SSGI denoiser variants."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe


def apply_ssgi_denoise_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="ssgi_denoise",
        draw=FullscreenPass("ssgi-denoise", {0: "ao", 5: "projection"}, size=(12, 8)),
        includes=("ao_depth", "indirect_common", "ssgi_neighborhood"),
        pixel_asset="ssgi_denoise",
    )
