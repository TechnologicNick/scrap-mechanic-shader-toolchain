"""Recognize and emit cooperative octahedral normal mip generation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe


def apply_cmp_normal_mips_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_normal_mips",
        kernel="cmp_normal_mips_compute", includes=("compute_tile",),
        dispatch=ComputePass(size=(64, 64), groups=(1, 1)),
    )
