from pathlib import Path

import pytest

from shader_toolchain.recipes.compute import ComputePass, apply_compute_recipe
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


MIXED = """
cbuffer Camera : register(b5) { float gain; }
StructuredBuffer<float3> colors : register(t1);
Texture2D<float> depth : register(t2);
RWTexture2D<float> depthOut : register(u0);
RWTexture2D<float2> slope : register(u1);
RWTexture2D<float4> paint : register(u2);
struct Entry { uint id; float3 color; };
RWStructuredBuffer<Entry> records : register(u7);
[numthreads(8, 4, 1)]
void mainCS(uint3 thread : SV_DispatchThreadID)
{
    float value = depth.Load(int3(thread.xy, 0)) * gain;
    float3 color = colors[thread.x];
    depthOut[thread.xy] = value;
    slope[thread.xy] = color.xy;
    paint[thread.xy] = float4(color, value);
    records[thread.y * 16 + thread.x].color = color;
}
"""


def reflected(source: str) -> dict:
    bytecode = D3DCompiler().compile(source, "mainCS", "cs_5_0")
    return ShaderReflector().abi(bytecode, include_bindings=True)


def test_reflection_drives_compute_launch_and_mixed_readback_layout():
    dispatch = ComputePass(
        size=(32, 24), groups=(2, 3), constants={5: "projection", 9: "hdr"},
        inputs={1: (16, "random")}, outputs={7: (192, "zero")},
    )
    setup = dispatch.execution(reflected(MIXED))
    assert setup["thread_group"] == [8, 4, 1]
    assert (setup["dispatch_width"], setup["dispatch_height"]) == (16, 12)
    assert (setup["width"], setup["height"]) == (32, 24)
    assert setup["constant_buffers"] == [{"slot": 5, "profile": "projection"}]
    assert setup["texture_slots"] == [2]
    assert setup["texture_outputs"] and setup["output_target_components"] == [1, 2, 4]
    assert setup["structured_inputs"] == [
        {"slot": 1, "elements": 16, "stride": 12, "profile": "random"}
    ]
    assert setup["structured_outputs"] == [
        {"slot": 7, "elements": 192, "stride": 16, "profile": "zero"}
    ]


def test_compute_resources_cannot_silently_change_output_slot_or_type():
    setup = ComputePass(constants={5: "projection"}, inputs={1: (16, "random")})
    with pytest.raises(ValueError, match="consecutive slots"):
        setup.execution(reflected(MIXED.replace("register(u1)", "register(u3)")))
    with pytest.raises(ValueError, match="unsupported resource"):
        setup.execution(reflected(MIXED.replace("RWTexture2D<float>", "RWTexture2D<uint>")))


def test_compute_recipe_recognizes_a_new_grid_and_checks_the_actual_memory_effects(
    tmp_path: Path, monkeypatch,
):
    shader = {
        "selector": "SM_SHADER_1234567890ABCDEF", "stage": "compute", "entry_point": "mainCS",
        "source_name": "example", "bundle_index": 0, "defines": ["COMPUTE_SHADER", "SIZE=16"],
    }
    source = """
RWStructuredBuffer<uint> mask : register(u2);
[numthreads(SIZE, 1, 1)]
void mainCS(uint3 id : SV_DispatchThreadID) {
    mask[id.x] = 1u << (id.x & 31u);
}
"""
    compiler = D3DCompiler()
    original = compiler.compile("#define SIZE 16\n" + source, "mainCS", "cs_5_0")
    monkeypatch.setattr("shader_toolchain.recipes.compute.asset", lambda _: source)
    result = apply_compute_recipe(
        tmp_path, [shader], [original], compiler, name="example",
        dispatch=ComputePass(groups=(3, 1), outputs={2: (48, "zero")}),
    )
    assert result and result["shader_count"] == 1
    assert shader["semantic_traced_outputs"] == 2
    assert shader["semantic_module_kind"] == "shared"
    setup = shader["semantic_execution"]
    assert setup["dispatch_width"] == setup["width"] == 48
    assert not setup["texture_outputs"] and not setup["texture_slots"]
    assert setup["structured_outputs"][0]["slot"] == 2
    source = source.replace("mask[id.x]", "mask[id.y]")
    with pytest.raises(RuntimeError, match="changed output traces: u2"):
        apply_compute_recipe(
            tmp_path, [shader], [original], compiler, name="example",
            dispatch=ComputePass(groups=(3, 1), outputs={2: (48, "zero")}),
        )
