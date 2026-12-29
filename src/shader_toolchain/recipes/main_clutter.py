"""Recognize the complete ground clutter and foliage permutation family."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import apply_material_recipe


def apply_main_clutter_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    """Lift every main_clutter permutation through the shared material pipeline."""
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_clutter", vertex_count=28, pixel_count=13,
    )
