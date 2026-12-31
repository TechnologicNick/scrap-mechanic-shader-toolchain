"""Recognize and validate the shared structural volumetric-light shader."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe


VOLUMETRIC = FullscreenPass(
    "volumetric",
    {0: "volumetric-cluster", 1: "volumetric-lights", 5: "projection",
     9: "hdr", 12: "volumetric-frame"},
    size=(32, 32),
    mips={"tHzb": 3, "taCookies": 6, "tTemporalHzb": 3},
    structured={1: (4 * 17, "volumetric")},
)


def apply_post_volumetric_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="post_volumetric",
        includes=("cluster_bits", "hdr_decode"),
        draw=VOLUMETRIC,
    )
