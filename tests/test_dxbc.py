import struct

import pytest

from shader_toolchain import dxbc
from shader_toolchain.compare import compare_bytecodes
from shader_toolchain.dataflow import compare_traces
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


def container(*words: int) -> bytes:
    program = struct.pack(f"<{len(words) + 2}I", 0x50, 2 + len(words), *words)
    return (
        b"DXBC" + bytes(16) + struct.pack("<4I", 1, 44 + len(program), 1, 36)
        + b"SHEX" + struct.pack("<I", len(program)) + program
    )


def test_dword_boundaries_and_custom_data():
    icb = (53 | (3 << 11), 6, 9, 0, 0, 7)
    ret = 62 | 1 << 24
    instructions = list(dxbc.parse(container(*icb, ret)).instructions())
    assert instructions == [dxbc.Instruction(2, icb), dxbc.Instruction(8, (ret,))]
    assert [item.opcode for item in instructions] == [53, 62]


@pytest.mark.parametrize("data", [
    b"DXBC", container(1), container(62 | (2 << 24)), container(53), container(53, 1),
    container(53, 40), container()[:-1], container().replace(b"SHEX", b"DXIL"),
    container()[:32] + bytes(4) + container()[36:],
])
def test_bad_structure_rejected(data):
    with pytest.raises(ValueError):
        list(dxbc.parse(data).instructions())


def test_interpolation_is_a_runtime_difference_even_when_the_values_match():
    c, r = D3DCompiler(), ShaderReflector()
    source = "float4 ps(float2 uv : TEXCOORD) : SV_Target { return uv.xyxy; }"
    a = c.compile(source, "ps", "ps_5_0")
    b = c.compile(source.replace("float2", "noperspective centroid float2"), "ps", "ps_5_0")
    assert compare_traces(a, b, c).matches
    assert r.abi(a, include_bindings=True) == r.abi(b, include_bindings=True)
    assert r.runtime_differences(a, b) == ["interpolation"]


def test_printed_decimal_equality_does_not_imply_binary_equality():
    c = D3DCompiler()
    a, b = [
        c.compile(f"float4 ps() : SV_Target {{ return asfloat({bits}u); }}", "ps", "ps_5_0")
        for bits in (0x3F800000, 0x3F800001)
    ]
    comparison, _, _ = compare_bytecodes(a, b, c, ShaderReflector())
    assert comparison["executable_exact"]
    assert comparison["assembly_exact"]
    assert not comparison["program_exact"]
    assert not comparison["dxbc_exact"]
    assert comparison["changed_chunks"] == ["SHEX"]
    assert all(dxbc.binary_comparison(a, a)[field] for field in (
        "program_exact", "chunks_exact", "dxbc_exact",
    ))


def test_reflection_names_can_change_without_changing_program_bytes():
    c = D3DCompiler()
    source = "cbuffer P { float4 color; }; float4 ps() : SV_Target { return color; }"
    a = c.compile(source, "ps", "ps_5_0")
    b = c.compile(source.replace("color", "tint"), "ps", "ps_5_0")
    result = dxbc.binary_comparison(a, b)
    assert result["program_exact"]
    assert not result["dxbc_exact"]
    assert result["changed_chunks"] == ["RDEF"]


@pytest.mark.parametrize("defines,flags", [([], 0x48900), (["VS_SKIP_OPTIMIZATION"], 0x40904)])
def test_release_compiler_flags_match_rdef(defines, flags):
    code = D3DCompiler().compile_variant(
        "float4 vs(float4 pos:POSITION):SV_Position { return pos; }",
        {"stage": "vertex", "entry_point": "vs", "defines": defines},
    )
    assert struct.unpack_from("<I", dxbc.parse(code).chunks["RDEF"], 20)[0] == flags
