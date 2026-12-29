"""Recognize and emit the clustered-light volumetric mask compaction pass."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe


def apply_cmp_cluster_to_volumetrics_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_cluster_to_volumetrics",
        kernel="cmp_cluster_to_volumetrics_compute",
        includes=("compute_cluster_abi",),
        dispatch=ComputePass(
            "cluster-merge", constants={0: "cluster"}, inputs={0: (64 * 4 * 33, "random")},
            outputs={0: (64 * 17, "zero")},
        ),
    )
