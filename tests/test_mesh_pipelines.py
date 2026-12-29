from shader_toolchain.dataflow import compare_traces
from shader_toolchain.hlsl import FEATURE_MARKER, render_shared_module, semantic_module_variants
from shader_toolchain.material_fixture import material_vertex
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.main_clutter_impostor import CLUTTER_IMPOSTOR
from shader_toolchain.recipes.main_line import LINE
from shader_toolchain.recipes.material import MeshPipeline
from shader_toolchain.reflect import ShaderReflector, check_stage_linkage
from shader_toolchain.sbc import D3DCompiler


def stage_source(pipeline: MeshPipeline, flags: list[str], declarations: str) -> str:
    stages = pipeline.vertex if "VERTEX_SHADER" in flags else pipeline.pixel
    body = "\n".join(asset(name + ".hlsl") for name in (pipeline.varyings, *stages))
    module = render_shared_module("test", FEATURE_MARKER + "\n" + declarations + body)
    return semantic_module_variants(module, {"shader": flags})["shader"]


def test_line_fades_along_the_segment_and_packs_color_beside_length() -> None:
    declarations = """
cbuffer CB_PROJECTION : register(b5) {
    float4x4 worldToView, cb_xViewToProjection;
    float2 cb_vRenderScale;
}
cbuffer CB_LINE : register(b0) { float fLineWidth, fTextureAspect, fScroll; }
Texture2D<float4> tDif : register(t0);
SamplerState LinearWrapWrap_s : register(s3);
Texture2D<float> tDepth : register(t7);
SamplerState PointClampClamp_s : register(s1);
"""
    flags = [
        "PIXEL_SHADER", "TRANSFER_SCREEN_UV", "PS_PERM_VISUALIZATION", "PS_END_FADE",
        "PS_FADE_BEHIND",
    ]
    compiler = D3DCompiler()
    src = stage_source(LINE, ["VERTEX_SHADER", "TRANSFER_SCREEN_UV"], declarations)
    vertex = compiler.compile(src, "mainVS", "vs_5_0")
    pixel = compiler.compile(stage_source(LINE, flags, declarations), "commonPS", "ps_5_0")
    check_stage_linkage(vertex, pixel)
    check_stage_linkage(material_vertex(compiler, flags, "main_line"), pixel)
    outputs = {
        (s["semantic"], s["index"]): (s["register"], s["mask"])
        for s in ShaderReflector().abi(vertex, include_bindings=True)["outputs"]
    }
    assert outputs["TEXCOORD", 1] == (1, 0b0100)
    assert outputs["TEXCOORD", 2] == (2, 0b0001)
    assert outputs["COLOR", 0] == (2, 0b1110)
    across = src.replace("output.along = -corner.y;", "output.along = corner.z;")
    wrong = compiler.compile(across, "mainVS", "vs_5_0")
    assert "TEXCOORD1.x" in compare_traces(vertex, wrong, compiler).changed


def test_clutter_billboard_packs_array_layer_in_the_last_tint_channel() -> None:
    declarations = """
cbuffer CB_PROJECTION : register(b5) { float4x4 viewToWorld, worldToView, worldToViewProjection; }
cbuffer CB_CLUTTER_IMPOSTOR : register(b6) {
    struct { float fScaleVariance; float2 vSize; float padding; } vecClutterSlots[256];
}
Texture2DArray<float4> taDiffuse : register(t0);
SamplerState LinearClampClamp_s : register(s6);
"""
    compiler = D3DCompiler()
    vs = stage_source(CLUTTER_IMPOSTOR, ["VERTEX_SHADER", "GBUFFER"], declarations)
    flags = ["PIXEL_SHADER", "GBUFFER"]
    ps = stage_source(CLUTTER_IMPOSTOR, flags, declarations)
    vertex = compiler.compile(vs, "mainVS", "vs_5_0")
    pixel = compiler.compile(ps, "mainPS", "ps_5_0")
    check_stage_linkage(vertex, pixel)
    check_stage_linkage(material_vertex(compiler, flags, "main_clutter_impostor"), pixel)
    outputs = ShaderReflector().abi(vertex, include_bindings=True)["outputs"]
    assert {(s["index"], s["mask"]) for s in outputs if s["register"] == 3} == {(3, 7), (4, 8)}
