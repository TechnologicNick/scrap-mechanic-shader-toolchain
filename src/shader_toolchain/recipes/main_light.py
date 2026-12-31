"""Lift deferred lighting from the shared G-buffer and cluster layouts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..reflect import ShaderReflector
from .abi_names import ReflectedNames
from .common import asset, emit_validated_module, ensure_asset_include
from .material import CLUSTER_HELPERS
from .material_bindings import feature_header

LIGHT_PASSES = (
    "material_tags",
    *CLUSTER_HELPERS,
    "shadow_filter", "material_shadows",
    "main_light_surface",
    "main_light_brdf",
    "directional_light",
    "main_light_global",
    "main_light_clustered_local",
)
QUALITY = {"PS_SHADER_QUALITY_LOW", "PS_SHADER_QUALITY_MEDIUM", "PS_SHADER_QUALITY_HIGH"}


def light_source(
    staging: Path, definitions: dict[str, list[str]], names: ReflectedNames | None = None,
) -> str:
    lines = feature_header(staging, "main_light", definitions, flag="SM_DEFERRED_LIGHT", names=names)
    for name in LIGHT_PASSES:
        ensure_asset_include(staging, name + ".hlsl")
        lines.append(f'#include "include/{name}.hlsl"')
    return "\n".join([*lines, "", asset("main_light_pixel.hlsl").rstrip()])


def _execution(blob: bytes, *, orthographic: bool = False) -> dict[str, Any]:
    abi = ShaderReflector().abi(blob)
    textures = [resource for resource in abi["resources"] if resource["type"] == 2]
    samplers = [resource for resource in abi["resources"] if resource["type"] == 3]
    buffers = [resource for resource in abi["resources"] if resource["type"] == 5]
    profiles = {
        0: "main-light-cluster",
        1: "main-light-lights",
        5: "projection",
        12: "material",
    }
    return {
        "kind": "fullscreen_main_light",
        "fixture": "deferred-light-ortho" if orthographic else "deferred-light",
        "vertex_harness": "fullscreen_unscaled",
        "width": 8,
        "height": 8,
        "texture_slots": [resource["bind_point"] for resource in textures],
        "texture_kinds": [
            "2darray" if resource["dimension"] == 5 else "2d"
            for resource in textures
        ],
        "smooth_texture_slots": [resource["bind_point"] for resource in textures],
        "texture_mips": [4 if r["bind_point"] in (8, 9) else 1 for r in textures],
        "texture_slices": [
            4 if r["bind_point"] == 5 else 15 if r["dimension"] == 5 else 1
            for r in textures
        ],
        "structured_inputs": [
            {
                "slot": resource["bind_point"],
                "elements": 2 * 2 * 4 * 33,
                "stride": 4,
                "profile": "main-light",
            }
            for resource in buffers
        ],
        "samplers": [
            {
                "slot": resource["bind_point"],
                "filter": "linear",
                "comparison": resource["bind_point"] == 12,
            }
            for resource in samplers
        ],
        "constant_buffers": [
            {"slot": buffer["bind_point"], "profile": profiles[buffer["bind_point"]]}
            for buffer in abi["constant_buffers"]
            if buffer["bind_point"] >= 0
        ],
        "output": "color",
        "output_components": 3,
    }


def apply_main_light_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    shaders = [record for record in records if record["source_name"] == "main_light"]
    if not shaders or any(
        shader["stage"] != "pixel" or shader["entry_point"] != "mainPS"
        or "PIXEL_SHADER" not in shader["defines"]
        or len(QUALITY.intersection(shader["defines"])) != 1
        for shader in shaders
    ):
        return None
    definitions = {shader["selector"]: shader["defines"] for shader in shaders}
    if len(definitions) != len(shaders):
        return None
    return emit_validated_module(
        staging, shaders, blobs, compiler,
        recipe_name="main_light",
        shared_source=light_source(staging, definitions, ReflectedNames.read(shaders, blobs, compiler)),
        executions={
            shader["selector"]: _execution(
                blobs[shader["bundle_index"]], orthographic="ORTHO" in shader["defines"]
            )
            for shader in shaders
        },
    )
