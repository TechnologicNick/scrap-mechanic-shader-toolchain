"""Exercise the feature-specialized particle stages without a game cache."""

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.features import specialize_features
from shader_toolchain.material_fixture import (
    material_execution,
    material_vertex,
)
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.main_particles import PARTICLES
from shader_toolchain.reflect import check_stage_linkage
from shader_toolchain.sbc import D3DCompiler


def compile_stage(declarations: str, *flags: str):
    compiler = D3DCompiler()
    vertex = "VERTEX_SHADER" in flags
    passes = PARTICLES.vertex if vertex else PARTICLES.pixel
    source = declarations + "\n".join(asset(name + ".hlsl") for name in (PARTICLES.varyings, *passes))
    body = specialize_features(source, {"test": ["SM_PARTICLES", *flags]})["test"]
    code = compiler.compile(body, "mainVS" if vertex else "mainPS", "vs_5_0" if vertex else "ps_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    return code, graph, trace.outputs


def test_sprite_rotation_and_pivot_use_independent_instance_inputs() -> None:
    declarations = """
cbuffer CB_TECH_DATA_VS {
    struct {
        uint uData;
        float fDepth;
        uint uTranslucencyFlatness;
        uint uPSTechIndex;
    } arrTechniquesVS[4096];
}
cbuffer CB_PROJECTION : register(b5) {
    float4x4 cb_xViewToProjection, worldToView, viewToWorld;
    float2 cb_vRenderScale;
}
"""
    code, graph, outputs = compile_stage(
        declarations, "VERTEX_SHADER", "CUTOFF", "PREVIEW", "VS_TYPE_SPRITE", "VS_TYPE_AXIAL_SELF",
    )
    assert material_execution({"stage": "vertex"}, code)["kind"] == "mesh_vertex"
    assert graph.format(outputs["TEXCOORD4.x"], 3) == "CUTOFF0.x"
    assert "SV_VERTEXID0.x" in graph.format(outputs["TEXCOORD2.x"], 12)
    assert "VS_TECH_INDEX0.x" in graph.format(outputs["PS_TECH_INDEX0.x"], 3)
    assert any(value.operation == "ORIENTATION0.w" for value in graph.values)
    assert not any(key.startswith("LIGHT") for key in outputs)


def test_soft_particle_discards_and_blends_with_matching_flat_channels() -> None:
    declarations = """
cbuffer CB_TECH_DATA_PS {
    struct {
        uint uData;
        float fSoftParticleBias;
        uint uCutoffLengthFade_NormalRange_GlowStrength;
        uint padding;
    } arrTechniquesPS[4096];
}
cbuffer CB_PROJECTION : register(b5) {
    float4x4 cb_xViewToProjection;
    float2 cb_vInverseCameraRange;
}
Texture2DArray<float4> taDif : register(t0);
Texture2D<float> tDepth : register(t2);
SamplerState PointClampClamp_s : register(s1);
SamplerState LinearClampClamp_s : register(s6);
"""
    flags = [
        "PIXEL_SHADER", "FORWARD", "UNLIT", "CUTOFF", "NORMALS", "PS_BLEND_ADD",
        "PS_ADDITIVE_BLEND", "PS_DEPTH_SOFTING", "PS_GLOW_MASKED",
    ]
    code, graph, outputs = compile_stage(declarations, *flags)
    check_stage_linkage(material_vertex(D3DCompiler(), flags, "main_particles"), code)
    profile = material_execution({"stage": "pixel", "defines": flags}, code)
    assert {"slot": 0, "profile": "particle-techniques"} in profile["constant_buffers"]
    assert profile["output_target_components"] == [4, 4]
    assert profile["texture_kinds"] == ["2darray", "2d"]
    discard = graph.format(outputs["discard0"], 12)
    assert "LINEAR_DEPTH0.x" in discard and "sample:t2" in discard
    assert outputs["SV_TARGET0.w"] == outputs["SV_TARGET1.w"]
