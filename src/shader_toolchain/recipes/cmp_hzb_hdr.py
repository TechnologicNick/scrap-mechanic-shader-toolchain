"""Recover the hierarchical depth, AO-depth, and HDR feedback reduction."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe
from .material import CLUSTER_HELPERS


def _tiles(defines: list[str], group: list[int]) -> ComputePass:
    feedback_words = 8 + (3 * 255 if "SHADOW_FEEDBACK" in defines else 0)
    return ComputePass(
        "hzb-ortho" if "ORTHO" in defines else "hzb",
        size=(4 * group[0], 2 * group[1]), groups=(2, 1),
        constants={0: "hzb", 1: "cluster", 2: "index", 5: "projection"},
        inputs={3: (16 * 33, "main-light")}, outputs={7: (feedback_words, "zero")},
    )


def apply_cmp_hzb_hdr_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_hzb_hdr",
        includes=(
            "projection_abi", "compute_tile", "compute_feedback_abi", "cluster_abi",
            *CLUSTER_HELPERS, "view_position", "cmp_hzb_shadow", "ao_depth",
        ),
        dispatch=_tiles,
    )
