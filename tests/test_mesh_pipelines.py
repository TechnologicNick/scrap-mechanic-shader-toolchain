from shader_toolchain.dataflow import compare_traces
from shader_toolchain.hlsl import FEATURE_MARKER, render_shared_module, semantic_module_variants
from shader_toolchain.material_fixture import material_execution, material_vertex
from shader_toolchain.proof.solver import verify_bytecodes
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.main_clutter_impostor import CLUTTER_IMPOSTOR
from shader_toolchain.recipes.main_impostor import IMPOSTOR
from shader_toolchain.recipes.main_line import LINE
from shader_toolchain.recipes.main_terrain_surface import SURFACE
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
SamplerState LinearWrapWrap : register(s3);
Texture2D<float> tDepth : register(t7);
SamplerState PointClampClamp : register(s1);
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
SamplerState LinearClampClamp : register(s6);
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


def test_spherical_impostor_retains_both_view_axes_and_the_depth_only_push() -> None:
    declarations = """
// SM_ENTRY_POINTS mainVS mainPS
// SM_BINDINGS_BEGIN
#if VERTEX_SHADER
cbuffer CB_PROJECTION : register(b5) {
    float4x4 viewToWorld, worldToView, worldToViewProjection;
    uint2 cb_vuViewportSize;
}
cbuffer CB_IMPOSTORS : register(b6) {
    struct { float3 vCenter; float fRadius; float fPush; float3 pad; } vecImpostorSlots[256];
}
#else
Texture2DArray<float4> taDif : register(t0);
Texture2DArray<float4> taNormalMaterial : register(t1);
Texture2D<float4> tDitherNoise : register(t14);
SamplerState PointWrapWrap : register(s0);
SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
#endif
// SM_BINDINGS_END
"""
    compiler = D3DCompiler()
    for mode in ("DEPTH", "GBUFFER"):
        vs = stage_source(IMPOSTOR, ["VERTEX_SHADER", mode], declarations)
        flags = ["PIXEL_SHADER", mode]
        ps = stage_source(IMPOSTOR, flags, declarations)
        vertex = compiler.compile(vs, "mainVS", "vs_5_0")
        pixel = compiler.compile(ps, "mainPS", "ps_5_0")
        # Removing unused material tags once changed which atlas coordinate
        # FXC fused into a multiply-add. Check both forms of the entry point.
        shared = "".join(f"#define {flag} 1\n" for flag in flags) + declarations
        shared += "\n".join(asset(name + ".hlsl") for name in (IMPOSTOR.varyings, *IMPOSTOR.pixel))
        assert "MODEL_HAIR" in shared and "MODEL_HAIR" not in ps
        assert compiler.compile(shared, "mainPS", "ps_5_0") == pixel
        check_stage_linkage(vertex, pixel)
        check_stage_linkage(material_vertex(compiler, flags, "main_impostor"), pixel)
        execution = material_execution({"stage": "pixel", "defines": flags}, pixel)
        assert execution["output"] == ("depth" if mode == "DEPTH" else "color")
        if mode == "GBUFFER":
            slots = ShaderReflector().abi(vertex, include_bindings=True)["outputs"]
            assert {s["index"]: s["mask"] for s in slots if s["register"] == 2} == {
                1: 1, 3: 2, 6: 4,
            }
            edited = vs.replace("vecImpostorSlots[slot].fPush", "0.0")
            changed = compiler.compile(edited, "mainVS", "vs_5_0")
            assert compare_traces(vertex, changed, compiler).changed == ["SV_POSITION0.z"]
        else:
            assert "tDitherNoise.Sample" not in ps
        assert vs.count("float2x3(") == 36


def test_paint_comparator_moves_the_weight_with_its_index() -> None:
    source = asset("terrain_surface_common.hlsl").split("void SelectPaintedLayers(")[0]
    source += """
cbuffer Paint {
    float2 weights;
    uint2 indices;
};
struct Pair {
    float2 weight : SV_Target0;
    uint2 index : SV_Target1;
};

Pair Actual() {
    Pair result = {weights, indices};
    OrderByLayer(result.weight, result.index);
    return result;
}

Pair Reference() {
    Pair result;
    result.index = uint2(min(indices.x, indices.y), max(indices.x, indices.y));
    result.weight = indices.x <= indices.y ? weights : weights.yx;
    return result;
}
"""
    compiler = D3DCompiler()
    expected = compiler.compile(source, "Reference", "ps_5_0")
    actual = compiler.compile(source, "Actual", "ps_5_0")
    swapped_ties = compiler.compile(source.replace(" <= ", " < "), "Reference", "ps_5_0")
    record = verify_bytecodes(expected, actual, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}
    assert verify_bytecodes(swapped_ties, actual, ordered_only=True).record["status"] == "inconclusive"


def test_terrain_surfaces_share_the_brush_stack_but_have_distinct_weight_maps() -> None:
    declarations = """
cbuffer CB_PROJECTION : register(b5) {
    float4x4 worldToView, worldToViewProjection;
    float cb_fMipBias;
}
#if SM_EDITOR_TERRAIN_SURFACE
cbuffer CB_SURFACE_INFO : register(b0) { struct { uint uWidth; float fUvScale; } cb_info; }
Texture2D<float4> tMatA : register(t3), tMatB : register(t4);
#else
cbuffer CB_TILE_INFO : register(b0) {
    struct { float2 vWorldPos; float fScale; uint uEdgeFlags; } arrTileInfo[512];
}
Texture2DArray<float4> taMatA : register(t3), taMatB : register(t4);
#endif
Texture2DArray<float4> taDif : register(t0), taAsg : register(t1), taNor : register(t2);
SamplerState LinearWrapWrap : register(s3);
SamplerState LinearClampClamp : register(s6);
"""
    compiler = D3DCompiler()
    for module, maps in [("main_editor_terrain_surface", 1), ("main_terrain_surface", 6)]:
        flags = ["GBUFFER", "SM_" + module.removeprefix("main_").upper()]
        vs = stage_source(SURFACE, ["VERTEX_SHADER", *flags], declarations)
        ps = stage_source(SURFACE, ["PIXEL_SHADER", *flags], declarations)
        vertex = compiler.compile(vs, "mainVS", "vs_5_0")
        pixel = compiler.compile(ps, "mainPS", "ps_5_0")
        check_stage_linkage(vertex, pixel)
        check_stage_linkage(material_vertex(compiler, ["PIXEL_SHADER", "GBUFFER"], module), pixel)
        execution = material_execution(
            {"source_name": module, "stage": "pixel", "defines": flags}, pixel
        )
        assert execution["texture_slices"] == [9, 9, 9, maps, maps]
        assert execution["texture_mips"] == [4, 4, 4, 1, 1]
        edited = ps.replace("OrderByLayer(layers.weight.yz, layers.index.yz);", "")
        changed = compiler.compile(edited, "mainPS", "ps_5_0")
        assert "SV_TARGET0.x" in compare_traces(pixel, changed, compiler).changed
