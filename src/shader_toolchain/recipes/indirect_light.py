"""Lift half-resolution horizon AO, contact shadows, probe GI and screen-space rays."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .fullscreen import FullscreenPass, apply_fullscreen_recipe
from .material import CLUSTER_HELPERS

INDIRECT_PASSES = (
    "material_ground_normal",
    "view_position",
    "ao_depth",
    "indirect_common",
    "indirect_features",
    "material_tags",
    *CLUSTER_HELPERS,
    "indirect_surface",
    "indirect_screen_shadows",
    "probe_uv",
    "material_probes",
    "indirect_hdr",
    "ssgi_codec",
    "indirect_gi_history",
    "indirect_gi_trace",
    "indirect_gi_resolve",
    "indirect_environment",
    "indirect_horizon",
)


def indirect_draw(defines: list[str]) -> FullscreenPass:
    # Shading runs at half resolution. The depth hierarchy uses full-size mip 0.
    # Ultra traces every half-resolution pixel, regular SSGI every other one.
    full, half = (64, 64), (32, 32)
    history = half if "PS_ULTRA" in defines else (16, 16)
    return FullscreenPass(
        "indirect-light-ortho" if "ORTHO" in defines else "indirect-light",
        {
            0: "ao", 5: "projection", 6: "main-light-cluster", 9: "hdr",
            11: "material", 12: "material",
        },
        size=half, smooth=False,
        mips={"tHzb": 2, "tAoDepth": 3, "taReflection": 6, "tSSGITemporal": 5, "tSSR": 5},
        structured={21: (33 * 16, "main-light")},
        texture_sizes={
            "tNormal": full, "tHzb": full, "tMaterial": full, "tScreenNoise": full,
            "tDiffuse": full, "tSSGITemporal": history, "tSSR": history,
        },
    )


def apply_indirect_light_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    return apply_fullscreen_recipe(
        staging, records, blobs, compiler, name="indirect_light",
        draw=indirect_draw, includes=INDIRECT_PASSES,
    )
