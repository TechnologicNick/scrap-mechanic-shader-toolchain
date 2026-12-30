"""Recognize and emit the compute ocean-spectrum initialization pass."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe


def apply_cmp_water_init_spectrum_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_water_init_spectrum",
        kernel="cmp_water_init_spectrum_compute",
        recovered=(("CB_WATER_PARAMS", "water_params"),),
        dispatch=ComputePass("ocean", size=(256, 256), constants={1: "random"}),
    )
