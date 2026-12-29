"""Recognize and emit temporal validity and SSGI history shaders."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import asset, emit_validated_module, ensure_asset_include
from .material_bindings import feature_header


def apply_indirect_temporal_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    shaders = [
        record for record in records
        if record["source_name"] == "indirect_temporal"
    ]
    if not shaders or any(s["entry_point"] != "mainPS" for s in shaders):
        return None
    definitions = {s["selector"]: s["defines"] for s in shaders}
    lines = feature_header(staging, "indirect_temporal", definitions)
    ensure_asset_include(staging, "ssgi_codec.hlsl")
    lines.extend(['#include "include/ssgi_codec.hlsl"', "", asset("indirect_temporal.hlsl")])
    executions = {}
    for shader in shaders:
        ssgi = "PS_SSGI" in shader["defines"]
        texture_slots = [0, 1, 3, 4, 5] if ssgi else [1, 3, 4]
        executions[shader["selector"]] = {
            "kind": "fullscreen_uv",
            "fixture": "indirect-temporal",
            "width": 16,
            "height": 12,
            "smooth_texture_slots": texture_slots,
            "vertex_harness": "fullscreen_uv",
            "texture_slots": texture_slots,
            "texture_kinds": ["2d"] * len(texture_slots),
            "texture_mips": [1, 3, 1, 3, 1] if ssgi else [3, 1, 3],
            "samplers": [
                {"slot": 1, "filter": "point"},
                {"slot": 6, "filter": "linear"},
            ],
            "constant_buffers": [
                {"slot": 5, "profile": "projection"},
            ] + ([{"slot": 9, "profile": "hdr"}] if ssgi else []),
            "output": "color",
            "output_components": 4,
        }
    return emit_validated_module(
        staging,
        shaders,
        blobs,
        compiler,
        recipe_name="indirect_temporal",
        shared_source="\n".join(lines),
        check_traces=True,
        executions=executions,
    )
