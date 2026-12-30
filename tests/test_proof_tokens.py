from dataclasses import replace
import struct

import pytest

from shader_toolchain.dxbc import parse
from shader_toolchain.proof.tokens import Unsupported, decode
from shader_toolchain.sbc import D3DCompiler


def pixel(source):
    return parse(D3DCompiler().compile(source, "ps", "ps_5_0"))


def test_decode_swizzles_modifiers_and_immediates():
    p = decode(pixel(
        "float4 ps(float4 v:TEXCOORD0): SV_Target {"
        "return -abs(v.ywzx) + float4(1,2,3,4); }"
    ))
    op = next(i for i in p.body if i.name == "add")
    dst, src, num = op.args
    assert dst.slot == "o0" and dst.lanes == (0, 1, 2, 3) and dst.mask
    assert src.slot == "v0" and src.lanes == (1, 3, 2, 0) and src.modifier == 3
    assert num.bits == (0x3F800000, 0x40000000, 0x40400000, 0x40800000)


def test_decode_relative_index_and_sampling_modes():
    p = decode(pixel(
        "cbuffer P: register(b3) {float4 reserved0[2]; float4 table[10];};"
        "Texture2D tex : register(t4); SamplerState smp : register(s1);"
        "float4 ps(float2 uv:TEXCOORD0, nointerpolation uint j:TEXCOORD1):SV_Target {"
        "return tex.SampleLevel(smp, uv, 2, int2(-1, 2)) + table[j]; }"
    ))
    assert p.dimensions == {"t4": 3}
    sample = next(o for o in p.body if o.name == "sample_l")
    assert [a.slot for a in sample.args[2:4]] == ["t4", "s1"]
    assert {e & 63 for e in sample.extensions} == {1, 2, 3}
    cb = next(a for o in p.body for a in o.args if a.bank == "cb")
    assert cb.indices == (3, 2)
    assert cb.relative.bank == "r"
    assert len(cb.relative.lanes) == 1


def test_decode_rejects_unknown_instructions_even_after_return():
    data = pixel("float4 ps():SV_Target { return 1; }")
    bad = bytearray(data.program)
    bad.extend(struct.pack("<I", (1 << 24) | 2047))
    struct.pack_into("<I", bad, 4, len(bad) // 4)
    bad = replace(data, chunks={**data.chunks, data.program_tag: bytes(bad)})
    with pytest.raises(Unsupported, match="opcode 2047"):
        decode(bad)
