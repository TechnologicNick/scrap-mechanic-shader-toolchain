"""Specialize the entire indirect-light feature matrix without a game install."""

import pytest

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.dxbc import parse
from shader_toolchain.gpu_fuzz import texture_inputs
from shader_toolchain.proof.control import execute
from shader_toolchain.proof.terms import Terms
from shader_toolchain.proof.tokens import decode
from shader_toolchain.recipes.indirect_light import INDIRECT_PASSES, indirect_draw
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler

BINDINGS = """// SM_BINDINGS_BEGIN
cbuffer CB_AO_SETTINGS : register(b0)
{
    struct {
        float3 vStart;
        float3 vAdd;
        float fProjectionScale;
        float fInvSSGIKillSwitch;
        float fThresholdBase;
        float2 vFlippedPixelSize;
        uint2 vuSize;
        float2 vRenderScale;
        float2 vInvRenderScale;
        uint uSSMask;
        struct { float3 vPointView; uint uWordIndex; uint uBitIndex; } arrSsLight[4];
    } cb_settings;
}
cbuffer CB_PROJECTION : register(b5)
{
    float4x4 cb_xViewToProjection;
    float4x4 viewToWorld;
    float4x4 cb_xPrevViewToWorld;
    float4x4 cb_xPrevWorldToViewProjection;
    float4 cb_vNearFarViewCorner;
    float2 cb_vViewTranslate;
    float2 cb_vPrevRenderScale;
    float2 cb_vTargetSize;
    float cb_f720To4K;
    float2 cb_vViewToScreenScale;
    float cb_fRenderScaleStability;
}
cbuffer Cluster : register(b6)
{
    struct {
        uint uClusterSliceSize;
        uint uClusterWidth;
        float fClusterNearBias;
        float fRcpClusterRange;
        float fClusterMaxFarReflections;
        float3 vVoxelDims;
    } cb_cluster;
}
cbuffer Hdr : register(b9) { struct { float fMaxDepth; } cb_hdr; }
cbuffer Reflections : register(b11)
{
    struct {
        struct {
            float3 vPosition;
            float fSlotIndex;
            float3 vExtents;
            float fParallax;
            float fBlend;
            float fGiInfinit;
            float fGiEnable;
            float fMarginRcp;
            float3 vMin;
            float3 vMax;
            float fMargin;
            float fIsFallback;
            float fGpuEnable;
            float3 vGpuExtents;
            float3 vGpuPosition;
            float fGpuMargin;
            float fGpuMarginRcp;
        } vecProbes[2];
    } cb_reflections;
}
cbuffer CB_PERFRAME : register(b12)
{
    float3 cb_vDirectionalLightDirectionView;
    float cb_fDirectionalLightIntensity;
    float cb_fTime;
    float cb_fFrameRateScale;
    float cb_fTodFactor;
    struct {
        struct { float4 vSpecularColor; float fDiffuseCompensation; } arrMetal[32];
    } cb_profiles;
}
SamplerState PointClampClamp : register(s1);
SamplerState LinearClampClamp : register(s6);
SamplerState LinearMirrorMirror : register(s11);
Texture2D<float2> tNormal : register(t0);
Texture2D<float> tAoDepth : register(t1);
Texture2D<float> tHzb : register(t2);
Texture2D<float4> tMaterial : register(t3);
Texture2D<float> tScreenNoise : register(t4);
Texture2DArray<float4> taReflection : register(t5);
Texture2DArray<float4> taGi : register(t6);
Texture2DArray<float> taAo : register(t7);
Texture2D<float2> tSSGITemporal : register(t8);
Texture2D<float4> tDiffuse : register(t9);
Texture2D<float3> tSSR : register(t10);
Texture2D<float> tHitCache : register(t11);
Texture2D<float> tVolatile : register(t12);
StructuredBuffer<uint> sbVoxelLightIds : register(t21);
// SM_BINDINGS_END
"""


def policies():
    for camera in ([], ["ORTHO"]):
        for cascade in ([], ["PS_CASCADE"]):
            for mode in ("", "REFLECTION", "REFLECTION PROBE_GI",
                         "REFLECTION PROBE_GI SSGI", "REFLECTION PROBE_GI ULTRA"):
                flags = ["PIXEL_SHADER", *camera, *cascade, *("PS_" + m for m in mode.split())]
                for quality in ("", "LOW", "MEDIUM", "HIGH"):
                    if camera and not mode and not quality:
                        continue
                    ao = ["PS_SSAO_QUALITY_" + quality] if quality else []
                    for count in range(5):
                        if cascade and not count and "PS_PROBE_GI" not in flags:
                            continue
                        yield [*flags, *ao, f"PS_SSS_COUNT={count}"]


@pytest.fixture(scope="module")
def variants(shared_pixels):
    return shared_pixels("indirect_light", policies(), INDIRECT_PASSES, BINDINGS, 375)


def test_all_policies_specialize_without_register_state_or_abi_sentinels(variants):
    for flags, source in variants.items():
        count = next(int(f[-1]) for f in flags if f.startswith("PS_SSS_COUNT="))
        ao = any(f.startswith("PS_SSAO_QUALITY_") for f in flags)
        rays = bool(flags & {"PS_ULTRA", "PS_SSGI"})
        cluster = "PS_REFLECTION" in flags or count > int("PS_CASCADE" in flags)
        assert "#if" not in source and "IndirectLight mainPS(" in source
        assert ("ScreenShadows shadows : SV_Target2" in source) == bool(count)
        assert "State." not in source and "3.402823" not in source
        assert f"#define PS_SSS_COUNT {count}" in source
        assert ("TraceScreenShadow(" in source) == bool(count)
        assert ("HorizonVisibility(" in source) == ao
        assert ("FindClusterByUv(" in source) == cluster
        assert ("ReadSurfaceProbes(" in source) == ("PS_REFLECTION" in flags)
        assert ("ProbeIrradiance(" in source) == ("PS_PROBE_GI" in flags)
        assert ("ReprojectGi(" in source) == rays
        assert ("HistoryResponse(" in source) == rays
        assert ("TraceScreenGi(" in source) == rays
        assert ("tSSGITemporal.GatherGreen(" in source) == ("PS_ULTRA" in flags)
        assert ("tSSR.Load(" in source) == ("PS_SSGI" in flags)
        if count:
            suffix = str(count) if count > 1 else ""
            assert f"typedef float{suffix} ScreenShadows;" in source
        if ao:
            steps = 2 if rays or "PS_SSAO_QUALITY_LOW" in flags else 3
            assert f"AO_STEPS = {steps};" in source


@pytest.mark.parametrize("features", [
    "0", "1", "4", "CASCADE 1", "CASCADE 3", "SSAO_QUALITY_LOW 0",
    "SSAO_QUALITY_MEDIUM 2", "REFLECTION 0", "REFLECTION PROBE_GI 0",
    "REFLECTION SSAO_QUALITY_HIGH CASCADE 1 ORTHO",
    "REFLECTION PROBE_GI SSAO_QUALITY_MEDIUM CASCADE 0 ORTHO",
    "REFLECTION PROBE_GI SSGI 0", "REFLECTION PROBE_GI ULTRA 0",
    "REFLECTION PROBE_GI SSAO_QUALITY_LOW SSGI 2 ORTHO",
    "REFLECTION PROBE_GI SSAO_QUALITY_HIGH CASCADE ULTRA 4",
])
def test_representative_programs_compile_with_matching_physical_layouts(variants, features):
    flags = {"PIXEL_SHADER"}
    for feature in features.split():
        if feature.isdigit():
            count = int(feature)
            flags.add(f"PS_SSS_COUNT={count}")
        else:
            flags.add(feature if feature == "ORTHO" else "PS_" + feature)
    source = variants[frozenset(flags)]
    code = D3DCompiler().compile(source, "mainPS", "ps_5_0")
    abi = ShaderReflector().abi(code, include_bindings=True)
    outputs = {0: 15, 1: 1}
    if count:
        outputs[2] = (1 << count) - 1
    assert {o["index"]: o["mask"] for o in abi["outputs"]} == outputs
    assert {a["semantic"]: (a["register"], a["mask"]) for a in abi["inputs"]} == {
        "SV_POSITION": (0, 15), "UV": (1, 3), "UNSCALED_UV": (1, 12),
    }
    execution = indirect_draw(list(flags)).execution(code)
    assert execution["fixture"].endswith("-ortho") == ("ORTHO" in flags)
    textures = {t.slot: t for t in texture_inputs(execution, 32, 32)}
    expected = {2}
    assert textures[2].size == (64, 64) and textures[2].mips == 2
    if count or "SSAO" in features or "PS_REFLECTION" in flags:
        expected.update({0, 3})
    if count or "SSAO" in features or flags & {"PS_ULTRA", "PS_SSGI"}:
        expected.update({1, 4})
        assert textures[1].size == (32, 32) and textures[1].mips == 3
    if "PS_REFLECTION" in flags:
        expected.update({5, 9})
    if "PS_PROBE_GI" in flags:
        expected.add(6)
        if "SSAO" in features:
            expected.add(7)
    if flags & {"PS_ULTRA", "PS_SSGI"}:
        expected.update({8, 10, 11, 12})
        size = (32, 32) if "PS_ULTRA" in flags else (16, 16)
        assert textures[8].size == textures[10].size == size
    assert textures.keys() == expected
    clustered = "PS_REFLECTION" in flags or count > int("PS_CASCADE" in flags)
    assert [b["slot"] for b in execution["structured_inputs"]] == ([21] if clustered else [])


def test_editing_one_shadow_does_not_affect_a_sibling_light(variants):
    compiler, graph = D3DCompiler(), ValueGraph()
    source = variants[frozenset({"PIXEL_SHADER", "PS_CASCADE", "PS_SSS_COUNT=4"})]

    def trace(body):
        code = compiler.compile(body, "mainPS", "ps_5_0")
        return graph.trace(compiler.to_assembly(code, hex_literals=True).decode()).outputs

    original = trace(source)
    edited = trace(source.replace("visibility[i] = ", "visibility[i] = (i == 3 ? 0.6 : 1.0) * "))
    assert {key for key, value in original.items() if edited[key] != value} == {"SV_TARGET2.w"}


def test_horizon_bounds_keep_two_branches_and_share_the_mip_grid(variants):
    # An early return emits separate selects after each guarded load. The
    # value graph is the same but hardware AO can round differently.
    flags = {"PIXEL_SHADER", "PS_SSAO_QUALITY_LOW", "PS_SSS_COUNT=0"}
    compiler = D3DCompiler()
    code = compiler.compile(variants[frozenset(flags)], "mainPS", "ps_5_0")
    ops = [line.strip().split()[0] for line in compiler.to_assembly(code).decode().splitlines()
           if line.strip()]
    # 4 directions x 2 steps x 2 sides, plus the outer material guard.
    assert ops.count("else") == 17
    assert ops.count("ushr") == 2  # HZB address and AO size


def test_horizon_products_follow_the_game_operand_order(variants):
    flags = frozenset({"PIXEL_SHADER", "PS_SSAO_QUALITY_LOW", "PS_SSS_COUNT=0"})
    code = D3DCompiler().compile(variants[flags], "mainPS", "ps_5_0")
    terms = Terms()
    execute(terms, decode(parse(code)), "fxc", {"o1.x": "visibility"})
    # C8226CAD251A2CEA has four directions with an alignment and two horizon bounds
    # each. Inlining the factor after the root reverses six products.
    bias = terms.word(0x1FBD1DF5)
    roots = {i for i, (op, args) in enumerate(terms.nodes) if op == "iadd" and bias in args}
    products = [args for op, args in terms.nodes if op == "mul" and roots.intersection(args)]
    assert [a in roots for a, _ in products] == [
        True, False, False, True, True, True, True, False, False, True, False, False,
    ]


@pytest.mark.parametrize("quality", ["PS_SSGI", "PS_ULTRA"])
def test_gi_hit_cache_keeps_the_rounded_history_coefficients(variants, quality):
    flags = frozenset({"PIXEL_SHADER", "PS_REFLECTION", "PS_PROBE_GI", quality,
                       "PS_SSAO_QUALITY_LOW", "PS_SSS_COUNT=0"})
    code = D3DCompiler().compile(variants[flags], "mainPS", "ps_5_0", release=True)
    terms = Terms()
    execute(terms, decode(parse(code)), "fxc", {"o1.x": "hitCache"})
    # Both 0x3D8F5C28 and its successor print as 0.070000 in D3DDisassemble.
    # The game subtracts the rounded endpoints, as in the AO upscaler.
    slope = terms.word(0x3E0F5C28)
    offsets = [args[2] for op, args in terms.nodes if op == "mad" and args[1] == slope]
    assert offsets == [terms.word(0x3D8F5C28)]


@pytest.mark.parametrize("quality", ["PS_SSGI", "PS_ULTRA"])
def test_gi_rays_negate_the_axis_and_keep_the_first_radius_unfused(variants, quality):
    flags = frozenset({"PIXEL_SHADER", "PS_REFLECTION", "PS_PROBE_GI", quality, "PS_SSS_COUNT=0"})
    code = D3DCompiler().compile(variants[flags], "mainPS", "ps_5_0", release=True)
    terms = Terms()
    execute(terms, decode(parse(code)), "fxc", {"o0.x": "bounce"})
    nodes = terms.nodes
    # 6499CBF6AC5FDE82 multiplies the first radius of each slice by 0.98.
    # Computing both radii as a float2 instead emits mad(..., 0.98, +0).
    scale = terms.word(0x3F7AE148)
    radii = {i for i, (op, args) in enumerate(nodes) if op == "mul" and scale in args}
    assert len(radii) == 4
    taps = [args for op, args in nodes if op.startswith("ld_") and op.endswith("_t8_0")]
    assert len(taps) == (16 if quality == "PS_ULTRA" else 17)  # Ultra gathers the center.

    def offset(texel):
        convert, (pixel,) = nodes[texel]
        product, operands = nodes[pixel]
        assert convert == "ftou" and product == "mul"
        # uv = mad(axis, radius, cursor) before conversion to texel coordinates.
        return next(nodes[i][1][:2] for i in operands if nodes[i][0] == "mad")

    for front, back in zip(taps[-16][:2], taps[-15][:2], strict=True):
        axis, radius = offset(front)
        reverse, other = offset(back)
        assert radius in radii and other == radius
        assert nodes[reverse] == ("fneg", (axis,))
