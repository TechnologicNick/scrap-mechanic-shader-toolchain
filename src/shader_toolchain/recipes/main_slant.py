"""Recognize the complete slant geometry and paint permutation family."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import apply_material_recipe


def apply_main_slant_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    """Lift every main_slant permutation through the shared material pipeline."""
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_slant", vertex_count=40, pixel_count=8,
    )
