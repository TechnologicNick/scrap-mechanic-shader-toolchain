import pytest

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.hlsl import FEATURE_MARKER, render_shared_module, semantic_module_variants
from shader_toolchain.recipes.common import asset, replace_cbuffer_with_include
from shader_toolchain.recipes.ssgi_cascade import CASCADE
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


def test_cascade_asset_exposes_typed_quad_and_contribution_helpers() -> None:
    source = asset("ssgi_cascade_primitives.hlsl")
    assert "struct CascadeQuad" in source
    assert "struct CascadeContribution" in source
    assert "struct CascadeFilterContext" in source
    assert "CascadeQuad DecodeCascadeQuad" in source
    assert "CascadeContribution ResolveCascadeContribution" in source
    assert "CascadeContribution GatherCascadeNeighborhood" in source
    assert "void AccumulateCascadeContribution" in source
    assert "CascadeAccumulator FilterCascadePerimeter" in source
    assert source.count("// SM_COVERAGE_CANARY: cascade_perimeter") == 1
    assert source.count("// SM_COVERAGE_CANARY: cascade_contribution") == 1


def test_recovered_cbuffer_is_replaced_by_a_readable_include() -> None:
    source = """cbuffer Example : register(b5)
{
  struct { float value; } nested;
}

float ReadValue() { return nested.value; }
"""

    lifted = replace_cbuffer_with_include(source, "Example", "example_abi.hlsl")

    assert lifted.startswith('#include "include/example_abi.hlsl"\n\n')
    assert "cbuffer Example" not in lifted
    assert "float ReadValue()" in lifted


BINDINGS = """
// SM_ENTRY_POINTS mainPS
// SM_BINDINGS_BEGIN
cbuffer CB_PROJECTION : register(b5)
{
    float4 cb_vNearFarViewCorner : packoffset(c49);
    float2 cb_vContainerPixelSize : packoffset(c51.z);
    float2 cb_vRenderScale : packoffset(c53);
    float2 cb_vUvLimitMipDown : packoffset(c55);
}
cbuffer Level : register(b0) { uint cb_uLevel : packoffset(c0); }
cbuffer Hdr : register(b9) { struct { float fMaxDepth; } cb_hdr : packoffset(c5); }
Texture2D<float2> tSsgi : register(t0);
Texture2D<float2> tNormal : register(t1);
Texture2D<float> tHzb : register(t2);
Texture2D<float2> tSsgiUp : register(t3);
SamplerState PointClampClamp_s : register(s1);
SamplerState LinearClampClamp_s : register(s6);
// SM_BINDINGS_END
"""


def cascade_source(*flags: str) -> str:
    module = render_shared_module("ssgi_cascade", "\n".join((
        FEATURE_MARKER, BINDINGS, asset("ssgi_codec.hlsl"), asset("ssgi_cascade_primitives.hlsl"),
        asset("ssgi_cascade_pixel.hlsl"),
    )))
    return semantic_module_variants(module, {"test": ["PIXEL_SHADER", *flags]})["test"]


@pytest.mark.parametrize(("flags", "textures", "name"), [
    (["PS_DOWN_RES", "PS_FIRST"], {0, 1}, "downsample"),
    (["PS_DOWN_RES"], {0}, "downsample"),
    (["PS_FINAL"], {0, 1, 2}, "final_resolve"),
    ([], {0, 3}, "parent_upscale"),
])
def test_cascade_stages_compile_and_retain_the_correct_filter_inputs(
    flags: list[str], textures: set[int], name: str
) -> None:
    source = cascade_source(*flags)
    assert source.count("float2 mainPS(") == 1
    assert "State" not in source.replace("SamplerState", "")
    assert "// SM_COVERAGE_CANARY: " + name in source
    assert ("ComputeCascadeRangeScale" in source) == (not flags)
    assert ("DecodeCascadeNormal" in source) == (1 in textures)
    assert ("cb_uLevel" in source) == (textures == {0})

    compiler = D3DCompiler()
    code = compiler.compile(source, "mainPS", "ps_5_0")
    abi = ShaderReflector().abi(code, include_bindings=True)
    inputs = {i["semantic"]: (i["register"], i["mask"]) for i in abi["inputs"]}
    assert inputs["UV"] == (1, 3) and inputs["UNSCALED_UV"] == (1, 12)
    assert [o["mask"] for o in abi["outputs"]] == [3]
    profile = CASCADE.execution(code)
    assert set(profile["texture_slots"]) == textures
    assert (3 in profile["texture_mips"]) == ("PS_FINAL" in flags)
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    assert set(trace.outputs) == {"SV_TARGET0.x", "SV_TARGET0.y"}
    gathers = [node for node in graph.values if node.operation.startswith("gather4:")]
    # Eight neighbors with separate color and depth gathers, plus the center.
    assert len(gathers) == (17 if "PS_FINAL" in flags else 18)


def test_center_gather_accumulation_order_affects_the_color_trace_only() -> None:
    source = cascade_source("PS_DOWN_RES", "PS_FIRST")
    compiler = D3DCompiler()
    graph = ValueGraph()

    def trace(text):
        code = compiler.compile(text, "mainPS", "ps_5_0")
        return graph.trace(compiler.to_assembly(code, hex_literals=True).decode()).outputs

    correct = trace(source)
    swapped = trace(source.replace("encoded.wzxy", "encoded.wzyx"))
    assert correct["SV_TARGET0.x"] != swapped["SV_TARGET0.x"]
    assert correct["SV_TARGET0.y"] == swapped["SV_TARGET0.y"]
