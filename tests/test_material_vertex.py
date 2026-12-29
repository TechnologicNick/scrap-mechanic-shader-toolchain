from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.features import specialize_features
from shader_toolchain.recipes.common import asset
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


def part_vertex(*flags: str) -> str:
    source = """
cbuffer Camera : register(b5)
{
    float4x4 cb_xViewToProjection;
    float4x4 worldToView;
}
cbuffer Frame : register(b12) { float3 cb_vShake; }
cbuffer Parents : register(b7) { float4x4 transformArray[1024]; }
cbuffer Bones : register(b4) { float4x4 xBones[128]; }
"""
    for name in ("material_varyings", "material_vertex", "main_part_vertex"):
        source += asset(name + ".hlsl") + "\n"
    return specialize_features(source, {"test": ["VERTEX_SHADER", *flags]})["test"]


def test_full_placement_keeps_paint_and_shake_in_distinct_lanes() -> None:
    source = part_vertex("VS_FULL_TRANSFORM", "TRANSFER_COLOR")
    assert "LTWPACKED" not in source and "SkinVertex" not in source
    compiler = D3DCompiler()
    code = compiler.compile(source, "mainVS", "vs_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    paint = graph.format(trace.outputs["VERTEXCOLOR0.x"], 8)
    clip = graph.format(trace.outputs["SV_POSITION0.x"], 12)
    assert "INSTANCE_DATA0.x" in paint and "INSTANCE_DATA0.y" not in paint
    assert "INSTANCE_DATA0.y" in clip and "INSTANCE_DATA0.x" not in clip
    assert "LTW0" in clip and "cb7[" not in clip


def test_skinned_grid_vertex_packs_uv_sets_and_preserves_the_tangent_frame() -> None:
    flags = [
        "VS_INPUT_TANGENTS", "VS_INPUT_UV1", "VS_SKEL_ANIM", "VS_SKIP_OPTIMIZATION",
        "TRANSFER_NORMAL", "TRANSFER_TANGENTS", "TRANSFER_UV0", "TRANSFER_UV1",
    ]
    source = part_vertex(*flags)
    code = D3DCompiler().compile_variant(
        source, {"entry_point": "mainVS", "stage": "vertex", "defines": flags}
    )
    abi = ShaderReflector().abi(code)
    outputs = {(row["semantic"], row["index"]): row["mask"] for row in abi["outputs"]}
    assert (outputs["UV", 0], outputs["UV", 1]) == (3, 12)
    for axis in ("TANGENT", "BITANGENT", "NORMAL"):
        assert outputs[axis, 0] == 7
    assert {row["bind_point"] for row in abi["constant_buffers"]} == {4, 5, 7, 12}
