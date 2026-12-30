"""Lift the four cascade passes into one bilateral filter and a packed color codec."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe


CASCADE = FullscreenPass(
    "ssgi-cascade", {0: "index", 5: "projection", 9: "hdr"},
    size=(8, 8), mips={"tHzb": 3},
)


def apply_ssgi_cascade_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="ssgi_cascade",
        draw=CASCADE,
        includes=(
            "material_ground_normal", "ssgi_codec", "ssgi_neighborhood", "ssgi_cascade_primitives",
        ),
    )
