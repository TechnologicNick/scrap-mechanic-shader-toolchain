"""Lift camera-facing line ribbons and their depth, overlay and forward passes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .material import MeshPipeline, apply_material_recipe

LINE = MeshPipeline(
    "main_line_varyings", ("main_line_vertex",), ("main_line_pixel",), "commonPS"
)


def apply_main_line_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_material_recipe(
        staging, records, blobs, compiler, source_name="main_line", pipeline=LINE,
    )
