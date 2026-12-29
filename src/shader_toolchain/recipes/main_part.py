"""Recognize the complete part material and animation permutation family."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import apply_material_recipe


def apply_main_part_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    """Lift every main_part permutation through the shared material pipeline."""
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_part", vertex_count=891, pixel_count=921,
    )
