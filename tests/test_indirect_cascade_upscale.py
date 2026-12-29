"""Exercise every observed upscale policy using small synthetic shader bindings."""

import pytest

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.hlsl import FEATURE_MARKER, load_semantic_variants, render_factored_module
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.fullscreen import selector_wrappers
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
SamplerState LinearClampClamp_s : register(s6);
SamplerComparisonState sShadowSamplerLinear_s : register(s12);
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
def variants(tmp_path_factory: pytest.TempPathFactory):
    staging = tmp_path_factory.mktemp("upscale")
    root = staging / "semantic"
    module = root / "example.hlsl"
    definitions = {f"SM_SHADER_{i:016X}": flags for i, flags in enumerate(policies())}
    assert len(definitions) == 163
    assert len({tuple(flags) for flags in definitions.values()}) == 163
    header = [FEATURE_MARKER, "// SM_ENTRY_POINTS mainPS", '#include "include/inputs.hlsl"']
    header.extend(f'#include "include/{name}.hlsl"' for name in UPSCALE_PASSES)
    wrappers = selector_wrappers(
        staging, "example", definitions, header, asset("indirect_cascade_upscale_pixel.hlsl")
    )
    (root / "include/inputs.hlsl").write_text(BINDINGS)
    for name in UPSCALE_PASSES:
        (root / f"include/{name}.hlsl").write_text(asset(name + ".hlsl"))
    module.write_text(render_factored_module("example", [
        {"selector": key, "stage": "pixel", "entry_point": "mainPS", "defines": flags,
         "hlsl": wrappers[key]} for key, flags in definitions.items()
    ]))
    for key in definitions:
        path = root / f"include/example/{key}.hlsl"
        assert path.stat().st_size < 5000
        assert "#if" not in path.read_text()
    sources = load_semantic_variants(module, root, definitions)
    return {frozenset(flags): sources[key] for key, flags in definitions.items()}


def test_cross_filter_and_shadow_policies(variants):
    for flags, source in variants.items():
        assert "State." not in source and "SM_SELECT" not in source
        assert "#if" not in source and "void mainPS(" in source
        filtered = bool(flags & {"PS_AO", "PS_SSS", "PS_INDIRECT"})
        cascade = "PS_CASCADE" in flags
        history = filtered or cascade and "PS_DISABLE_CASCADE_TEMPORAL" not in flags
        assert ("ResolveHistory(" in source) == history
        assert ("FilterCross(" in source) == filtered
        assert ("PreviousSubsurface(" in source) == ("PS_SSS" in flags)
        assert ("ResolveIndirect(" in source) == ("PS_INDIRECT" in flags)
        assert ("VisibilityWeight(" in source) == (
            "PS_DISABLE_CASCADE_TEMPORAL" not in flags and (cascade or "PS_AO" in flags)
        )
        assert ("cb_vViewTranslate, -depth" in source) == ("ORTHO" in flags)
        assert ("FilterShadowSeven(" in source) == (cascade and "PS_SHADER_QUALITY_LOW" in flags)
        assert ("FilterShadowQuads(" in source) == (cascade and "PS_SHADER_QUALITY_LOW" not in flags)
        if filtered:
            assert source.count("AccumulateTap(") == 6  # declaration and five taps
            assert "tAoDepth.Gather" in source
            assert "cb_settings.vInvScale" in source
        if cascade and "PS_SSS" in flags:
            assert "min(light.cascade, light.sss.x)" in source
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


def test_reordering_subsurface_history_preserves_indirect_color_and_ao(variants):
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
