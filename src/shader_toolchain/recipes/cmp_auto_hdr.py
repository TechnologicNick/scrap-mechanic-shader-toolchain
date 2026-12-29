"""Recognize and emit automatic HDR feedback/update variants."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe


def apply_cmp_auto_hdr_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_auto_hdr",
        includes=("compute_feedback_abi",),
        recovered=(("cb_hdr_settings", "auto_hdr_abi"),),
        dispatch=ComputePass(
            "auto-hdr", constants={0: "auto-hdr", 9: "hdr"},
            outputs={0: (8, "hdr-feedback"), 1: (1, "hdr-setting")},
        ),
    )
