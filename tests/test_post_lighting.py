"""Verify the composition and light shaft paths against synthetic G-buffer inputs."""

from itertools import product

from shader_toolchain.dxbc import parse
from shader_toolchain.proof.tokens import decode
from shader_toolchain.recipes.common import asset
from shader_toolchain.sbc import D3DCompiler


FRAME = asset("projection_abi.hlsl") + """
struct FogParams {
    float4 cb_vFogStartColor, cb_vFogEndColor;
    float cb_fFogStart, cb_fFogInvRange, cb_fFogFalloff, cb_fFogInvFade;
    float4 cb_vVerticalFogStartColor, cb_vVerticalFogEndColor;
    float cb_fVerticalFogInvFade, cb_fVerticalFogFalloff, cb_fVerticalFogStart, cb_fVerticalFogInvRange;
};
cbuffer CB_PERFRAME : register(b12) {
    FogParams cb_fogs[2];
    float3 cb_vDirectionalLightDirectionWorld, cb_vDirectionalLightDirectionView;
    float3 cb_vDirectionalLightToWaterWorld, cb_vDirectionalLightColor;
    float cb_fDirectionalLightIntensity, cb_fTodFactor, cb_fWaterFogHeight, cb_fWaterSurface;
    float cb_fWaterMapPatchSize, cb_fWaterHeightScale;
    float2 cb_vWaterScroll, cb_vCascadeSize, cb_vCascadePixelSize;
    float4x4 cb_arrCascades[4];
    float3 cb_vGodRaysColor;
    float cb_fGodRaysCloudCover, cb_fGodRaysIntensity;
}
SamplerState LinearWrapWrap : register(s3);
"""


def bindings(layout):
    return "// SM_BINDINGS_BEGIN\n" + FRAME + layout + "// SM_BINDINGS_END\n"


def test_composition_reads_the_normal_only_once_per_pixel(shared_pixels):
    definitions = (
        ["PIXEL_SHADER", "SM_COMPOSITION", "PS_REFLECTION_" + mode, *camera, *shadow, *water]
        for mode, camera, shadow, water in product(
            ("OFF", "SINGLE", "MULTI"), ([], ["ORTHO"]), ([], ["PS_CASCADE"]),
            ([], ["PS_UNDER_WATER_FOG"]),
        )
    )
    variants = shared_pixels(
        "post_composition", definitions,
        ("view_position", "material_tags", "material_ground_normal", "probe_uv",
         "material_fog", "water_caustics"),
        bindings("""
SamplerState PointWrapWrap : register(s0);
SamplerState LinearMirrorMirror : register(s11);
Texture2D<float4> tDif : register(t0);
Texture2D<float2> tNor : register(t1);
Texture2D<float4> tMat : register(t2);
Texture2D<float> tHzb : register(t3);
Texture2D<float3> tLight : register(t4);
Texture2D<float3> tIndirect : register(t5);
Texture2DArray<float4> taReflection : register(t7);
Texture2D<float2> tWaterNormal : register(t8);
Texture2D<float> tWaterHeight : register(t9);
Texture2D<float2> tCascadeAo : register(t10);
"""), 24,
    )
    compiler = D3DCompiler()
    for flags, source in variants.items():
        shader = compiler.compile(source, "mainPS", "ps_5_0", release=True)
        ops = decode(parse(shader)).body
        loads = [op.args[2].slot for op in ops if op.name == "ld"]
        water = "PS_UNDER_WATER_FOG" in flags
        assert loads.count("t1") == int(water or "PS_REFLECTION_OFF" not in flags)
        assert loads.count("t10") == int("PS_CASCADE" in flags)
        assert loads.count("t5") == int("PS_REFLECTION_MULTI" in flags)
        assert sum(op.name == "sample_l" and op.args[2].slot == "t8" for op in ops) == 2 * water


def test_light_shafts_march_once_and_sample_both_caustic_bands_underwater(shared_pixels):
    variants = shared_pixels(
        "post_godrays", [["PIXEL_SHADER"], ["PIXEL_SHADER", "PS_UNDER_WATER"]],
        ("view_position", "shadow_filter", "water_caustics"),
        bindings("""
cbuffer HDR : register(b9) { struct { float fPow, fBase, fRangeRcp; } cb_hdr; }
SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
SamplerComparisonState sShadowSamplerLinear : register(s12);
Texture2D<float> tHzb : register(t0);
Texture2DArray<float4> taCascades : register(t1);
Texture2D<float> tTemporal : register(t3);
Texture2D<float> tVolatile : register(t4);
Texture2D<float2> tWaterNormal : register(t5);
"""), 2,
    )
    compiler = D3DCompiler()
    for flags, source in variants.items():
        shader = compiler.compile(source, "mainPS", "ps_5_0", release=True)
        ops = decode(parse(shader)).body
        start, = (i for i, op in enumerate(ops) if op.name == "loop")
        end, = (i for i, op in enumerate(ops) if op.name == "endloop")
        march = ops[start + 1:end]
        assert any(op.name == "uge" and op.args[2].bits == (42,) for op in march)
        assert sum(op.name == "gather4_c" for op in march) == 4
        water = "PS_UNDER_WATER" in flags
        assert [op.args[2].slot for op in march if op.name == "sample_l"] == ["t5", "t5"] * water
        assert [op.args[2].slot for op in ops[end:] if op.name == "sample_l"] == ["t3", "t4"]
