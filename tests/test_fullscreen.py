from pathlib import Path

import pytest

from shader_toolchain.recipes.fullscreen import FullscreenPass, apply_fullscreen_recipe
from shader_toolchain.sbc import D3DCompiler


def test_reflected_draw_uses_bound_resources_and_comparison_samplers() -> None:
    code = D3DCompiler().compile("""
cbuffer Frame : register(b5) { float gain; }
SamplerComparisonState sShadowSamplerPoint : register(s13);
SamplerState LinearWrapWrap : register(s3);
Texture2DArray<float> shadow : register(t1);
Texture2D<float> unused : register(t2);
Texture3D<float> volume : register(t4);
StructuredBuffer<uint> indices : register(t7);

float mainPS(float2 uv : UV0) : SV_Target0 {
    float z = volume.SampleLevel(LinearWrapWrap, float3(uv, 0), 2);
    return gain * shadow.SampleCmpLevelZero(sShadowSamplerPoint, float3(uv, indices[0]), z);
}
""", "mainPS", "ps_5_0")
    draw = FullscreenPass(
        "test", {5: "projection"}, mips={"volume": 3}, structured={7: (16, "zero")},
        texture_sizes={"shadow": (32, 32)},
    )
    execution = draw.execution(code)
    assert execution["vertex_harness"] == "fullscreen_uv"
    assert execution["texture_slots"] == [1, 4]
    assert execution["texture_kinds"] == ["2darray", "3d"]
    assert execution["texture_mips"] == [1, 3]
    assert execution["texture_sizes"] == [[32, 32], [16, 12]]
    assert execution["smooth_texture_slots"] == [1, 4]
    assert execution["samplers"] == [
        {"slot": 3, "filter": "linear", "comparison": False},
        {"slot": 13, "filter": "point", "comparison": True},
    ]
    assert execution["constant_buffers"] == [{"slot": 5, "profile": "projection"}]
    assert execution["structured_inputs"] == [
        {"slot": 7, "elements": 16, "stride": 4, "profile": "zero"}
    ]


def test_fullscreen_draw_uses_both_stages_and_allows_viewport_override() -> None:
    compiler = D3DCompiler()
    vertex = compiler.compile("""
cbuffer Projection : register(b5) { float2 scale; }
cbuffer Frame : register(b12) { float aspect; }
float4 mainVS(uint id : SV_VertexID) : SV_Position {
    return float4(id * scale, aspect, 1);
}
""", "mainVS", "vs_5_0")
    pixel = compiler.compile("""
cbuffer Frame : register(b12) { float aspect; }
float mainPS() : SV_Target { return aspect; }
""", "mainPS", "ps_5_0")
    draw = FullscreenPass("test", {5: "projection", 12: "random"}, size=None)
    execution = draw.execution(pixel, vertex=vertex)
    assert "vertex_harness" not in execution
    assert "width" not in execution and "height" not in execution
    assert execution["constant_buffers"] == [
        {"slot": 5, "profile": "projection"}, {"slot": 12, "profile": "random"},
    ]


@pytest.mark.parametrize("stage", ["vertex", "compute", "pixel"])
def test_fullscreen_recipe_requires_a_matching_stage_and_features(tmp_path: Path, stage: str) -> None:
    draw = FullscreenPass("test", {})
    record = {
        "stage": stage, "entry_point": "mainPS", "source_name": "demo", "defines": [],
        "selector": "SM_SHADER_1234567890ABCDEF",
    }
    assert apply_fullscreen_recipe(tmp_path, [record], [], None, name="demo", draw=draw) is None
    assert not (tmp_path / "semantic").exists()
