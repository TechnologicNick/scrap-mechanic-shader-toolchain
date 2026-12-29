"""Recognize the complete block mesh and paint permutation family."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import apply_material_recipe


def apply_main_block_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    """Lift every main_block permutation through the shared material pipeline."""
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_block", vertex_count=11, pixel_count=28,
    )
