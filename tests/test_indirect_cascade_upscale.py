"""Exercise every observed upscale policy using small synthetic shader bindings."""

import pytest

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.dxbc import parse
from shader_toolchain.proof.control import execute
from shader_toolchain.proof.terms import Terms
from shader_toolchain.proof.tokens import decode
from shader_toolchain.recipes.indirect_cascade_upscale import UPSCALE_PASSES
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler

BINDINGS = """// SM_BINDINGS_BEGIN
cbuffer CB_SETTINGS : register(b0)
{
    struct { float2 vInvScale; float2 vUvLimit; uint4 vuSSSwaps; } cb_settings : packoffset(c0);
}
cbuffer CB_PROJECTION : register(b5)
{
    float4x4 cb_xViewToProjection : packoffset(c0);
    float4x4 viewToWorld : packoffset(c12);
    float4x4 cb_xPrevViewToWorld : packoffset(c40);
    float4x4 cb_xPrevWorldToViewProjection : packoffset(c44);
    float4 cb_vNearFarViewCorner : packoffset(c49);
    float2 cb_vViewTranslate : packoffset(c50);
    float2 cb_vInverseCameraRange : packoffset(c50.z);
    uint2 cb_vuViewportSize : packoffset(c51);
    float2 cb_vContainerPixelSize : packoffset(c51.z);
    float2 cb_vRenderScale : packoffset(c53);
    float2 cb_vPrevUvLimit : packoffset(c55.z);
    float2 cb_vPrevRenderScale : packoffset(c56);
    float2 cb_vTargetSize : packoffset(c57);
    float cb_f720To4K : packoffset(c59.w);
    float cb_fRenderScaleStability : packoffset(c61);
}
cbuffer CB_PERFRAME : register(b12)
{
    float3 cb_vDirectionalLightDirectionView : packoffset(c1);
    uint cb_uFrameCount : packoffset(c2.w);
    float cb_fFrameRateScale : packoffset(c8.z);
    float2 cb_vCascadeSize : packoffset(c14);
    float2 cb_vCascadePixelSize : packoffset(c14.z);
    float4x4 cb_arrCascades[4] : packoffset(c15);
    float4 cb_vCascadeSplits : packoffset(c43);
}
SamplerState LinearClampClamp : register(s6);
SamplerComparisonState sShadowSamplerLinear : register(s12);
Texture2D<float4> tIndirect_Ao : register(t0);
Texture2D<float2> tTemporalAo : register(t1);
Texture2D<float> tHzb : register(t2);
Texture2DArray<float4> taCascades : register(t4);
Texture2D<float2> tNormal : register(t5);
Texture2D<float3> tTemporalIndirect : register(t6);
Texture2D<float> tAoDepth : register(t7);
Texture2D<float4> tMaterial : register(t8);
Texture2D<float> tVolatile : register(t9);
Texture2D<float4> tSSS : register(t10);
Texture2D<float4> tTemporalSSS : register(t11);
Texture2D<float> tDepth : register(t12);
// SM_BINDINGS_END
"""


def policies():
    yield ["PIXEL_SHADER", "PS_SHADER_QUALITY_LOW"]
    for camera in ([], ["ORTHO"]):
        for payload in ("AO", "AO INDIRECT", "AO SSS", "AO INDIRECT SSS", "INDIRECT",
                        "INDIRECT SSS", "SSS", ""):
            flags = [*camera, "PIXEL_SHADER", *("PS_" + p for p in payload.split())]
            if payload:
                yield [*flags, "PS_SHADER_QUALITY_LOW"]
                if "AO" in payload:
                    yield [*flags, "PS_SHADER_QUALITY_HIGH"]
            if payload == "AO INDIRECT":
                continue
            for depth in ([], ["PS_CASCADE_FROM_DEPTH"]):
                for quality in ("LOW", "MEDIUM", "HIGH"):
                    cascade = [*flags, "PS_CASCADE", *depth, "PS_SHADER_QUALITY_" + quality]
                    yield cascade
                    if quality != "HIGH":
                        yield [*cascade, "PS_DISABLE_CASCADE_TEMPORAL"]


@pytest.fixture(scope="module")
def variants(shared_pixels):
    return shared_pixels(
        "indirect_cascade_upscale", policies(), UPSCALE_PASSES, BINDINGS, 163,
    )


def test_cross_filter_and_shadow_policies(variants):
    for flags, source in variants.items():
        assert "State." not in source and "SM_SELECT" not in source
        assert "#if" not in source and "UpscaleTargets mainPS(" in source
        filtered = bool(flags & {"PS_AO", "PS_SSS", "PS_INDIRECT"})
        cascade = "PS_CASCADE" in flags
        history = filtered or cascade and "PS_DISABLE_CASCADE_TEMPORAL" not in flags
        assert ("ReadUpscaleHistory(" in source) == history
        assert ("FilterCross(" in source) == filtered
        assert ("PreviousScreenShadows(" in source) == ("PS_SSS" in flags)
        assert ("ResolveIndirect(" in source) == ("PS_INDIRECT" in flags)
        assert ("VisibilityWeight(" in source) == (
            "PS_DISABLE_CASCADE_TEMPORAL" not in flags and (cascade or "PS_AO" in flags)
        )
        assert ("position.xy += cb_vViewTranslate" in source) == ("ORTHO" in flags)
        assert ("FilterShadowSeven(" in source) == (cascade and "PS_SHADER_QUALITY_LOW" in flags)
        assert ("FilterShadowQuads(" in source) == (cascade and "PS_SHADER_QUALITY_LOW" not in flags)
        if filtered:
            assert source.count("ReadDepthTap(") == 2  # declaration and one loop body
            assert "[unroll] for (uint i = 0; i < 5; ++i)" in source
            assert "int2 pixel = center + offsets[i] * filter.radius;" in source
            assert "tAoDepth.Gather" in source
            assert "cb_settings.vInvScale" in source
        if cascade and "PS_SSS" in flags:
            assert "min(light.shadows.x, light.cascade)" in source
            assert ("light.indirectAo.w -=" in source) == ("PS_AO" in flags)


def test_all_policies_compile_with_expected_bindings_and_sparse_targets(variants):
    compiler, reflector = D3DCompiler(), ShaderReflector()
    for flags, source in variants.items():
        code = compiler.compile(source, "mainPS", "ps_5_0")
        abi = reflector.abi(code, include_bindings=True)
        outputs = {}
        textures = {2}
        if "PS_AO" in flags:
            textures.update({0, 1, 7, 8, 9})
            outputs[0] = 3
        if "PS_INDIRECT" in flags:
            textures.update({0, 6, 7, 8, 9})
            outputs[1] = 7
        if "PS_SSS" in flags:
            textures.update({7, 8, 9, 10, 11})
            outputs[2] = 15
        if "PS_CASCADE" in flags:
            textures.update({4, 5})
            outputs[0] = 3
            if "PS_CASCADE_FROM_DEPTH" in flags:
                textures.add(12)
            if "PS_DISABLE_CASCADE_TEMPORAL" not in flags or "PS_INDIRECT" in flags:
                textures.update({1, 9})
        assert {o["index"]: o["mask"] for o in abi["outputs"]} == outputs, flags
        assert {t["bind_point"] for t in abi["resources"] if t["type"] == 2} == textures, flags
        assert {a["semantic"]: (a["register"], a["mask"]) for a in abi["inputs"]} == {
            "SV_POSITION": (0, 15), "UV": (1, 3), "UNSCALED_UV": (1, 12),
        }


def test_reordering_screen_shadow_history_preserves_indirect_color_and_ao(variants):
    flags = {"PIXEL_SHADER", "PS_CASCADE", "PS_CASCADE_FROM_DEPTH", "PS_AO", "PS_INDIRECT",
             "PS_SSS", "PS_SHADER_QUALITY_HIGH"}
    compiler, graph = D3DCompiler(), ValueGraph()

    def trace(source: str):
        code = compiler.compile(source, "mainPS", "ps_5_0")
        return graph.trace(compiler.to_assembly(code, hex_literals=True).decode()).outputs

    source = variants[frozenset(flags)]
    original = trace(source)
    edited = trace(source.replace("history[channels.y]", "history[channels.z]"))
    assert {lane for lane in original if original[lane] != edited[lane]} == {"SV_TARGET2.y"}


@pytest.fixture(scope="module")
def cross_terms(variants):
    # AEDE88DF42CB8FB5 combines the cross with all three history textures.
    flags = frozenset({"PIXEL_SHADER", "PS_AO", "PS_CASCADE", "PS_INDIRECT",
                       "PS_SHADER_QUALITY_LOW", "PS_SSS"})
    code = D3DCompiler().compile(variants[flags], "mainPS", "ps_5_0", release=True)
    terms = Terms()
    execute(terms, decode(parse(code)), "fxc", {"o0.x": "ao"})
    return terms


def test_history_coefficients_are_differences_of_rounded_values(cross_terms):
    # FXC folds 0.96 - 0.82 and 0.82 - 0.75 one ULP higher when written
    # as literal expressions. Both differences feed the same AO instruction.
    slope = cross_terms.word(0x3E0F5C28)
    intercept = cross_terms.word(0x3D8F5C28)
    additions = [args[2] for op, args in cross_terms.nodes if op == "mad" and args[1] == slope]
    assert additions == [intercept, cross_terms.word(0)]


def test_unrolled_cross_gathers_four_neighbors_and_the_center_in_order(cross_terms):
    nodes = cross_terms.nodes
    gathers = [args for op, args in nodes if op.startswith("gather4_") and op.endswith("_t7_0")]
    assert len(gathers) == 5

    def coordinate(uv):
        scale, (normalized, _, _) = nodes[uv]
        divide, (pixel, _) = nodes[normalized]
        convert, (address,) = nodes[pixel]
        assert (scale, divide, convert) == ("mad", "div", "itof")
        return address

    center = tuple(map(coordinate, gathers[2]))
    radii = set()
    for tap, (x, y) in zip(gathers, [(0, -1), (-1, 0), (0, 0), (1, 0), (0, 1)], strict=True):
        if x == y == 0:
            continue
        for uv, delta, origin in zip(tap, (x, y), center, strict=True):
            op, (offset, radius, base) = nodes[coordinate(uv)]
            assert (op, offset, base) == ("imad", cross_terms.word(delta & 0xFFFFFFFF), origin)
            radii.add(radius)
    assert len(radii) == 1
