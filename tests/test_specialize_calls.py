from __future__ import annotations

import pytest

from shader_toolchain.dataflow import compare_traces
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.slice_hlsl import slice_entry_point
from shader_toolchain.specialize_calls import SPECIALIZE_MARKER


def example(body: str) -> str:
    return f"""// SM_ENTRY_POINTS mainPS
{SPECIALIZE_MARKER}
// SM_BINDINGS_BEGIN
cbuffer Unused : register(b3) {{ float3 sun : packoffset(c0); }}
// SM_BINDINGS_END
{body.strip()}
"""


def test_dead_arguments_propagate_back_to_callers_and_bindings() -> None:
    source = example("""
float4 Tint(float3 normal, float2 uv, float3 view)
{
    return float4(uv, 0, 1);
}
float4 ReadMaterial(float3 normal, float2 uv, float3 view)
{
    return Tint(normal, uv, view);
}
float4 mainPS(float4 position : SV_Position, float2 uv : UV0) : SV_Target0
{
    float3 view = normalize(-position.xyz);
    return ReadMaterial(sun, uv, view);
}
""")
    simplified = slice_entry_point(source)
    assert "float4 Tint(float2 uv)" in simplified
    assert "float4 ReadMaterial(float2 uv)" in simplified
    assert "Tint(uv)" in simplified and "ReadMaterial(uv)" in simplified
    assert "view" not in simplified and "cbuffer" not in simplified
    assert "float4 position : SV_Position, float2 uv : UV0" in simplified
    compiler = D3DCompiler()
    a, b = [compiler.compile(code, "mainPS", "ps_5_0") for code in (source, simplified)]
    assert not ShaderReflector().runtime_differences(a, b)
    assert compare_traces(a, b, compiler).matches
    original = slice_entry_point(source.replace(SPECIALIZE_MARKER, ""))
    assert "Tint(normal, uv, view)" in original and "float3 view =" in original


def test_nested_calls_can_drop_first_middle_and_last_arguments_together() -> None:
    source = example("""
float Inner(float unused, float x) { return x; }
float Outer(float a, float b, float c, float d, float e) { return b + d; }
float mainPS(float4 p : SV_Position) : SV_Target {
    return Outer(p.x, Inner(1.0, max(p.z, p.w)), p.w, Inner(2.0, p.y), 4.0);
}
""")
    simplified = slice_entry_point(source)
    assert "float Outer(float b, float d)" in simplified
    assert "Outer(Inner(max(p.z, p.w)), Inner(p.y))" in simplified
    assert D3DCompiler().compile(simplified, "mainPS", "ps_5_0")


@pytest.mark.parametrize("expr", ["counter++", "increment(counter)", "data[counter++]", "counter = 7"])
def test_any_potential_side_effect_retains_that_argument_at_all_sites(expr: str) -> None:
    source = example(f"""
float Light(float x, float y, float z) {{ return y; }}
float mainPS() : SV_Target {{
    return Light(0, 1, 0) + Light({expr}, 2, 0);
}}
""")
    simplified = slice_entry_point(source)
    assert "float Light(float x, float y)" in simplified
    assert f"Light(0, 1) + Light({expr}, 2)" in simplified


def test_overloads_output_parameters_defaults_and_control_flow_survive() -> None:
    source = example("""
float Keep(float x) { return 1; }
float Keep(float2 x) { return 2; }
float Value(float x = 1) { return 2; }
void Pass(inout float x, float y) {}
float mainPS(float4 p : SV_Position) : SV_Target {
    float x = 1;
    Pass(x, 0);
    if (p.z > 0)
        float dead = 1;
    return Keep(p.x) + Keep(p.yz) + Value();
}
""")
    simplified = slice_entry_point(source)
    assert "Keep(float x)" in simplified and "Keep(float2 x)" in simplified
    assert "Value(float x = 1)" in simplified
    assert "Pass(inout float x)" in simplified and "Pass(x);" in simplified
    assert "if (p.z > 0)\n        float dead = 1;" in simplified


def test_no_argument_rewrite_across_comments_or_non_function_references() -> None:
    source = example("""
float Gain(float x) { return 1; }
float Amplify(float x) { return 2; }
float mainPS(float4 p : SV_Position) : SV_Target {
    return Gain( // keep this comment
        p.x) + Amplify(1) + object.Amplify(p.y);
}
""")
    simplified = slice_entry_point(source)
    assert "Gain(float x)" in simplified and "// keep this comment" in simplified
    assert "Amplify(float x)" in simplified and "Amplify(1)" in simplified


def test_unread_arithmetic_disappears_but_unknown_calls_and_other_writes_remain():
    source = example("""
struct Inputs { float3 normal; float4 pos : SV_Position; };
float mainPS(Inputs v) : SV_Target {
    float3 rest = mad(v.normal, 2.0, -1.0);
    float3 normal = normalize(mul(float3x3(1,2,3,4,5,6,7,8,9), rest));
    bool flag = (id & 0x00400000u) != 0;
    float x = 1, y;
    float a = helper(y);
    float b = values[id++];
    float c = (y = 7);
    float d = texture.Load(0).x;
    return v.normal.x;
}
""")
    simplified = slice_entry_point(source)
    assert "rest" not in simplified and "normalize" not in simplified and "flag" not in simplified
    for expr in ("float x = 1, y", "helper(y)", "values[id++]", "y = 7", "texture.Load"):
        assert expr in simplified


def test_overridden_math_intrinsics_are_not_assumed_pure():
    source = example("""
float normalize(inout float x) { x += 1; return x; }
float mainPS() : SV_Target {
    float y = 0;
    float a = normalize(y);
    return y;
}
""")
    assert "float a = normalize(y);" in slice_entry_point(source)
