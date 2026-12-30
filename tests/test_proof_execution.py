from dataclasses import replace

import pytest

from shader_toolchain.dxbc import parse
from shader_toolchain.proof.control import execute
from shader_toolchain.proof.terms import Terms, output_lanes
from shader_toolchain.proof.tokens import Unsupported, decode
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


def lift(src, target="ps_5_0"):
    code = D3DCompiler().compile(src, "main", target)
    program = decode(parse(code))
    lanes = output_lanes(ShaderReflector().abi(code, include_bindings=True)["outputs"])
    t = Terms()
    return t, execute(t, program, "a", lanes), program, lanes


def test_ordered_scalar_operands_and_sparse_outputs():
    t, trace, _, lanes = lift(
        "float2 main(float4 v:TEXCOORD0): SV_Target1 {return v.wy/v.zx;}"
    )
    assert lanes == {"o1.x": "SV_TARGET1.x", "o1.y": "SV_TARGET1.y"}
    for lane, pair in zip("xy", ("wz", "yx"), strict=True):
        name, args = t.nodes[trace.outputs["o1." + lane]]
        assert name == "div"
        assert [t.nodes[a][0] for a in args] == ["$input_v0." + c for c in pair]


def test_two_executions_cannot_share_uninitialized_temporaries():
    t, _, program, lanes = lift("float main():SV_Target {return 1;}")
    program.body = [program.body[-1]]
    a, b = [execute(t, program, side, lanes) for side in "ab"]
    assert a.outputs["o0.x"] != b.outputs["o0.x"]


def test_loop_summary_records_arbitrary_iteration_and_exit():
    t, trace, _, _ = lift(
        "uint main(nointerpolation uint n:TEXCOORD0): SV_Target {"
        "uint x=1; [loop] for(uint i=0;i<n;++i) x=3*x+i; return x;}"
    )
    assert trace.loops == 1
    assert [event.kind for event in trace.events] == ["enter", "break", "repeat"]
    state = trace.outputs["o0.x"]
    assert t.nodes[state][0].startswith("$phi_")
    carry = trace.carries[state]
    assert carry.initial == t.word(1)
    assert state in t.nodes[carry.update][1]


def test_record_branch_masks_and_discard_even_when_return_is_constant():
    t, trace, _, _ = lift(
        "float main(float2 v:TEXCOORD0):SV_Target {if (v.x < v.y) discard; return 1;}"
    )
    assert trace.events[0].kind == "discard"
    assert trace.events[0].args[0] != t.ones
    assert trace.outputs["o0.x"] == t.word(0x3F800000)


def test_sampling_operands_and_quad_effect_are_explicit():
    _, trace, program, lanes = lift(
        "Texture2D tex : register(t4); SamplerState s : register(s1);"
        "float4 main(float2 uv:TEXCOORD):SV_Target {return tex.Sample(s,uv);}"
    )
    quad, = trace.quads.values()
    assert "t4" in quad.kind and "s1" in quad.kind
    assert len(quad.args) == 2
    # A missing destination and a source modifier are different cases.
    op = next(o for o in program.body if o.name == "sample")
    program.body[program.body.index(op)] = replace(
        op, args=(replace(op.args[0], modifier=1), *op.args[1:])
    )
    with pytest.raises(Unsupported, match="destination"):
        execute(Terms(), program, "b", lanes)


def test_shared_loads_stores_and_barriers_are_ordered():
    _, trace, _, _ = lift(
        "groupshared uint mem[8]; RWStructuredBuffer<uint> dst : register(u2);"
        "[numthreads(8,1,1)] void main(uint i:SV_GroupIndex) {"
        "mem[i]=i; GroupMemoryBarrierWithGroupSync(); dst[i]=mem[7-i];}",
        "cs_5_0",
    )
    assert [(e.kind.split('_')[0], e.slot) for e in trace.events] == [
        ("store", "g0"), ("sync", ""), ("ld", "g0"), ("store", "u2")
    ]
