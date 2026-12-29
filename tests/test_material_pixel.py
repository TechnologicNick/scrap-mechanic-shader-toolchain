from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.features import specialize_features
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.material import PIXEL_PASSES
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


def material_pixel(*flags: str) -> bytes:
    source = """
cbuffer Frame : register(b12) { float cb_fMipBias; }
Texture2D<float4> tDif : register(t0);
Texture2D<float4> tAsg : register(t1);
SamplerState PointWrapWrap_s : register(s1);
SamplerState LinearWrapWrap_s : register(s2);
"""
    for name in ("material_varyings", *PIXEL_PASSES):
        source += asset(name + ".hlsl") + "\n"
    body = specialize_features(source, {"test": ["PIXEL_SHADER", *flags]})["test"]
    return D3DCompiler().compile(body, "commonPS", "ps_5_0")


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
