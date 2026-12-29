from shader_toolchain.compare import compare_bytecodes
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


def test_bytecode_comparison_detects_exact_and_abi_compatible_changes() -> None:
    compiler = D3DCompiler()
    reflector = ShaderReflector()
    first = compiler.compile(
        "float4 mainPS() : SV_Target { return 1; }", "mainPS", "ps_5_0"
    )
    second = compiler.compile(
        "float4 mainPS() : SV_Target { return 2; }", "mainPS", "ps_5_0"
    )

    exact, _, _ = compare_bytecodes(first, first, compiler, reflector)
    changed, _, _ = compare_bytecodes(first, second, compiler, reflector)

    assert exact["assembly_exact"]
    assert exact["abi_compatible"]
    assert not changed["assembly_exact"]
    assert changed["abi_compatible"]


def test_bytecode_comparison_detects_signature_change() -> None:
    compiler = D3DCompiler()
    reflector = ShaderReflector()
    first = compiler.compile(
        "float4 mainPS() : SV_Target0 { return 1; }", "mainPS", "ps_5_0"
    )
    second = compiler.compile(
        "float4 mainPS() : SV_Target1 { return 1; }", "mainPS", "ps_5_0"
    )

    changed, _, _ = compare_bytecodes(first, second, compiler, reflector)

    assert not changed["abi_compatible"]
    assert changed["abi_differences"] == ["outputs"]


def test_equal_output_math_does_not_authorize_repacked_interpolators() -> None:
    from shader_toolchain.dataflow import compare_traces

    compiler = D3DCompiler()
    reflector = ShaderReflector()
    first = "float4 a : TEXCOORD0, float4 b : TEXCOORD1"
    second = "float4 b : TEXCOORD1, float4 a : TEXCOORD0"
    source = f"float4 ps({first}) : SV_Target {{ return a + 2.0 * b; }}"
    left = compiler.compile(source, "ps", "ps_5_0")
    right = compiler.compile(source.replace(first, second), "ps", "ps_5_0")
    assert compare_traces(left, right, compiler).matches
    assert reflector.abi(left) == reflector.abi(right)
    comparison, _, _ = compare_bytecodes(left, right, compiler, reflector)
    assert comparison["abi_differences"] == ["inputs"]
    assert not comparison["abi_compatible"]


def test_runtime_layout_retains_declared_width_even_for_an_unused_pair() -> None:
    compiler = D3DCompiler()
    source = "float2 ps(float2 uv : TEXCOORD0) : SV_Target { return uv.xy; }"
    left = compiler.compile(source, "ps", "ps_5_0")
    right = compiler.compile(source.replace("float2 uv", "float4 uv"), "ps", "ps_5_0")
    assert ShaderReflector().runtime_differences(left, right) == ["inputs"]
