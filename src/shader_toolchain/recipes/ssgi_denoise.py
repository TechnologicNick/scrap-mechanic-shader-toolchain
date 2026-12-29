"""Recognize and emit the depth-aware SSGI denoiser variants."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import asset, emit_validated_module
from .material_bindings import feature_header


def apply_ssgi_denoise_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    shaders = [record for record in records if record["source_name"] == "ssgi_denoise"]
    if not shaders or any(s["entry_point"] != "mainPS" for s in shaders):
        return None
    definitions = {s["selector"]: s["defines"] for s in shaders}
    lines = feature_header(staging, "ssgi_denoise", definitions)
    lines.append(asset("ssgi_denoise.hlsl"))
    executions = {}
    for shader in shaders:
        sss = any(d.startswith("PS_SSS_COUNT=") for d in shader["defines"])
        texture_slots = [0, 1, 3] + ([4] if sss else [])
        executions[shader["selector"]] = {
            "kind": "fullscreen_uv",
            "fixture": "ssgi-denoise",
            "width": 12,
            "height": 8,
            "smooth_texture_slots": texture_slots,
            "vertex_harness": "fullscreen_uv",
            "texture_slots": texture_slots,
            "texture_kinds": ["2d"] * len(texture_slots),
            "samplers": [
                {"slot": 1, "filter": "point"},
                {"slot": 6, "filter": "linear"},
            ],
            "constant_buffers": [
                {"slot": 0, "profile": "ao"},
                {"slot": 5, "profile": "projection"},
            ],
            "output": "color",
            "output_components": 4,
        }
    return emit_validated_module(
        staging,
        shaders,
        blobs,
        compiler,
        recipe_name="ssgi_denoise",
        shared_source="\n".join(lines),
        check_traces=True,
        executions=executions,
    )
