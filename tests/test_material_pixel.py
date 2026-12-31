import pytest

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.dxbc import parse
from shader_toolchain.features import specialize_features
from shader_toolchain.material_fixture import (
    material_execution,
    material_vertex,
)
from shader_toolchain.proof.control import execute
from shader_toolchain.proof.solver import verify_bytecodes
from shader_toolchain.proof.terms import Terms
from shader_toolchain.proof.tokens import decode
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.material import CLUTTER_PASSES, PIXEL_PASSES
from shader_toolchain.reflect import ShaderReflector, check_stage_linkage
from shader_toolchain.sbc import D3DCompiler


def material_pixel(*flags: str) -> bytes:
    source = """
cbuffer Frame : register(b12) { float cb_fMipBias; }
Texture2D<float4> tDif : register(t0);
Texture2D<float4> tAsg : register(t1);
Texture2D<float4> tAgs : register(t2);
Texture2D<float4> tNor : register(t3);
Texture2D<float4> tGbufferNormal : register(t4);
SamplerState PointClampClamp : register(s0);
SamplerState PointWrapWrap : register(s1);
SamplerState LinearWrapWrap : register(s2);
"""
    for name in ("material_varyings", *PIXEL_PASSES):
        source += asset(name + ".hlsl") + "\n"
    body = specialize_features(source, {"test": ["PIXEL_SHADER", *flags]})["test"]
    return D3DCompiler().compile(body, "commonPS", "ps_5_0")


def test_billboard_and_decal_tint_reverse_the_byte_order_of_material_paint() -> None:
    tint = asset("material_tint.hlsl")
    paint = asset("material_paint.hlsl")
    entry = """
float4 main(nointerpolation uint color : COLOR0) : SV_Target {
    return DecodeTint(color);
}
"""
    compiler = D3DCompiler()
    decal = compiler.compile(tint + entry, "main", "ps_5_0")
    reversed_paint = entry.replace("DecodeTint(color)", "UnpackPaint(color).wzyx")
    correct = compiler.compile(paint + reversed_paint, "main", "ps_5_0")
    wrong = compiler.compile(paint + reversed_paint.replace(".wzyx", ""), "main", "ps_5_0")
    record = verify_bytecodes(correct, decal, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}
    assert verify_bytecodes(wrong, decal, ordered_only=True).record["status"] == "inconclusive"


def test_depth_coverage_uses_only_asg_on_second_uv_set() -> None:
    code = material_pixel(
        "PS_PERM_DEPTH", "PS_ALPHA_CUTOFF", "PS_ASG_TEX", "PS_ASG_UV1",
        "TRANSFER_UV0", "TRANSFER_UV1",
    )
    abi = ShaderReflector().abi(code)
    assert not abi["outputs"]
    assert {r["bind_point"] for r in abi["resources"] if r["type"] == 2} == {1}
    graph = ValueGraph()
    trace = graph.trace(D3DCompiler().to_assembly(code, hex_literals=True).decode())
    discard = graph.format(trace.outputs["discard0"], 12)
    assert "UV1.x" in discard and "UV0" not in discard


def test_flow_advects_both_samples_and_blends_with_the_second_phase() -> None:
    declarations = """
struct FlowMap { float fFlowSpeed; };
cbuffer Frame : register(b1) { float cb_fTime; FlowMap cb_flow_map; }
Texture2D<float2> tFlowMap : register(t0);
SamplerState LinearWrapWrap : register(s2);
"""
    source = declarations + asset("material_coverage.hlsl") + """
void main(float2 uv : UV0, out float4 coords : SV_Target0, out float blend : SV_Target1)
{
    FlowCoordinates flow = FlowUv(uv);
    coords = float4(flow.first, flow.second);
    blend = flow.blend;
}
"""
    body = specialize_features(source, {"test": ["PIXEL_SHADER", "SM_FLOW"]})["test"]
    code = D3DCompiler().compile(body, "main", "ps_5_0", release=True)
    terms = Terms()
    outputs = {key: key for key in ("o0.x", "o0.y", "o0.z", "o0.w", "o1.x")}
    result = execute(terms, decode(parse(code)), "fxc", outputs)
    app, word = terms.app, terms.word
    time, speed = app("cb1.x", word(0)), app("cb1.x", word(1))
    first = app("frc", app("mul", time, speed))
    second = app("frc", app("mad", speed, time, word(0x3F000000)))
    for a, b in ("xz", "yw"):
        op, (velocity, phase, uv) = terms.nodes[result.outputs["o0." + a]]
        assert op == "mad" and phase == first and terms.nodes[velocity][0] == "fneg"
        assert result.outputs["o0." + b] == app("mad", velocity, second, uv)
    # Each phase resets while the other sample has full weight.
    one = word(0x3F800000)
    centered = app("mad", app("fneg", second), word(0x40000000), one)
    assert result.outputs["o1.x"] == app("add", app("fneg", app("fabs", centered)), one)


def test_translucency_converts_projected_depth_and_preserves_orthographic_separation() -> None:
    declarations = """
struct MaterialVaryings { float3 screen : TEXCOORD0; };
struct Translucent { float fRefraction, fPush, fThicknessFactor; };
cbuffer Projection {
    float4x4 cb_xViewToProjection;
    float2 cb_vInverseCameraRange;
    Translucent translucent;
}
Texture2D<float> tDepth : register(t7);
SamplerState LinearClampClamp : register(s6);
"""
    header = """
float2 main(MaterialVaryings input, float3 normal : NORMAL, float3 view : TEXCOORD1) : SV_Target
{
"""
    reference = """
    float3 screen = input.screen;
    float p = 1.0 - cb_xViewToProjection._m33;
    float cosine = dot(view, normal);
    // reflect() negates the doubled cosine in the original MAD.
    float3 ray = normalize(view + normal * -(cosine + cosine));
    float2 shift = ray.xy * translucent.fRefraction * screen.z;
    float z = tDepth.Sample(LinearClampClamp, shift * p + screen.xy).x;
    float m = cb_xViewToProjection._m22;
    float n = cb_xViewToProjection._m23;
    float gap = bool(p) ? n / (z + m) - n / (screen.z + m)
                        : (screen.z - z) * cb_vInverseCameraRange.y;
    float bias = dot(translucent.fPush.xx, normal.zz) - translucent.fPush;
    return float2(abs(cosine), 1.0 - saturate((gap + bias) * translucent.fThicknessFactor));
}
"""
    entry = """
    float thickness = TranslucentThickness(input, normal, view);
    return TranslucentUv(normal, view, thickness);
}
"""
    flags = ["PIXEL_SHADER", "SM_THICKNESS", "PS_PERM_IMPOSTOR", "PS_NO_DIF_TEX"]
    surface = specialize_features(asset("material_surface.hlsl"), {"test": flags})["test"]
    compiler = D3DCompiler()
    before = compiler.compile(declarations + header + reference, "main", "ps_5_0")
    after = compiler.compile(declarations + surface + header + entry, "main", "ps_5_0")
    record = verify_bytecodes(before, after, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}


def test_detail_rotation_uses_the_second_u_gradient_and_falls_back_on_a_zero_sum() -> None:
    source = """
struct MaterialVaryings { float3 normal : NORMAL; float3 viewPosition : POSITION0; float2 detailUv : UV1; };
""" + asset("material_normals.hlsl") + """
float2 main(MaterialVaryings input, float2 detail : TEXCOORD) : SV_Target {
    return OrientDetailNormal(input, detail);
}
"""
    flags = ["PIXEL_SHADER", "PS_PERM_VISUALIZATION", "PS_NOR_D_TEX", "PS_NOR_D_UV1"]
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "main", "ps_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    for lane in "xy":
        value = graph.values[trace.outputs["SV_TARGET0." + lane]]
        assert value.operation == "movc"
        test, unrotated, rotated = value.operands
        assert graph.format(unrotated) == "TEXCOORD0." + lane
        assert graph.values[rotated].operation == "dp2"
        condition = graph.format(test, 12)
        assert condition.startswith("eq(0x00000000, dp2(")
        assert condition.endswith("0x3f800000, 0x3f800000))")
        for axis in "xy":
            assert f"deriv_rt{axis}_coarse(UV1.x)" in condition
        assert "UV1.y" not in condition


def test_dissolve_averages_surviving_taps_and_returns_zero_for_an_empty_mask() -> None:
    declarations = """
struct Dissolve { float3 vScrollSpeed; float fScale, fLoopSpeed, fLoopLength, fLoopOffset, fLength; };
cbuffer Frame : register(b1) { float cb_fTime; Dissolve cb_dissolve; }
Texture2D<float> tCutoff : register(t0);
SamplerState LinearWrapWrap : register(s2);
"""
    source = declarations + asset("material_varyings.hlsl") + asset("material_coverage.hlsl")
    source += "\nfloat main(MaterialVaryings input) : SV_Target { return DissolveSample(input); }\n"
    flags = ["PIXEL_SHADER", "TRANSFER_CUTOFF", "TRANSFER_UV0", "TRANSFER_UV1", "PS_DISSOLVE_UV1"]
    compiler = D3DCompiler()
    body = specialize_features(source, {"test": flags})["test"]
    code = compiler.compile(body, "main", "ps_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    nodes = graph.values
    result = nodes[trace.outputs["SV_TARGET0.x"]]
    assert result.operation == "movc"
    empty, fallback, average = result.operands
    assert nodes[fallback].operation == "0x00000000"
    assert nodes[average].operation == "div"
    total, count = nodes[average].operands
    assert nodes[empty].operation == "eq" and set(nodes[empty].operands) == {count, fallback}
    assert nodes[total].operation == nodes[count].operation == "dp4"
    assert "gather4:t0" in graph.format(total, 5)
    assert "UV1.x" in graph.format(count, 12)


@pytest.mark.parametrize(("features", "scale"), [
    (["PS_PERM_PREVIEW"], "0x3f1a023f"),
    (["PS_DIRECTIONAL_LIGHT", "SM_DEFERRED_LIGHT"], "0x3f1a0240"),
])
def test_sun_response_keeps_the_one_ulp_difference_in_ramp_scale(features, scale) -> None:
    declarations = """
cbuffer Lighting {
    float cb_fTimeOfDay;
    float3 cb_vDirectionalShadowColor;
    float cb_fDirectionalLightMapMul;
}
Texture2D<float4> tLightColorMap;
SamplerState LinearWrapClamp;
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", "material_features", "directional_light")
    )
    # PreviewSolid passes unit distance and occlusion. Keep the incident angle dynamic.
    source += "\nfloat main(float angle : TEXCOORD) : SV_Target { return SunResponse(angle, 1.0, 1.0); }\n"
    body = specialize_features(source, {"test": ["PIXEL_SHADER", *features]})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "main", "ps_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    response = graph.values[trace.outputs["SV_TARGET0.x"]]
    assert response.operation == "mad"
    assert scale in {graph.values[i].operation for i in response.operands[:2]}
    assert graph.values[response.operands[2]].operation == "0x3f1930f4"


@pytest.mark.parametrize(("signature", "kind", "widths"), [
    ("void main() { discard; }", "depth", [1]),
    ("float main() : SV_Depth { return 0.5; }", "depth", [1]),
    ("float2 main() : SV_Target1 { return 0; }", "color", [0, 2]),
    ("float4 main() : SV_Target2 { return 0; }", "color", [0, 0, 4]),
])
def test_framebuffer_slots_follow_the_pixel_shader(signature, kind, widths) -> None:
    code = D3DCompiler().compile(signature, "main", "ps_5_0")
    execution = material_execution({"stage": "pixel", "defines": []}, code)
    assert execution["output"] == kind
    assert execution["output_target_components"] == widths
    assert execution["output_targets"] == len(widths)


def test_clutter_depth_samples_diffuse_alpha_even_with_asg_enabled() -> None:
    source = """
cbuffer Projection : register(b5) { float cb_fMipBias; }
Texture2D<float4> tDiffuse : register(t0);
SamplerState LinearClampClamp : register(s6);
"""
    for name in ("material_varyings", *CLUTTER_PASSES):
        source += asset(name + ".hlsl") + "\n"
    flags = ["PIXEL_SHADER", "PS_PERM_DEPTH", "PS_ASG_TEX", "TRANSFER_UV0", "PS_ALPHA_CUTOFF"]
    body = specialize_features(source, {"test": [*flags, "SM_CLUTTER"]})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "commonPS", "ps_5_0")
    check_stage_linkage(material_vertex(compiler, flags, "main_clutter"), code)
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    discard = graph.format(trace.outputs["discard0"], 8)
    assert ".w(sample_b:t0(" in discard and "0x3e4ccccd" in discard


def test_gbuffer_material_response_preserves_the_asg_channel_order() -> None:
    code = material_pixel(
        "PS_PERM_GBUFFER", "PS_ASG_TEX", "TRANSFER_UV0", "TRANSFER_COLOR",
        "TRANSFER_NORMAL", "TRANSFER_VIEW_POSITION",
    )
    abi = ShaderReflector().abi(code)
    assert [row["mask"] for row in abi["outputs"]] == [15, 3, 15]
    graph = ValueGraph()
    trace = graph.trace(D3DCompiler().to_assembly(code, hex_literals=True).decode())
    assert "VERTEXCOLOR0.w" in graph.format(trace.outputs["SV_TARGET0.w"], 8)
    specular = graph.format(trace.outputs["SV_TARGET2.x"], 8)
    gloss = graph.format(trace.outputs["SV_TARGET2.y"], 8)
    assert specular.startswith(".w(sample_b:t1(")
    assert gloss.startswith(".y(sample_b:t1(")


@pytest.mark.parametrize("metal", [False, True])
def test_anisotropic_material_uses_the_profile_for_direction_response_and_tag(metal: bool) -> None:
    declarations = """
struct Index { uint uIdx; };
struct Hair { float2 vAnisotropicDirection; };
struct Metal {
    float2 vAnisotropicDirection;
    float fReflectMin, fReflectRangeRcp, fGlossMin, fGlossRangeRcp;
};
struct Profiles { Hair arrHair[32]; Metal arrMetal[32]; };
cbuffer Frame { Index cb_materialIndex; float cb_fMipBias; }
cbuffer Materials { Profiles cb_profiles; }
Texture2D<float4> tDif : register(t0);
Texture2D<float4> tAsg : register(t1);
SamplerState LinearWrapWrap : register(s2);
"""
    flags = [
        "PIXEL_SHADER", "PS_PERM_GBUFFER", "PS_ASG_TEX", "TRANSFER_UV0",
        "TRANSFER_VIEW_POSITION", "TRANSFER_TANGENTS", "TRANSFER_NORMAL",
    ]
    if metal:
        flags.extend(["PS_MATERIAL_METAL", "PS_METAL_REMAP_GLOSS_REFLECT"])
    else:
        flags.append("PS_MATERIAL_HAIR")
    entries = """
float4 Actual(MaterialVaryings input) : SV_Target {
    return WriteGBuffer(input).material;
}
float4 Reference(MaterialVaryings input) : SV_Target {
    uint index = cb_materialIndex.uIdx;
    float4 asg = tAsg.SampleBias(LinearWrapWrap, input.uv, cb_fMipBias);
    float3 t = normalize(input.tangent);
    float3 b = normalize(input.bitangent);
#if PS_MATERIAL_METAL
    Metal p = cb_profiles.arrMetal[index];
    float reflectivity = asg.a * p.fReflectRangeRcp + p.fReflectMin;
    float gloss = asg.g * p.fGlossRangeRcp + p.fGlossMin;
    uint tag = 6;
#else
    Hair p = cb_profiles.arrHair[index];
    float reflectivity = asg.a;
    float gloss = asg.g;
    uint tag = 4;
#endif
    float2 d = p.vAnisotropicDirection;
    float angle = EncodeTangentAngle(normalize(input.normal), normalize(t * d.x + b * d.y));
    return float4(reflectivity, gloss, angle, float((index % 32u) * 8u + tag) / 255.0);
}
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    ) + entries
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    actual = compiler.compile(body, "Actual", "ps_5_0")
    expected = compiler.compile(body, "Reference", "ps_5_0")
    wrong = compiler.compile(body.replace("8u + tag", "8u + tag + 1u"), "Reference", "ps_5_0")
    record = verify_bytecodes(expected, actual, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}
    assert verify_bytecodes(wrong, actual, ordered_only=True).record["status"] == "inconclusive"


@pytest.mark.parametrize("cutout", [True, False])
def test_mesh_decal_uses_diffuse_coverage_and_projects_onto_the_existing_normal(cutout: bool) -> None:
    code = material_pixel(
        "PS_PERM_GBUFFER", "PS_MESH_DECAL", "PS_AGS_TEX", "PS_NOR_TEX",
        "PS_BEND_GBUFFER_NORMAL", "PS_ALPHA_CUTOFF" if cutout else "PS_GBUFFER_BLEND",
        "TRANSFER_COLOR", "TRANSFER_SCREEN_UV", "TRANSFER_UV0", "TRANSFER_NORMAL",
        "TRANSFER_TANGENTS", "TRANSFER_VIEW_POSITION",
    )
    graph = ValueGraph()
    trace = graph.trace(D3DCompiler().to_assembly(code, hex_literals=True).decode())

    def expression(name: str) -> str:
        return graph.format(trace.outputs[name], 10)

    assert ".x(sample_b:t2(" in expression("SV_TARGET0.x")
    assert expression("SV_TARGET2.x").startswith(".z(sample_b:t2(")
    assert expression("SV_TARGET2.y").startswith(".y(sample_b:t2(")
    if cutout:
        assert ".w(sample_b:t0(" in expression("discard0")
        assert ".w(sample_b:t2(" in expression("SV_TARGET0.w")
    else:
        assert "discard0" not in trace.outputs
        assert trace.outputs["SV_TARGET0.w"] == trace.outputs["SV_TARGET2.w"]
        assert expression("SV_TARGET2.w").startswith(".w(sample_b:t0(")

    pending = [trace.outputs[f"SV_TARGET1.{lane}"] for lane in "xy"]
    visited = set()
    while pending:
        index = pending.pop()
        if index not in visited:
            visited.add(index)
            pending.extend(graph.values[index].operands)
    operations = {graph.values[i].operation for i in visited}
    assert any(op.startswith("sample_b:t3(") for op in operations)
    assert any(op.startswith("sample:t4(") for op in operations)


def test_editor_grid_preserves_the_two_binary32_ramp_widths() -> None:
    declarations = """
cbuffer Camera { float4x4 viewToWorld; }
"""
    flags = [
        "PIXEL_SHADER", "PS_PERM_FORWARD", "PS_EDITOR_VISUALIZATION",
        "TRANSFER_NORMAL", "TRANSFER_COLOR", "TRANSFER_VIEW_POSITION",
    ]
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    )
    body = specialize_features(source, {"test": flags})["test"]
    reference = """
float3 GridLines(float3 position, float start, float end)
{
    float3 cell = frac(position) - 0.5;
    float inverseWidth = start == 0.95 ? 33.3332977 : 249.999496;
    float3 t = saturate((abs(cell + cell) - start) * inverseWidth);
    float3 slope = 3.0 + -2.0 * t;
    return slope * (t * t);
}
"""
    compiler = D3DCompiler()
    begin = body.index("float3 GridLines(")
    end = body.index("ForwardOutput EditorGrid(")
    actual = compiler.compile(body, "commonPS", "ps_5_0")
    expected = compiler.compile(body[:begin] + reference + body[end:], "commonPS", "ps_5_0")
    wrong = compiler.compile(body.replace("0.994", "0.995"), "commonPS", "ps_5_0")
    record = verify_bytecodes(expected, actual, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}
    assert verify_bytecodes(wrong, actual, ordered_only=True).record["status"] == "inconclusive"


def test_diffuse_and_light_caps_share_the_view_space_lookup() -> None:
    declarations = """
cbuffer Frame : register(b5) { float cb_fMipBias; }
Texture2D<float4> tDif : register(t0);
Texture2D<float4> tAsg : register(t1);
Texture2D<float4> tLightCap : register(t2);
SamplerState LinearWrapWrap : register(s3);
SamplerState LinearClampClamp : register(s6);
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    )
    flags = [
        "PIXEL_SHADER", "PS_PERM_GBUFFER", "PS_MAT_CAP_DIF", "PS_LIGHT_CAP_MASKED", "PS_ASG_TEX",
        "TRANSFER_VIEW_POSITION", "TRANSFER_UV0", "TRANSFER_NORMAL",
    ]
    compiler = D3DCompiler()
    body = specialize_features(source, {"test": flags})["test"]
    code = compiler.compile(body, "commonPS", "ps_5_0")
    graph = ValueGraph()
    graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    (diffuse,) = [v for v in graph.values if v.operation.startswith("sample_b:t0(")]
    (light,) = [v for v in graph.values if v.operation.startswith("sample:t2(")]
    assert diffuse.operands[:2] == light.operands[:2]
    for coord in light.operands[:2]:
        expression = graph.format(coord, 20)
        assert "NORMAL0." in expression and "VIEW_POSITION0." in expression
        assert "UV0." not in expression


@pytest.mark.parametrize("decal", [False, True])
def test_impostor_bakes_rounded_paint_and_preserves_decal_alpha(decal) -> None:
    declarations = """
cbuffer CB_IMPOSTORS_INFO : register(b6) { uint uBakeColor, uColor; }
cbuffer Frame : register(b5) { float cb_fMipBias; }
Texture2D<float4> tDif : register(t0);
SamplerState LinearWrapWrap : register(s3);
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    )
    flags = [
        "PIXEL_SHADER", "PS_PERM_IMPOSTOR",
        "TRANSFER_VIEW_POSITION", "TRANSFER_UV0", "TRANSFER_NORMAL",
    ]
    if decal:
        flags.append("PS_GBUFFER_BLEND")
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "commonPS", "ps_5_0")
    execution = material_execution({"stage": "pixel", "defines": flags}, code)
    assert {"slot": 6, "profile": "material-impostor"} in execution["constant_buffers"]
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    red = graph.format(trace.outputs["SV_TARGET0.x"], 12)
    assert "cb6[0].x" in red and "cb6[0].y" in red
    assert red.count("mad(") == 1 and "add(" in red and "mul(" in red
    alpha = graph.format(trace.outputs["SV_TARGET0.w"], 10)
    assert ".w(sample_b:t0(" in alpha
    assert ("cb6[0].x" in alpha) == (not decal)
    assert "cb6[0].y" not in alpha


def test_fixture_uses_the_same_interpolator_registers_as_the_pixel_shader() -> None:
    flags = [
        "PIXEL_SHADER", "PS_PERM_GBUFFER", "PS_ASG_TEX", "PS_ASG_UV1",
        "TRANSFER_UV0", "TRANSFER_UV1", "TRANSFER_VIEW_POSITION",
        "TRANSFER_COLOR", "TRANSFER_NORMAL", "PS_NO_DIF_TEX",
    ]
    pixel = material_pixel(*flags)
    vertex = material_vertex(D3DCompiler(), flags)
    check_stage_linkage(vertex, pixel)
    flags.remove("TRANSFER_UV0")
    # UV1 would shift from zw to xy even though the semantic name survives.
    with pytest.raises(ValueError, match="UV1"):
        check_stage_linkage(material_vertex(D3DCompiler(), flags), pixel)


def test_fixture_preserves_volume_textures_and_exercises_clustered_lights() -> None:
    code = D3DCompiler().compile("""
        Texture3D<float> tLaserFog : register(t4);
        StructuredBuffer<uint> sbVoxelLightIds : register(t11);
        SamplerState PointWrapWrap : register(s0);
        cbuffer LightProps : register(b8) { float4 color; }
        float4 main(float3 uv : UV0) : SV_Target {
            return color * sbVoxelLightIds[0] * tLaserFog.Sample(PointWrapWrap, uv);
        }
    """, "main", "ps_5_0")
    fixture = material_execution({"stage": "pixel", "defines": []}, code)
    assert fixture["texture_kinds"] == ["3d"]
    assert fixture["texture_slots"] == [4]
    assert fixture["samplers"][0]["filter"] == "point"
    assert fixture["structured_inputs"] == [
        {"slot": 11, "elements": 33, "stride": 4, "profile": "main-light"}
    ]
    assert fixture["constant_buffers"] == [
        {"slot": 8, "profile": "main-light-lights"},
        {"slot": 3, "profile": "material"},
    ]


def test_character_icon_keeps_all_three_passes_and_its_own_constant_slot() -> None:
    declarations = """
Texture2D<float4> tDif : register(t0);
SamplerState LinearWrapWrap : register(s3);
cbuffer CB_COLOR : register(b0) { float4 cb_vObjectColor; }
cbuffer CB_PERFRAME : register(b12) { float cb_fMipBias; }
cbuffer CB_PASS : register(b13) { uint4 vPass; float3 vLight0Color, vLight1Color; }
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    )
    flags = [
        "PIXEL_SHADER", "SM_CHARACTER", "PS_PERM_CHARACTER_ICON",
        "TRANSFER_VIEW_POSITION", "TRANSFER_UV0", "TRANSFER_NORMAL",
    ]
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "commonPS", "ps_5_0")
    check_stage_linkage(material_vertex(compiler, flags), code)
    execution = material_execution({"stage": "pixel", "defines": flags}, code)
    profiles = {b["slot"]: b["profile"] for b in execution["constant_buffers"]}
    assert profiles == {0: "material-color", 3: "material", 12: "material", 13: "material"}
    # FXC folds the early exits into selects when they are inside a helper.
    assert sum(op.name == "ret" for op in decode(parse(code)).body) == 3
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    color = graph.format(trace.outputs["SV_TARGET0.x"], 7)
    assert "cb13[0].x" in color and "cb0[0].x" in color
    assert "NORMAL0.x" in color and "cb13[1].x" in color


def test_reflection_prepass_writes_specular_and_gloss_from_different_lanes() -> None:
    declarations = """
cbuffer CB_OFFSET_PARAMS : register(b0)
{
    struct { float4 vDiffuse; float fGlow, fGloss, fSpecular, fAlpha; } cb_offset;
}
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    )
    flags = [
        "PIXEL_SHADER", "PS_PERM_TRANSPARANT_SURFACE_REFLECTION", "PS_GLASS",
        "PS_SET_PARAMS", "TRANSFER_NORMAL", "PS_FLIP_BACKFACE_NORMALS",
    ]
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "commonPS", "ps_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    assert graph.format(trace.outputs["SV_TARGET0.x"]) == "cb0[1].z"
    assert graph.format(trace.outputs["SV_TARGET0.y"]) == "cb0[1].y"
    assert "tDif" not in body and "tAsg" not in body


@pytest.mark.parametrize("glass", [False, True])
def test_reflection_cutouts_preserve_coverage_gloss_and_specular(glass: bool) -> None:
    declarations = """
struct MaterialVaryings { float4 asg : COLOR0; float4 direction : TEXCOORD0; };
float4 ReadAsg(MaterialVaryings input) { return input.asg; }
float3 MaterialNormal(MaterialVaryings input) { return input.direction.xyz; }
void DissolveDistance(MaterialVaryings input) {
    if (abs(input.direction.w) >= 1.0) discard;
}
float2 EncodeViewNormal(float3 normal) { return normal.xy; }
static const float SURFACE_REFLECTION_TAG = 0.75;
"""
    reference = """
void main(MaterialVaryings input, out float4 material : SV_Target0, out float2 normal : SV_Target1)
{
    if (input.asg.r < 0.5) discard;
    if (abs(input.direction.w) >= 1.0) discard;
    float2 channels = input.asg.ag;
#if PS_GLASS
    channels += 1.0;
#endif
    material = float4(channels, 0.0, SURFACE_REFLECTION_TAG);
    normal = input.direction.xy;
}
"""
    flags = ["SM_REFLECTION_PASS", "PS_ASG_TEX", "PS_ALPHA_CUTOFF", "TRANSFER_CUTOFF"]
    flags.append("PS_GLASS" if glass else "PS_WATER")
    compiler = D3DCompiler()

    def compile_pass(source: str, entry: str) -> bytes:
        body = specialize_features(declarations + source, {"test": flags})["test"]
        return compiler.compile(body, entry, "ps_5_0")

    rebuilt = compile_pass(asset("material_gbuffer.hlsl"), "WriteReflectionSurface")
    expected = compile_pass(reference, "main")
    status = verify_bytecodes(expected, rebuilt, ordered_only=True).record["status"]
    assert status in {"dxbc-exact", "program-exact", "proved"}
    for wrong in (reference.replace(".ag;", ".ga;"), reference.replace(">= 1.0", "> 1.0")):
        bad = compile_pass(wrong, "main")
        assert verify_bytecodes(bad, rebuilt, ordered_only=True).record["status"] == "inconclusive"


@pytest.mark.parametrize(("pass_name", "swizzle"), [("BEHIND", "ywxz"), ("SURFACE", "yxwz")])
def test_glass_dissolve_keeps_asg_channels_in_the_original_lanes(pass_name: str, swizzle: str) -> None:
    declarations = """
struct Dissolve {
    float3 vScrollSpeed;
    float fScale, fLoopSpeed, fLoopLength, fLoopOffset, fLength, fRcpFade, fFadePower;
    float4 vStartColor, vEndColor;
};
struct Glass { float fTransparencyFront, fTransparencyBack; };
cbuffer Frame {
    Glass cb_glass;
    Dissolve cb_dissolve;
    float cb_fTime, cb_fMipBias, cb_fDirectionalLightIntensity;
    float cb_fTimeOfDay, cb_fDirectionalLightMapMul;
    float3 cb_vDirectionalLightDirectionView;
    float4 cb_vDirectionalShadowColor;
    float2 cb_vRenderScale, cb_vUvLimit;
};
Texture2D tDif, tAsg, tNor, tLightColorMap, tFrame;
Texture2D<float> tCutoff, tDepth;
SamplerState LinearWrapWrap, LinearWrapClamp, PointClampClamp, LinearMirrorMirror;
"""
    flags = [
        "PIXEL_SHADER", f"PS_PERM_TRANSPARANT_{pass_name}", "PS_GLASS", "PS_REFLECTION_OFF",
        "PS_ALPHA_CUTOFF", "PS_DISSOLVE_UV0", "PS_ASG_TEX", "PS_NOR_TEX", "PS_FLIP_BACKFACE_NORMALS",
        "TRANSFER_COLOR", "TRANSFER_CUTOFF", "TRANSFER_FOG_COLOR", "TRANSFER_NORMAL",
        "TRANSFER_SCREEN_UV", "TRANSFER_TANGENTS", "TRANSFER_UV0", "TRANSFER_VIEW_POSITION",
    ]
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    )
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    shader = compiler.compile(body, "commonPS", "ps_5_0", release=True)
    assembly = compiler.to_assembly(shader).decode()
    # Coverage dies at the cutout. The specular channel survives until the highlight dot.
    assert f"r0.xyzw, v2.xyxx, t1.{swizzle}," in assembly
    lane = "xyzw"[swizzle.index("w")]
    assert f"dp2 r0.{lane}, r0.{lane * 4}, r0.xxxx" in assembly


@pytest.mark.parametrize("high_quality", [False, True])
def test_opaque_glass_limits_transmission_by_shadow_visibility(high_quality: bool) -> None:
    source = """
struct MaterialResponse { float gloss, specular, glow; };
struct MaterialSurface { float3 normal; MaterialResponse response; };
struct Glass { float fTransmissionRange, fTransmissionBase; };
cbuffer Frame : register(b1) {
    Glass cb_glass;
    float cb_fDirectionalLightIntensity, cb_fTimeOfDay, cb_fDirectionalLightMapMul;
    float4 cb_vDirectionalShadowColor;
    float4x4 viewToWorld;
};
Texture2D tLightColorMap;
SamplerState LinearWrapClamp;
""" + asset("directional_light.hlsl") + asset("material_lighting.hlsl") + """
float main(float4 normalAndShadow : NORMAL, float3 light : DIR) : SV_Target {
    MaterialSurface surface = (MaterialSurface)0;
    surface.normal = normalAndShadow.xyz;
#if PS_SHADER_QUALITY_HIGH
    float visibility = normalAndShadow.w;
#else
    float visibility = 1.0;
#endif
    GlassView eye = (GlassView)0;
    GlassResponse response = PrepareGlassResponse(surface.response);
    return GlassSun(surface, eye, response, light, 1.0, visibility).transmitted;
}
"""
    flags = ["SM_MATERIAL_SUN", "PS_GLASS_OPAQUE", "PS_TRANSMISSION"]
    flags.append("PS_SHADER_QUALITY_HIGH" if high_quality else "PS_SHADER_QUALITY_MEDIUM")
    body = specialize_features(source, {"test": flags})["test"]
    code = D3DCompiler().compile(body, "main", "ps_5_0", release=True)
    terms = Terms()
    result = execute(terms, decode(parse(code)), "fxc", {"o0.x": "transmitted"})
    app, zero = terms.app, terms.zero
    normal = [app("$input_v0." + lane) for lane in "xyz"]
    light = [app("$input_v1." + lane) for lane in "xyz"]
    cosine = app("max", app("dp3", *normal, *light), zero)
    raw = app("mad", cosine, app("cb1.x", zero), app("cb1.y", zero))
    intensity = app("cb1.z", zero)
    # High quality caps the material response at the shadow sample and also
    # applies that sample to the light. The other passes use full visibility.
    if high_quality:
        visibility = app("$input_v0.w")
        direct = app("mul", visibility, intensity)
        expected = app("mul", direct, app("min", raw, visibility))
    else:
        expected = app("mul", app("min", raw, terms.word(0x3F800000)), intensity)
    op, (_, enabled, disabled) = terms.nodes[result.outputs["o0.x"]]
    assert op == "select" and disabled == zero and enabled == expected


def test_behind_pass_uses_two_independent_weighted_targets() -> None:
    declarations = """
Texture2D<float4> tDepth : register(t7);
Texture2D<float4> tDif : register(t0);
Texture2D<float4> tAsg : register(t1);
SamplerState PointClampClamp : register(s1);
SamplerState LinearWrapWrap : register(s3);
float cb_fMipBias, cb_fDirectionalLightIntensity;
float3 cb_vDirectionalLightDirectionView, cb_vDirectionalLightColor;
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    )
    flags = [
        "PIXEL_SHADER", "PS_PERM_TRANSPARANT_BEHIND", "PS_REFLECTION_OFF",
        "PS_WATER", "PS_ASG_TEX", "TRANSFER_COLOR", "TRANSFER_VIEW_POSITION",
        "TRANSFER_SCREEN_UV", "TRANSFER_NORMAL", "TRANSFER_UV0",
    ]
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "commonPS", "ps_5_0")
    check_stage_linkage(material_vertex(compiler, flags), code)
    execution = material_execution({"stage": "pixel", "defines": flags}, code)
    assert execution["output_target_components"] == [3, 2]
    assert "tFrame" not in body and "taReflection" not in body
    terms = Terms()
    trace = execute(terms, decode(parse(code)), "fxc", {"o1.x": "alpha", "o1.y": "weight"})
    # The second target stores alpha * weight and the weight itself. Alpha
    # is clamped after scaling water opacity by the directional intensity.
    nodes = terms.nodes
    op, (alpha, weight) = nodes[trace.outputs["o1.x"]]
    assert op == "mul" and weight == trace.outputs["o1.y"]
    op, (scaled, lower) = nodes[alpha]
    assert op == "max" and lower == terms.word(0x3F99999A)  # 1.2
    op, (lit, scale) = nodes[scaled]
    assert op == "mul" and scale == terms.word(0x3FC00000)  # 1.5
    op, (opacity, intensity) = nodes[lit]
    assert op == "mul" and nodes[opacity][0] == "sat"
    assert nodes[intensity] == ("cb0.y", (terms.word(0),))


def test_terrain_reflection_pass_uses_scrolling_world_coordinates() -> None:
    declarations = """
cbuffer CB_PERFRAME : register(b12) { float2 cb_vWaterScroll; float cb_fWaterMapPatchSize; }
cbuffer CB_PROJECTION : register(b5) { float cb_fMipBias; }
Texture2D<float2> tWaterNormal : register(t20);
SamplerState LinearWrapWrap : register(s3);
"""
    source = declarations + "\n".join(
        asset(name + ".hlsl") for name in ("material_varyings", *PIXEL_PASSES)
    )
    flags = [
        "PIXEL_SHADER", "PS_PERM_TRANSPARANT_SURFACE_REFLECTION", "PS_WATER",
        "PS_FLOW_MAP_UV0", "TERRAIN_WATER", "TERRAIN_WATER_UNDER_SURFACE",
        "TRANSFER_WORLD_POSITION", "TRANSFER_VIEW_POSITION", "TRANSFER_TANGENTS",
        "TRANSFER_NORMAL", "TRANSFER_SCREEN_UV", "TRANSFER_UV0",
    ]
    body = specialize_features(source, {"test": flags})["test"]
    compiler = D3DCompiler()
    code = compiler.compile(body, "commonPS", "ps_5_0")
    check_stage_linkage(material_vertex(compiler, flags), code)
    graph = ValueGraph()
    graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    samples = [v for v in graph.values if v.operation.startswith("sample_b:")]
    assert len(samples) == 1 and samples[0].operation.startswith("sample_b:t20(")
    u = graph.format(samples[0].operands[0], 5)
    assert "WORLD_POSITION0.x" in u and "cb12[0].x" in u
    assert "tFlowMap" not in body


@pytest.mark.parametrize("underwater", [False, True])
def test_water_refraction_preserves_the_critical_angle_and_index_ratio(underwater: bool) -> None:
    source = """
struct MaterialVaryings {
    float3 tangent, bitangent, normal, worldPosition, viewPosition;
};
Texture2D<float2> tWaterNormal;
SamplerState LinearWrapWrap;
float2 cb_vContainerPixelSize, cb_vRenderScale, cb_vWaterScroll;
float3 cb_vDirectionalLightToWaterWorld;
float cb_fProjectionScale, cb_fWaterMapPatchSize, cb_fMipBias, cb_fDirectionalLightIntensity;
float4x4 viewToWorld;
""" + asset("material_waves.hlsl") + asset("material_refraction.hlsl") + """
float2 main(float4 eyeParams : TEXCOORD0, float2 direction : TEXCOORD1,
            float4 waves : TEXCOORD2) : SV_Target {
    WaterView eye = (WaterView)0;
    eye.nDotV = eyeParams.x;
    eye.depth = eyeParams.y;
    eye.fade.x = eyeParams.z;
    eye.toEye.xy = direction;
    WaterWaves water = (WaterWaves)0;
    water.normal.xy = waves.xy;
    water.combined.xy = waves.zw;
    return RefractWater(eyeParams.ww, eye, water);
}
"""
    flags = ["TERRAIN_WATER", "SM_DETAILED_LIGHTING", "SM_CLUSTERED"]
    if underwater:
        flags.append("TERRAIN_WATER_UNDER_SURFACE")
    body = specialize_features(source, {"test": flags})["test"]
    code = D3DCompiler().compile(body, "main", "ps_5_0", release=True)
    terms = Terms()
    result = execute(terms, decode(parse(code)), "fxc", {"o0.x": "u", "o0.y": "v"})
    app, word = terms.app, terms.word
    facing = app("$input_v0.x")
    one = word(0x3F800000)
    sin2 = app("mad", app("fneg", facing), facing, one)
    # The critical angle uses 1 / 1.33². Underwater, the square root uses
    # the square of the already rounded index, one ULP above float(1.33²).
    critical = word(0x3F10B903)
    squared = word(0x3FE26B52) if underwater else critical
    transmitted = app("sqrt", app("mad", app("fneg", sin2), squared, one))
    eta = 0x3FAA3D71 if underwater else 0x3F407B30
    bend = app("mad", facing, word(eta | 0x80000000), app("fneg", transmitted))
    for lane in "xy":
        normal = app("$input_v2." + lane)
        ray = app("mad", app("$input_v1." + lane), word(eta), app("mul", bend, normal))
        if underwater:
            ray = app("and", ray, app("ge", critical, sin2))
        # The ray is masked before adding wave distortion to the offset.
        _, (pixels, _, _) = terms.nodes[result.outputs["o0." + lane]]
        _, (offset, _) = terms.nodes[pixels]
        op, (actual, _, _) = terms.nodes[offset]
        assert op == "mad" and actual == ray


def test_shadow_filter_preserves_comparison_gathers_and_offsets() -> None:
    declarations = """
float3 cb_vDirectionalLightDirectionWorld;
float2 cb_vCascadeSize, cb_vCascadePixelSize, cb_vInverseCameraRange;
float4x4 viewToWorld, cb_arrCascades[4];
float4 cb_vCascadeSplits;
float cb_fTransparentUseCascade;
struct Clouds {
    float3 vPlanetCenter;
    float fAtmosphereRadiusSqr;
    float2 vRawScroll;
    float fCloudCoveragesInv, fCloudShadowCoveragesInv;
};
Clouds cb_clouds;
Texture2DArray<float4> taCascades : register(t12);
SamplerComparisonState sShadowSamplerLinear : register(s12);
Texture2D<float> tCloudMap;
SamplerState LinearWrapWrap;
"""
    entry = """
float main(float3 uv : UV0, uint layer : SV_PrimitiveID) : SV_Target {
    return FilterCascade(uv, layer, 1.0);
}
"""
    flags = ["PS_SHADER_QUALITY_HIGH", "SM_GLASS_PASS"]
    body = specialize_features(
        asset("shadow_filter.hlsl") + asset("material_shadows.hlsl"), {"test": flags}
    )["test"]
    compiler = D3DCompiler()
    code = compiler.compile(declarations + body + entry, "main", "ps_5_0")
    graph = ValueGraph()
    graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    gathers = [v for v in graph.values if v.operation.startswith("gather4_c")]
    assert len(gathers) == 9
    assert len({v.operands for v in gathers}) == 1
    for x in (-2, 0, 2):
        for y in (-2, 0, 2):
            name = f"gather4_c_aoffimmi:t12({x},{y},0)" if x or y else "gather4_c:t12("
            assert any(v.operation.startswith(name) for v in gathers)
