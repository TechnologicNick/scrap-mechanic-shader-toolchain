"""Transform glyphs and draw font coverage into the G-buffer or overlay."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import GBUFFER_HELPERS, MeshPipeline, apply_material_recipe

TEXT = MeshPipeline(
    "main_text_varyings",
    ("main_text_vertex",),
    (*GBUFFER_HELPERS, "material_overlay", "main_text_pixel"),
    "commonPS",
)


def apply_main_text_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler,
        source_name="main_text", pipeline=TEXT,
    )
