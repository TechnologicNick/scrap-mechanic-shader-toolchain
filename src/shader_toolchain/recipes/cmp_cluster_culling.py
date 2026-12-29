"""Recognize the clustered-light culling grid permutations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe


def _grid(defines: list[str], group: list[int]) -> ComputePass:
    # Each group covers a complete XY slice with 33 words per voxel.
    slices = 3
    return ComputePass(
        "cluster-ortho" if "ORTHO" in defines else "cluster-culling",
        groups=(slices, 1), constants={0: "cluster", 1: "cluster-culling"},
        outputs={0: (group[0] * group[1] * slices * 33, "zero")},
    )


def apply_cmp_cluster_culling_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_cluster_culling",
        kernel="cmp_cluster_culling_compute", includes=("compute_cluster_abi",), dispatch=_grid,
    )
