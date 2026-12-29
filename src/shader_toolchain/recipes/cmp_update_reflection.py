"""Recognize and emit GPU reflection-probe bounds updates."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe


def apply_cmp_update_reflection_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_update_reflection",
        kernel="cmp_update_reflection_compute",
        recovered=(("CB_REFLECTION_INFO", "reflection_info_abi"),),
        dispatch=ComputePass(
            constants={0: "reflection"}, inputs={0: (256, "random")}, outputs={0: (128, "zero")},
        ),
    )
