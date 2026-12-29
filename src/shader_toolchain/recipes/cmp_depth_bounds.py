"""Recognize and emit the six depth-to-world-bounds reduction passes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe


def apply_cmp_depth_bounds_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_depth_bounds",
        includes=("compute_tile", "projection_abi"),
        dispatch=ComputePass(
            "depth-bounds", size=(128, 128), groups=(1, 1),
            constants={0: "index", 5: "projection"},
            outputs={0: (8, "zero"), 1: (8, "zero")},
        ),
    )
