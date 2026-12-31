import hashlib
import os
import struct
from pathlib import Path

import pytest

from shader_toolchain import dxbc, operand_order
from shader_toolchain.build import _ordered_shader, build_cache
from shader_toolchain.proof import order
from shader_toolchain.proof.solver import verify_bytecodes
from shader_toolchain.proof.tokens import Unsupported, decode
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler


needs_writer = pytest.mark.skipif(
    not os.environ.get("SM_VKD3D_SHADER") and not Path("build/vkd3d/libvkd3d-shader-1.dll").exists(),
    reason="optional vkd3d-shader library unavailable",
)


def pixel(expression, kind="float"):
    return D3DCompiler().compile(
        f"{kind} main(float4 v:TEXCOORD0,float4 w:TEXCOORD1):SV_Target {{ return {expression}; }}",
        "main", "ps_5_0", skip_optimization=True,
    )


def site(code, name):
    return next(i.offset for i in decode(dxbc.parse(code)).body if i.name == name)


@pytest.mark.parametrize("a,b,op", [
    ("v.x * v.y", "v.y * v.x", "mul"),
    ("v.x + v.y", "v.y + v.x", "add"),
    ("mad(v.x, v.y, v.z)", "mad(v.y, v.x, v.z)", "mad"),
    ("min(v.x, v.y)", "min(v.y, v.x)", "min"),
    ("max(v.x, v.y)", "max(v.y, v.x)", "max"),
    ("dot(v.xy, v.zw)", "dot(v.zw, v.xy)", "dp2"),
])
def test_plan_only_contains_a_rebuilt_dword_and_lane_mask(a, b, op):
    before, after = pixel(a), pixel(b)
    assert verify_bytecodes(before, after).record["status"] == "conditional"
    assert order.propose(before, after, ShaderReflector()) == ((site(after, op), 1),)


@needs_writer
def test_restoration_proves_the_emitted_bytes_and_keeps_mad_addend():
    a, b = pixel("mad(v.x, v.y, v.z)"), pixel("mad(v.y, v.x, v.z)")
    result = order.restore(a, b, reflector=ShaderReflector())
    r = result.evidence.record
    assert r["status"] == "dxbc-exact" and r["assumptions"] == []
    assert r["operand_order"] == {
        "fxc_sha256": hashlib.sha256(b).hexdigest(),
        "swaps": [[site(b, "mad"), 1]], "splits": 0,
    }
    assert a == result.bytecode
    with pytest.raises(Unsupported, match="restoration failed"):
        order.restore(a, pixel("mad(v.y, v.x, v.w)"), reflector=ShaderReflector())


@needs_writer
@pytest.mark.parametrize("expression,split", [
    ("v.xy * w.xy", True), ("v.xy * v.zw", False),
    ("mad(v.xy, w.xy, v.zw)", True),
])
def test_partial_vector_swap_updates_stats_and_source_mapping(expression, split):
    original = pixel(expression, "float2")
    offset = site(original, "mad" if "mad" in expression else "mul")
    emitted = operand_order.apply(original, ((offset, 1),))
    candidate = emitted.bytecode
    before, after = dxbc.parse(original), dxbc.parse(candidate)
    assert emitted.splits == int(split)
    assert len(emitted.offsets[offset]) == 1 + split
    assert before.chunks.keys() == after.chunks.keys()
    for tag in before.chunks.keys() - {"SHEX", "STAT"}:
        assert before.chunks[tag] == after.chunks[tag]
    stats = [struct.unpack("<37I", blob.chunks["STAT"]) for blob in (before, after)]
    assert [b - a for a, b in zip(*stats)] == [int(split), 0, 0, 0, int(split)] + [0] * 32
    point = [offset, 0, 9, "o0.xy <- product.xy"]
    mapped = emitted.locations({"points": [point], "extraNops": 0})
    assert mapped["points"] == ([[p, 0, 9] for p in emitted.offsets[offset]] if split else [point])
    assert verify_bytecodes(original, candidate).record["symmetry_instances"] == {
        "mad" if "mad" in expression else "mul": 1,
    }
    assert order.propose(candidate, original, ShaderReflector()) == ((offset, 1),)
    assert order.restore(candidate, original, reflector=ShaderReflector()).bytecode == candidate


def test_ordered_checker_rejects_an_incorrect_alignment_even_if_the_plan_is_valid(monkeypatch):
    a, b = pixel("v.x * v.y"), pixel("v.y * v.x")
    monkeypatch.setattr(order, "propose", lambda *_: ())
    with pytest.raises(Unsupported, match="restoration failed"):
        order.restore(a, b, reflector=ShaderReflector())


def test_no_arbitrary_word_edits_or_duplicate_offsets():
    b = pixel("v.x * v.y")
    i = site(b, "mul")
    for plan in (
        ((i, 1), (i, 1)), ((i, 0),), ((i + 1, 1),), ((i, 2),), ((i, True),),
        ((site(b, "ret"), 1),),
    ):
        with pytest.raises(Unsupported):
            operand_order.apply(b, plan)


def test_dependency_check_includes_read_after_write_and_the_mad_addend():
    # r0.xy = mad(r1.xy, r2.xy, r0.yx) cannot be issued one lane at a time.
    words = (0x09000032, 0x00100032, 0, 0x00100046, 1, 0x00100046, 2, 0x00100016, 0)
    with pytest.raises(Unsupported, match="cyclic lane dependency"):
        operand_order._permute(dxbc.Instruction(2, words), 1)
    # With r0.yy, x must read the old y first, before y is overwritten.
    one_way = (*words[:-2], 0x00100056, 0)
    first, second = operand_order._permute(dxbc.Instruction(2, one_way), 1)
    assert first[1] & 0xF0 == 0x10 and second[1] & 0xF0 == 0x20
    assert first[-2:] == second[-2:] == one_way[-2:]


@needs_writer
def test_build_comparison_is_about_the_final_blob_and_the_compiler_output_is_retained():
    a, b = pixel("v.x * v.y"), pixel("v.y * v.x")
    final, report = _ordered_shader("example", a, b)
    assert final == a and report["dxbc_exact"]
    assert report["fxc_validation"]["status"] == "conditional"
    assert report["fxc_validation"]["rebuilt_sha256"] == hashlib.sha256(b).hexdigest()
    assert report["validation"]["status"] == "dxbc-exact"


def test_ordered_build_refuses_fallback_or_changed_programs(tmp_path):
    a = pixel("v.x * v.y")
    final, report = _ordered_shader("example", a, a)
    assert final == a and report["validation"]["status"] == "dxbc-exact"
    with pytest.raises(ToolchainError, match="cannot restore order"):
        _ordered_shader("example", a, pixel("v.x * v.w"))
    for unsafe in ("allow_dxbc_fallback", "allow_interface_changes"):
        with pytest.raises(ToolchainError, match="restore-order"):
            build_cache(tmp_path, tmp_path / "out.sbc", restore_order=True, **{unsafe: True})


def test_ordered_only_build_cannot_restore_or_fall_back(tmp_path, monkeypatch):
    a = pixel("v.x * v.y")
    monkeypatch.setattr(order, "restore", lambda *_a, **_kw: pytest.fail("unexpected restoration"))
    final, report = _ordered_shader("example", a, a, ordered_only=True)
    assert final == a and report["validation"]["ordered_only"]
    assert report["validation"]["status"] == "dxbc-exact"
    for edit in ("v.y * v.x", "v.x + v.y"):
        with pytest.raises(ToolchainError, match=r"example: --ordered-only rejected raw FXC \(inconclusive\)"):
            _ordered_shader("example", a, pixel(edit), ordered_only=True)
    with pytest.raises(ToolchainError, match="interface-changed"):
        _ordered_shader("example", a, pixel("v.x * v.w"), ordered_only=True)
    for unsafe in ("allow_dxbc_fallback", "allow_interface_changes", "restore_order"):
        with pytest.raises(ToolchainError, match="ordered-only"):
            build_cache(tmp_path, tmp_path / "out.sbc", ordered_only=True, **{unsafe: True})
    for change in ({"ordered_only": False}, {"restored": {}}, {"assumptions": ["symmetric-mul"]},
                   {"operand_order": {}}, {"status": "unconfirmed"}):
        with pytest.raises(ToolchainError, match="ordered-only"):
            order.require_ordered_raw("example", {**report["validation"], **change})
