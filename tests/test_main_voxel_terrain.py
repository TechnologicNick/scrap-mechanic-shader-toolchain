from shader_toolchain.dataflow import ValueGraph, compare_traces
from shader_toolchain.hlsl import FEATURE_MARKER, render_shared_module, semantic_module_variants
from shader_toolchain.material_fixture import material_execution, material_vertex
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.main_voxel_terrain import TERRAIN
from shader_toolchain.reflect import check_stage_linkage
from shader_toolchain.sbc import D3DCompiler


def terrain_source(flags: list[str], declarations: str) -> str:
    stages = TERRAIN.vertex if "VERTEX_SHADER" in flags else TERRAIN.pixel
    body = "\n".join(asset(name + ".hlsl") for name in (TERRAIN.varyings, *stages))
    module = render_shared_module("main_voxel_terrain", FEATURE_MARKER + "\n" + declarations + body)
    return semantic_module_variants(module, {"terrain": ["SM_VOXEL_TERRAIN", *flags]})["terrain"]


def test_voxel_boundary_uses_level_and_adjacency_in_the_depth_pass() -> None:
    flags = ["VERTEX_SHADER", "VS_TESS", "DEPTH"]
    source = terrain_source(flags, """
cbuffer CB_PROJECTION : register(b5) { float4x4 worldToView, cb_xViewToProjection; }
cbuffer CB_VOXEL_TERRAIN : register(b1) { uint cb_uBlockAdjacencyMask; }
cbuffer CB_CHUNK : register(b2) { float3 cb_vWorldPosition; }
""")
    compiler = D3DCompiler()
    code = compiler.compile(source, "mainVS", "vs_5_0")
    changed = compiler.compile(source.replace("sameLevel && adjacent", "adjacent"), "mainVS", "vs_5_0")
    assert compare_traces(code, changed, compiler).changed == [
        "SV_POSITION0.w", "SV_POSITION0.x", "SV_POSITION0.y", "SV_POSITION0.z",
    ]
    assert "VertexWeights" not in source


def test_voxel_high_quality_selects_four_layers_with_two_height_rays_each() -> None:
    flags = [
        "PIXEL_SHADER", "GBUFFER", "MAX_MATERIAL_COUNT=6", "PARALLAX", "PS_SHADER_QUALITY_HIGH",
    ]
    source = terrain_source(flags, """
cbuffer CB_PROJECTION : register(b5) { float4x4 worldToView, viewToWorld; float cb_fMipBias; }
cbuffer CB_CHUNK : register(b2) { int4 cb_vPaletteToSurface0, cb_vPaletteToSurface1; }
cbuffer CB_VOXEL_MATERIALS : register(b0) {
    struct {
        struct {
            uint uFeatureFlags, uDiffuseIndex, uNormalIndex, uAsgIndex;
            uint uVpIndex, uHeightIndex;
            float fParallaxHeight, fBlendStrength;
            float2 vUvOffset, vUvScale;
            float fBlendOffset;
            float2 vVpMidPoints, vVpInvMidPoints;
            float4 arrVpMaterial[4], arrVpDiffuse[4], arrVpOverlay[4];
        } arrSurfaces[60];
    } cb_materialSet;
}
SamplerState LinearWrapWrap : register(s3);
Texture2DArray<float4> taDiffuseAsg : register(t0);
Texture2DArray<float2> taNormalVp : register(t1);
Texture2DArray<float4> taHeight : register(t2);
""")
    compiler = D3DCompiler()
    code = compiler.compile(source, "mainPS", "ps_5_0")
    check_stage_linkage(material_vertex(compiler, flags, "main_voxel_terrain"), code)
    profile = material_execution({"stage": "pixel", "defines": flags}, code)
    assert profile["output_target_components"] == [4, 2, 4, 1]
    assert {"slot": 2, "profile": "voxel-chunk"} in profile["constant_buffers"]
    assert {"slot": 0, "profile": "voxel-materials"} in profile["constant_buffers"]
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    assert trace.loops == 8
    assert graph.format(trace.outputs["SV_TARGET3.x"], 2).startswith("sqrt(sat(")
    assert "layerLimit = 4" in source and "#if" not in source
