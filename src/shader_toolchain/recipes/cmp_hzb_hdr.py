"""Recover the hierarchical depth, AO-depth, and HDR feedback reduction."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..hlsl import FEATURE_MARKER
from .common import asset, emit_validated_module, ensure_asset_include, ensure_projection_include


def apply_cmp_hzb_hdr_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    shaders = [record for record in records if record["source_name"] == "cmp_hzb_hdr"]
    if len(shaders) != 16 or any(shader["stage"] != "compute" for shader in shaders):
        return None
    ensure_projection_include(staging)
    for helper in ("compute_tile", "material_cluster", "view_position", "cmp_hzb_shadow"):
        ensure_asset_include(staging, helper + ".hlsl")
    source = FEATURE_MARKER + "\n" + asset("cmp_hzb_hdr.hlsl")
    executions = {}
    for shader in shaders:
        defines = set(shader["defines"])
        hdr = "HDR" in defines
        shadow = "SHADOW_FEEDBACK" in defines
        depth_export = "DEPTH_EXPORT" in defines
        texture_slots = [0]
        if hdr:
            texture_slots.append(1)
        if depth_export:
            texture_slots.append(2)
        constants = [
            {"slot": 0, "profile": "hzb"},
            {"slot": 5, "profile": "projection"},
        ]
        if shadow:
            constants.extend((
                {"slot": 1, "profile": "cluster"},
                {"slot": 2, "profile": "index"},
            ))
        execution = {
            "kind": "compute_mixed_hzb",
            "fixture": "hzb-ortho" if "ORTHO" in defines else "hzb",
            "width": 64,
            "height": 32,
            "dispatch_width": 32,
            "dispatch_height": 16,
            "texture_slots": texture_slots,
            "texture_kinds": ["2d"] * len(texture_slots),
            "structured_inputs": (
                [{"slot": 3, "elements": 16 * 33, "stride": 4, "profile": "main-light"}]
                if shadow else []
            ),
            "structured_outputs": (
                [{"slot": 7, "elements": 8 + (3 * 255 if shadow else 0), "stride": 4}]
                if hdr or shadow else []
            ),
            "samplers": [],
            "constant_buffers": constants,
            "output": "color",
            "output_components": 1,
            "output_targets": 7,
            "output_target_components": [1] * 7,
            "texture_outputs": True,
            "thread_group": [16, 16, 1],
            "ulp_tolerance": 0,
        }
        executions[shader["selector"]] = execution
    return emit_validated_module(
        staging, shaders, blobs, compiler,
        recipe_name="cmp_hzb_hdr", executions=executions,
        shared_source=source,
    )
