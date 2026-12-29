"""Execution profiles and D3D11 stage linkage for lifted mesh shaders."""

from __future__ import annotations

from typing import Any

from .hlsl import FEATURE_MARKER, render_shared_module, semantic_module_variants
from .reflect import ShaderReflector
from .sbc import D3DCompiler

SURFACE_MODULES = {"main_terrain_surface", "main_editor_terrain_surface"}
OVERLAY_MODULES = {"main_text", "main_billboard", "main_debug_drawer"}


def pixel_output_layout(outputs: list[dict[str, Any]]) -> dict[str, Any]:
    """Translate a reflected pixel signature into D3D11 readback attachments.

    A discard-only program needs a depth attachment to observe coverage. Some
    programs leave whole color slots unused, such as a normal-only decal.
    """
    depth = not outputs or (len(outputs) == 1 and outputs[0]["semantic"] == "SV_DEPTH")
    if depth:
        components = [1]
    else:
        if any(o["semantic"] != "SV_TARGET" or o["index"] >= 8 for o in outputs):
            raise ValueError(f"unsupported pixel output signature: {outputs}")
        components = [0] * (1 + max(o["index"] for o in outputs))
        for row in outputs:
            components[row["index"]] = row["mask"].bit_count()
    return {
        "output": "depth" if depth else "color",
        "output_components": max(components),
        "output_targets": len(components),
        "output_target_components": components,
    }


def material_execution(shader: dict[str, Any], bytecode: bytes) -> dict[str, Any]:
    abi = ShaderReflector().abi(bytecode, include_bindings=True)
    resources = abi["resources"]
    textures = [r for r in resources if r["type"] == 2]
    if shader["stage"] == "vertex":
        return {
            "kind": "mesh_vertex",
            "fixture": "mesh-vertex",
            "texture_slots": [r["bind_point"] for r in textures],
            "constant_buffers": [], "samplers": [],
            "width": 1, "height": 1,
        }

    kinds = {4: "2d", 5: "2darray", 8: "3d"}
    profiles = {
        "CB_PROJECTION": "projection",
        "CB_MATERIAL_INDEX": "index",
        "Cluster": "main-light-cluster",
        "LightProps": "main-light-lights",
        "CB_LASER": "material-laser",
        "CB_COLOR": "material-color",
        "CB_IMPOSTORS_INFO": "material-impostor",
        "CB_TEXTURE_ARRAY_INDICES": "material-layers",
        "CB_TECH_DATA_PS": "particle-techniques",
        "CB_CHUNK": "voxel-chunk",
        "CB_VOXEL_MATERIALS": "voxel-materials",
        "CB_DECALS": "decals",
    }
    buffers = [
        {"slot": r["bind_point"], "profile": profiles.get(r["name"], "material")}
        for r in resources if r["type"] == 0
    ]
    # CB_PASS occupies b13 during character portrait rendering.
    if any(b["slot"] == 3 for b in buffers):
        raise ValueError("material fixture b3 collides with pixel constants")
    buffers.append({"slot": 3, "profile": "material"})

    surface = shader.get("source_name") in SURFACE_MODULES
    return {
        "kind": "mesh_pixel",
        "fixture": "terrain-surface" if surface else "mesh-material",
        "vertex_harness": "mesh_material",
        "width": 8, "height": 8,
        "texture_slots": [r["bind_point"] for r in textures],
        "texture_kinds": [kinds[r["dimension"]] for r in textures],
        **({"texture_slices": [
            9 if r["bind_point"] < 3 else 6 if r["dimension"] == 5 else 1
            for r in textures
        ]} if surface else {}),
        "texture_mips": [
            4 if r["name"] in ("taReflection", "tFrame", "tWaterNormal", "taHeight")
            or (shader.get("source_name") == "main_decals" and r["dimension"] == 5)
            or (surface and r["bind_point"] < 3) else 1
            for r in textures
        ],
        "smooth_texture_slots": [r["bind_point"] for r in textures],
        "structured_inputs": [
            {"slot": r["bind_point"], "elements": 33, "stride": 4, "profile": "main-light"}
            for r in resources if r["type"] == 5
        ],
        "samplers": [
            {
                "slot": r["bind_point"],
                "filter": "point" if r["name"].startswith("Point") else "linear",
                "comparison": r["bind_point"] == 12,
            }
            for r in resources if r["type"] == 3
        ],
        "constant_buffers": buffers,
        **pixel_output_layout(abi["outputs"]),
    }


def material_vertex(
    compiler: D3DCompiler, defines: list[str], source_name: str = "main_part"
) -> bytes:
    from .recipes.common import asset

    layout = source_name if source_name in OVERLAY_MODULES or source_name in (
        "main_particles", "main_voxel_terrain", "main_line", "main_clutter_impostor", "main_impostor",
        "main_decals",
    ) else "material"
    if source_name in SURFACE_MODULES:
        layout = "terrain_surface"
    fixture = "overlay" if source_name in OVERLAY_MODULES else layout
    source = asset(layout + "_varyings.hlsl") + "\n" + asset(fixture + "_fixture.hlsl")
    flags = [name for name in defines if name != "PIXEL_SHADER"]
    if source_name != "main_part":
        flags.append("SM_" + source_name.removeprefix("main_").upper())
    module = render_shared_module("fixture", FEATURE_MARKER + "\n" + source)
    body = semantic_module_variants(module, {"fixture": flags})["fixture"]
    return compiler.compile(body, "harnessVS", "vs_5_0")
