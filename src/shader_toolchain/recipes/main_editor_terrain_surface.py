"""Use the editor's grid and 2D paint maps with the common surface shader."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .main_terrain_surface import SURFACE
from .material import apply_material_recipe


def apply_main_editor_terrain_surface_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_editor_terrain_surface", pipeline=SURFACE,
    )
