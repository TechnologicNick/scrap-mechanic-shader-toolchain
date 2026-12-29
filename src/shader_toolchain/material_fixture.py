"""Execution profiles and D3D11 stage linkage for lifted mesh shaders."""

from __future__ import annotations

from typing import Any

from .hlsl import FEATURE_MARKER, render_shared_module, semantic_module_variants
from .reflect import ShaderReflector
from .sbc import D3DCompiler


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
    }
    buffers = [
        {"slot": r["bind_point"], "profile": profiles.get(r["name"], "material")}
        for r in resources if r["type"] == 0
    ]
    # CB_PASS occupies b13 during character portrait rendering.
    if any(b["slot"] == 3 for b in buffers):
        raise ValueError("material fixture b3 collides with pixel constants")
    buffers.append({"slot": 3, "profile": "material"})

    outputs = sorted(abi["outputs"], key=lambda row: row["index"])
    depth = "PS_PERM_DEPTH" in shader["defines"]
    components = [1] if depth else [row["mask"].bit_count() for row in outputs]
    return {
        "kind": "mesh_pixel",
        "fixture": "mesh-material",
        "vertex_harness": "mesh_material",
        "width": 8, "height": 8,
        "texture_slots": [r["bind_point"] for r in textures],
        "texture_kinds": [kinds[r["dimension"]] for r in textures],
        "texture_mips": [
            4 if r["name"] in ("taReflection", "tFrame", "tWaterNormal", "taHeight") else 1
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
        "output": "depth" if depth else "color",
        "output_components": max(components),
        "output_targets": len(components),
        "output_target_components": components,
    }


def material_vertex(
    compiler: D3DCompiler, defines: list[str], source_name: str = "main_part"
) -> bytes:
    from .recipes.common import asset

    layout = source_name if source_name in ("main_particles", "main_voxel_terrain") else "material"
    source = asset(layout + "_varyings.hlsl") + "\n" + asset(layout + "_fixture.hlsl")
    flags = [name for name in defines if name != "PIXEL_SHADER"]
    if source_name != "main_part":
        flags.append("SM_" + source_name.removeprefix("main_").upper())
    module = render_shared_module("fixture", FEATURE_MARKER + "\n" + source)
    body = semantic_module_variants(module, {"fixture": flags})["fixture"]
    return compiler.compile(body, "harnessVS", "vs_5_0")


def check_material_linkage(vertex: bytes, pixel: bytes) -> None:
    """Reject silent reads from an uninitialized interpolator in either draw."""
    reflector = ShaderReflector()
    outputs = reflector.abi(vertex, include_bindings=True)["outputs"]
    inputs = reflector.abi(pixel, include_bindings=True)["inputs"]
    by_name = {(row["semantic"], row["index"]): row for row in outputs}
    for row in inputs:
        if row["semantic"] == "SV_ISFRONTFACE" or not row["read_write_mask"]:
            continue
        key = row["semantic"], row["index"]
        output = by_name.get(key)
        if not output or any(
            row[field] != output[field] for field in ("component_type", "register", "mask")
        ):
            raise ValueError(
                f"material fixture does not supply {key[0]}{key[1]} at "
                f"v{row['register']} mask {row['mask']:#x}"
            )
