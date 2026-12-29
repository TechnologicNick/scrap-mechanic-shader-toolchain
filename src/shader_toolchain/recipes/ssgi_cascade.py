"""Lift the four cascade passes into one bilateral filter and a packed color codec."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..reflect import ShaderReflector
from .common import asset, emit_validated_module, ensure_asset_include
from .material_bindings import feature_header


def _execution(blob: bytes) -> dict[str, Any]:
    abi = ShaderReflector().abi(blob)
    textures = [resource for resource in abi["resources"] if resource["type"] == 2]
    samplers = [resource for resource in abi["resources"] if resource["type"] == 3]
    profiles = {0: "index", 5: "projection", 9: "hdr"}
    return {
        "kind": "fullscreen_ssgi_cascade",
        "fixture": "ssgi-cascade",
        "vertex_harness": "fullscreen_uv",
        # Spatially varying channels exercise Gather lane ordering, cascade
        # offsets, normal rejection, and parent-level blending.
        "width": 8,
        "height": 8,
        "texture_slots": [resource["bind_point"] for resource in textures],
        "texture_kinds": ["2d"] * len(textures),
        "texture_mips": [3 if r["bind_point"] == 2 else 1 for r in textures],
        "smooth_texture_slots": [resource["bind_point"] for resource in textures],
        "samplers": [
            {
                "slot": resource["bind_point"],
                "filter": "point" if resource["bind_point"] == 1 else "linear",
            }
            for resource in samplers
        ],
        "constant_buffers": [
            {"slot": buffer["bind_point"], "profile": profiles[buffer["bind_point"]]}
            for buffer in abi["constant_buffers"]
        ],
        "output": "color",
        "output_components": 2,
    }


def apply_ssgi_cascade_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    shaders = [record for record in records if record["source_name"] == "ssgi_cascade"]
    if not shaders or any(
        s["stage"] != "pixel" or s["entry_point"] != "mainPS"
        or "PIXEL_SHADER" not in s["defines"]
        for s in shaders
    ):
        return None
    definitions = {s["selector"]: s["defines"] for s in shaders}
    if len(definitions) != len(shaders):
        return None
    lines = feature_header(staging, "ssgi_cascade", definitions)
    ensure_asset_include(staging, "ssgi_codec.hlsl")
    ensure_asset_include(staging, "ssgi_cascade_primitives.hlsl")
    lines.extend([
        '#include "include/ssgi_codec.hlsl"',
        '#include "include/ssgi_cascade_primitives.hlsl"', "",
        asset("ssgi_cascade_pixel.hlsl").rstrip(),
    ])
    return emit_validated_module(
        staging, shaders, blobs, compiler,
        recipe_name="ssgi_cascade", shared_source="\n".join(lines),
        executions={s["selector"]: _execution(blobs[s["bundle_index"]]) for s in shaders},
        check_traces=True,
    )
