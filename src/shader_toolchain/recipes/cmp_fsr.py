"""Emit FidelityFX Super Resolution 1 EASU and RCAS compute passes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .compute import ComputePass, apply_compute_recipe


def _ensure_fsr_includes(staging: Path) -> None:
    repository = Path(__file__).parents[3]
    source = repository / "third_party" / "FidelityFX-FSR" / "ffx-fsr"
    include = staging / "semantic" / "include"
    include.mkdir(parents=True, exist_ok=True)
    for filename in ("ffx_a.h", "ffx_fsr1.h"):
        (include / filename).write_text(
            (source / filename).read_text(encoding="utf-8"),
            encoding="utf-8",
            newline="\n",
        )


def _fsr(defines: list[str], _group: list[int]) -> ComputePass:
    # Each 64-lane group visits four 8x8 quadrants.
    return ComputePass(
        size=(64, 64), groups=(4, 4),
        constants={0: "fsr-easu" if "EASU" in defines else "fsr-rcas", 5: "projection"},
    )


def apply_cmp_fsr_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    if not any(record["source_name"] == "cmp_fsr" for record in records):
        return None
    _ensure_fsr_includes(staging)
    return apply_compute_recipe(
        staging, records, blobs, compiler, name="cmp_fsr",
        includes=("projection_abi",), dispatch=_fsr,
    )
