import hashlib
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from shader_toolchain.dataflow import ValueGraph, compare_traces
from shader_toolchain.sbc import D3DCompiler


def test_parallel_swaps_partial_writes_and_register_reuse() -> None:
    g = ValueGraph()
    a = g.trace("""\
vs_5_0
mov r0.xy, v0.xyxx
mov r0.xy, r0.yxxx
mov o0.y, r0.y
mov r0.y, v1.w
add o0.x, r0.x, r0.y
ret
""")
    b = g.trace("add o0.x, v1.w, v0.y\nmov o0.y, v0.x")
    assert a == b
    assert g.format(a.outputs["o0.y"]) == "v0.x"


def test_comparison_uses_one_graph_and_tracks_missing_lanes_and_loops() -> None:
    compiler = Mock()
    compiler.to_assembly.side_effect = [
        b"mov o0.xy, v0.xyxx\nloop\nbreakc_z v1.x\nendloop",
        b"mov o0.yz, v0.xxxy",
    ]
    comparison = compare_traces(b"original", b"rebuilt", compiler)
    assert compiler.to_assembly.call_args_list == [
        call(b"original", hex_literals=True), call(b"rebuilt", hex_literals=True)
    ]
    assert not comparison.matches
    assert comparison.changed == ["o0.x", "o0.y", "o0.z"]
    assert (comparison.before.loops, comparison.after.loops) == (1, 0)


def test_batch_trace_exit_code_and_report_flag_the_changed_channel(tmp_path) -> None:
    semantic = tmp_path / "semantic"
    semantic.mkdir()
    baseline = "float4 mainPS() : SV_Target { return float4(1,2,3,4); }"
    (tmp_path / "original.dxbc").write_bytes(D3DCompiler().compile(baseline, "mainPS", "ps_5_0"))
    records = [
        dict(
            source_name="colors", selector=f"SM_SHADER_{index:016X}", entry_point="mainPS",
            stage="pixel", defines=flags, dxbc_path="original.dxbc",
            dxbc_sha256=hashlib.sha256((tmp_path / "original.dxbc").read_bytes()).hexdigest(),
            semantic_hlsl_path="semantic/colors.hlsl",
        )
        for index, flags in enumerate((["PIXEL_SHADER"], ["PIXEL_SHADER", "BLUE"]))
    ]
    (tmp_path / "manifest.json").write_text(json.dumps({"shaders": records}))
    (semantic / "colors.hlsl").write_text(
        "// SM_SHARED_MODULE 1\n// SM_FEATURE_MODULE 1\n#if BLUE\n"
        + baseline.replace("1,2,3", "1,2,5") + "\n#else\n" + baseline + "\n#endif\n"
    )
    report = tmp_path / "report.json"
    script = Path(__file__).parents[1] / "scripts" / "trace-shader.py"
    result = subprocess.run(
        [sys.executable, script, tmp_path, "colors", "--all", "--jobs", "1", "--report", report],
        capture_output=True, text=True,
    )
    assert result.returncode == 2, result.stderr
    before, after = json.loads(report.read_text())
    assert before["passed"] and not after["passed"]
    assert after["changed_lanes"] == ["SV_TARGET0.z"]
    assert not after["abi_differences"]

    # A directly compiled source tree can be extracted from an archive
    # independently of the corpus. Let FXC select the branch in its include.
    unpacked = tmp_path / "shared"
    unpacked.mkdir()
    (unpacked / "colors.hlsl").write_text('// SM_SHARED_MODULE 1\n#include "shade.hlsl"\n')
    (unpacked / "shade.hlsl").write_text(
        "#if BLUE\n" + baseline + "\n#else\n" + baseline.replace("1,2,3", "7,2,3") + "\n#endif\n"
    )
    args = [sys.executable, script, tmp_path, "colors", "--shared", unpacked]
    result = subprocess.run(
        [*args, "--all", "--jobs", "1", "--report", report], capture_output=True, text=True,
    )
    assert result.returncode == 2, result.stderr
    first, second = json.loads(report.read_text())
    assert first["changed_lanes"] == ["SV_TARGET0.x"] and second["passed"]
    result = subprocess.run([*args, "--define", "BLUE"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "SV_TARGET0.z" in result.stdout


def test_source_modifiers_only_cancel_adjacent_negations() -> None:
    g = ValueGraph()
    expected = g.trace("mov o0.x, v0.z")
    assert expected == g.trace("mov r0.x, -v0.z\nmov o0.x, -r0.x")
    assert expected != g.trace("mov r0.x, -v0.z\nmov o0.x, -|r0.x|")


@pytest.mark.parametrize("op", ["lt", "ieq", "uge", "ne"])
def test_comparison_mask_clears_a_word_but_never_creates_negative_zero(op: str) -> None:
    g = ValueGraph()
    prefix = f"{op} r0.x, v0.x, v0.y\n"
    masked = g.trace(prefix + "and o0.x, v1.x, r0.x")
    assert masked == g.trace(prefix + "movc o0.x, r0.x, v1.x, l(0x00000000)")
    assert masked != g.trace(prefix + "movc o0.x, r0.x, v1.x, l(0x80000000)")
    assert g.trace("and o0.x, v1.x, v0.y") != g.trace("movc o0.x, v0.y, v1.x, l(0x00000000)")


def test_repacked_signature_and_non_contiguous_mask() -> None:
    g = ValueGraph()
    a = g.trace("""\
// Input signature:
// UV 1 zw 2 NONE float zw
// Output signature:
// SV_Target 0 xyzw 0 TARGET float xyzw
ps_5_0
mov o0.xw, v2.zxxw
""")
    b = g.trace("""\
// Input signature:
// UV 1 xy 6 NONE float xy
// Output signature:
// SV_Target 0 xyzw 0 TARGET float xyzw
ps_5_0
mov o0.xw, v6.xxxy
""")
    assert a == b
    assert g.format(a.outputs["SV_TARGET0.w"]) == "UV1.y"


def test_branch_merges_only_changed_lanes_and_tracks_discard() -> None:
    g = ValueGraph()
    result = g.trace("""\
mov r2.xy, v2.xyxx
if_nz v0.x
  mov r2.x, v1.y
else
  mov r2.x, v1.z
endif
discard_nz r2.x
mov o0.xy, r2.xyxx
""")
    assert g.format(result.outputs["o0.x"]) == "movc(v0.x, v1.y, v1.z)"
    assert g.format(result.outputs["o0.y"]) == "v2.y"
    assert result.outputs["discard0"] == result.outputs["o0.x"]


def test_early_return_preserves_outputs_and_drops_dead_register_writes() -> None:
    g = ValueGraph()
    early = g.trace("""\
mov r0.x, v2.x
if_nz v0.x
  mov o0.x, v1.x
  mov r0.x, v3.x
  ret
endif
mov o0.x, r0.x
ret
""")
    assert early == g.trace("movc o0.x, v0.x, v1.x, v2.x")
    assert early != g.trace("mov o0.x, v2.x")


def test_nested_else_return_keeps_both_conditions_and_discard() -> None:
    g = ValueGraph()
    result = g.trace("""\
if_nz v0.x
  if_nz v0.y
    mov r0.x, v3.x
  else
    mov o0.x, v1.x
    discard_nz v1.y
    ret
  endif
endif
mov o0.x, v2.x
ret
""")
    assert g.format(result.outputs["o0.x"]) == "movc(v0.x, movc(v0.y, v2.x, v1.x), v2.x)"
    assert g.format(result.outputs["discard0"]) == (
        "movc(v0.x, movc(v0.y, undefined, v1.y), undefined)"
    )


def test_unmodeled_early_loop_exit_is_rejected() -> None:
    with pytest.raises(ValueError, match="return inside a loop"):
        ValueGraph().trace("loop\nbreakc_z v0.x\nret\nendloop")


def test_nested_else_if_and_two_sequential_return_guards_agree() -> None:
    g = ValueGraph()
    first = "if_z v0.x\nmov o0.x, v1.x\nret\n"
    second = "if_nz v0.y\nmov o0.x, v1.y\nret\nendif\n"
    last = "mov o0.x, v1.z\nret"
    nested = g.trace(first + "else\n" + second + "endif\n" + last)
    assert nested == g.trace(first + "endif\n" + second + last)
    assert nested != g.trace(first + "endif\n" + second.replace("v0.y", "v0.z") + last)


def test_inverted_compare_mask_and_swapped_arms_agree() -> None:
    g = ValueGraph()
    a = g.trace("ne r0.x, v0.x, v0.y\nif_z r0.x\nmov o0.x, v2.x\n"
                "else\nmov o0.x, v2.y\nendif")
    assert a == g.trace("eq r0.x, v0.x, v0.y\nmovc o0.x, r0.x, v2.x, v2.y")
    assert a == g.trace("ne r0.x, v0.x, v0.y\nmovc o0.x, r0.x, v2.y, v2.x")
    assert a != g.trace("ne r0.x, v0.x, v0.y\nmovc o0.x, r0.x, v2.x, v2.y")
    assert g.trace("lt r0.x, v0.x, v1.x\ndiscard_z r0.x") != g.trace(
        "ge r0.x, v0.x, v1.x\ndiscard_nz r0.x"
    )


def test_dot_broadcast_and_dynamic_index_difference() -> None:
    g = ValueGraph()
    a = g.trace("dp3 o0.xw, cb4[v2.x + 1].zyxx, v1.xyzz")
    b = g.trace("dp3 o0.xw, cb4[v2.y + 1].zyxx, v1.xyzz")
    assert a.outputs["o0.x"] == a.outputs["o0.w"]
    assert g.differences(a.outputs["o0.x"], b.outputs["o0.x"]) == [
        (g.intern("v2.x"), g.intern("v2.y"))
    ]


def test_literals_keep_their_bits_and_resource_swizzle_is_on_result() -> None:
    g = ValueGraph()
    sample = "sample_b_indexable(texture2d)(float,float,float,float)"
    a = g.trace(f"{sample} o0.w, v1.xyxx, t2.xyzx, s1, l(0x3f800000)")
    b = g.trace(f"{sample} o0.w, v1.xyzz, t2.xxxw, s1, l(0x3f800000)")
    c = g.trace(f"{sample} o0.w, v1.xyzz, t2.zxxx, s1, l(0x3f800001)")
    assert g.format(a.outputs["o0.w"]).startswith(".x(sample_b:t2")
    assert a != b and a != c
    assert g.differences(a.outputs["o0.w"], c.outputs["o0.w"]) == [
        (g.intern("0x3f800000"), g.intern("0x3f800001"))
    ]


def test_indexable_constants_and_two_destination_instructions() -> None:
    g = ValueGraph()
    a = g.trace("""\
dcl_immediateConstantBuffer { { 0x01, 0x02, 0x03, 0x04 },
                             { 0x05, 0x06, 0x07, 0x08 } }
sincos r1.y, r1.z, icb[v0.x + 0].xyyy
mov o0.xy, r1.yzxx
""")
    assert g.format(a.outputs["o0.x"]) == "sin(lookup+0(v0.x, 0x02, 0x06))"
    assert g.format(a.outputs["o0.y"]) == "cos(lookup+0(v0.x, 0x02, 0x06))"


def test_integer_load_preserves_mip_lane_slice_and_result_swizzle() -> None:
    g = ValueGraph()
    load = "ld_indexable(texture2d)(float,float,float,float) o0.y, v1.xyzw, t20.yxzw"
    a = g.trace(load)
    assert g.format(a.outputs["o0.y"]) == (
        ".x(ld:t20(texture2d)(float,float,float,float)(v1.x, v1.y, v1.w))"
    )
    assert a == g.trace(load.replace("v1.xyzw", "v1.xyxw"))
    assert a != g.trace(load.replace("v1.xyzw", "v1.xyzz"))
    array = load.replace("texture2d", "texture2darray")
    assert g.trace(array) != g.trace(array.replace("v1.xyzw", "v1.xyxw"))
    precise = g.trace(load.replace("indexable", "indexable [precise(y)]"))
    assert g.format(precise.outputs["o0.y"]).startswith("precise(.x(ld:t20(")


def test_programmable_gather_reads_offset_values_before_texture_and_channel() -> None:
    g = ValueGraph()
    gather = (
        "mov r15.xy, v2.yxzz\n"
        "gather4_po_indexable(texture2d)(float,float,float,float) "
        "o0.w, v1.xyxx, r15.xyzw, t8.xyzx, s1.y"
    )
    a = g.trace(gather)
    assert g.format(a.outputs["o0.w"]) == (
        ".x(gather4_po:t8(texture2d)(float,float,float,float)(v1.x, v1.y, v2.y, v2.x, s1.y))"
    )
    assert a == g.trace(gather.replace("r15", "r4").replace("xyzw", "xyxx"))
    for old, new in (("v2.y", "v2.z"), ("yxzz", "yyzz"), ("s1.y", "s1.z"),
                     ("t8", "t9"), ("xyzx", "xyzw")):
        assert a != g.trace(gather.replace(old, new))
    shadow = gather.replace("_po_", "_po_c_").replace("s1.y", "s1.x")
    assert g.trace(shadow + ", v3.w") != g.trace(shadow + ", v3.x")


def test_indexed_writes_track_row_aliases_channels_and_static_base() -> None:
    g = ValueGraph()
    program = """\
dcl_indexableTemp x0[2], 4
mov x0[0].xy, v1.xyxx
mov x0[1].xy, v1.zwzz
mov x0[v0.x + 0].x, v2.x
mov x0[v0.y + 1].x, v2.y
mov o0.xy, x0[1].xyxx
mov o0.z, x0[v0.z + 0].x
"""
    expected = g.trace(program)
    assert g.format(expected.outputs["o0.y"]) == "v1.w"
    row = g.trace("""\
ieq r0.x, v0.x, l(0x00000001)
movc r0.x, r0.x, v2.x, v1.z
ieq r0.y, v0.y, l(0x00000000)
movc o0.x, r0.y, v2.y, r0.x
""")
    assert expected.outputs["o0.x"] == row.outputs["o0.x"]
    assert g.format(expected.outputs["o0.z"]).startswith("lookup+0(v0.z,")
    assert expected == g.trace(program.replace("x0[", "x1["))
    assert expected != g.trace(program.replace("v0.y + 1", "v0.y + 0"))
    assert expected != g.trace(program.replace("v2.y", "v2.z"))


def test_scatter_resolves_address_before_the_other_destination_writes() -> None:
    g = ValueGraph()
    base = "dcl_indexableTemp x0[2], 4\nmov r0.x, v0.x\n"
    op = "sincos r0.x, x0[r0.x + 0].x, v1.x\nmov o0.x, x0[1].x"
    assert g.trace(base + op) == g.trace(base + op.replace("x0[r0.", "x0[v0."))
    with pytest.raises(ValueError, match="undeclared"):
        g.trace(op)


def test_parallax_loop_observes_step_limit_intersection_and_second_step() -> None:
    g = ValueGraph()
    program = """\
mov r0.xy, v0.xyxx
loop
  ge r1.x, r0.x, v1.x
  breakc_nz r1.x
  lt r1.x, r0.y, v1.y
  if_nz r1.x
    break
  endif
  add r0.y, r0.y, v2.y
  add r0.x, r0.x, v2.x
endloop
mov o0.xy, r0.xyxx
mov o0.z, r1.x
"""
    result = g.trace(program)
    assert result.loops == 1
    assert result == g.trace(program.replace("if_nz r1.x\n    break\n  endif", "breakc_nz r1.x"))
    for operand in ("v1.x", "v1.y", "v2.x", "v2.y"):
        assert result.outputs["o0.y"] != g.trace(program.replace(operand, "v3.z")).outputs["o0.y"]
    # Even on immediate exit, the compared register has already changed.
    assert "undefined" not in g.format(result.outputs["o0.z"], 8)


def test_mask_loop_retests_the_updated_value_and_preserves_early_exits() -> None:
    g = ValueGraph()
    a = g.trace("""\
mov r0.x, v0.x
loop
breakc_z r0.x
iadd r0.x, r0.x, l(0xffffffff)
endloop
mov o0.x, r0.x
""")
    assert a.loops == 1
    first = "iadd(v0.x, 0xffffffff)"
    second = f"iadd(0xffffffff, {first})"
    assert g.format(a.outputs["o0.x"], depth=5) == (
        f"iteration(v0.x, iteration({first}, {second}, {first}), v0.x)"
    )


def test_both_inner_and_outer_mask_updates_reach_the_output() -> None:
    g = ValueGraph()
    program = """\
mov r0.x, v0.x
mov r1.x, v1.x
loop
  breakc_z r0.x
  firstbit_lo r2.x, r0.x
  ishl r3.x, l(1), r2.x
  xor r0.x, r0.x, r3.x
  mov r4.x, cb1[r2.x + 0].x
  loop
    breakc_z r4.x
    firstbit_lo r5.x, r4.x
    ishl r6.x, l(1), r5.x
    xor r4.x, r4.x, r6.x
    add r1.x, r1.x, cb2[r5.x + 0].x
  endloop
endloop
mov o0.x, r1.x
"""
    expected = g.trace(program)
    assert expected.loops == 2
    assert expected == g.trace(program.replace("r3.", "r9.").replace("r4.", "r8."))
    # Each mutation leaves the first contribution unchanged.
    assert expected != g.trace(program.replace("xor r0.x", "or r0.x"))
    assert expected != g.trace(program.replace("xor r4.x", "or r4.x"))


def test_excessive_loop_nesting_stops_before_expansion() -> None:
    with pytest.raises(ValueError, match="nesting"):
        ValueGraph().trace("loop\nbreakc_z v0.x\n" * 20 + "endloop\n" * 20)


@pytest.mark.parametrize("line", ["store_uav_typed u0.xy, v0.xyxx, r2.xyxx",
                                  "loop\nendloop", "if_nz v1.x\nret", "else"])
def test_unsupported_instructions_and_control_flow_fail_closed(line: str) -> None:
    with pytest.raises(ValueError):
        ValueGraph().trace(line)


def test_compile_policy_honors_recovered_skip_optimization() -> None:
    compiler = Mock()
    record = {"stage": "vertex", "entry_point": "mainVS", "defines": ["VS_SKIP_OPTIMIZATION"]}
    D3DCompiler.compile_variant(compiler, "source", record)
    compiler.compile.assert_called_once_with(
        "source", "mainVS", "vs_5_0", skip_optimization=True, release=True, debug=False
    )
    record.update(stage="pixel", entry_point="mainPS")
    D3DCompiler.compile_variant(compiler, "source", record)
    compiler.compile.assert_called_with(
        "source", "mainPS", "ps_5_0", skip_optimization=False, release=True, debug=False
    )


def test_swapc_reads_both_sources_before_the_non_overlapping_writes() -> None:
    g = ValueGraph()
    source = "mov r1.xy, v1.xyxx\nmov r2.xy, v2.xyxx\n"
    moved = g.trace(source + """\
swapc r1.xy, r2.y, v0.yxxx, r1.xyxx, r2.yxxx
mov o0.xy, r1.xyxx
mov o1.xy, r2.xyxx
""")
    assert moved == g.trace("""\
movc o0.x, v0.y, v2.y, v1.x
movc o0.y, v0.x, v2.x, v1.y
mov o1.x, v2.x
movc o1.y, v0.x, v1.y, v2.x
""")


def test_depth_writes_and_cube_array_slice_and_gradients() -> None:
    g = ValueGraph()
    program = """\
sample_d_indexable(texturecubearray)(float,float,float,float) r0.x, v0.xyzw, t0.yxxx, s0, v2.xyzw, v3.xyzw
mov oDepth, r0.x
"""
    result = g.trace(program)
    assert "SV_DEPTH0.x" in result.outputs
    assert result != g.trace(program.replace("oDepth", "oDepthLE"))
    assert result != g.trace(program.replace("v0.xyzw", "v0.xyzx"))
    assert result != g.trace(program.replace("v2.xyzw", "v2.xyyw"))
    assert result == g.trace(program.replace("v3.xyzw", "v3.xyzx"))
    cube = program.replace("texturecubearray", "texturecube")
    assert g.trace(cube) == g.trace(cube.replace("v0.xyzw", "v0.xyzx"))


def test_continue_join_carries_the_skipped_lane_into_the_replayed_loop() -> None:
    g = ValueGraph()
    program = """\
mov r0.x, v0.x
mov r0.y, v0.y
loop
  breakc_z r0.x
  if_nz v1.x
    add r0.y, r0.y, v2.x
    continue
  endif
  if_z v1.y
    mov r0.y, v3.x
    continue
  endif
  mul r0.y, r0.y, v4.x
endloop
mov o0.x, r0.y
"""
    expected = g.trace(program)
    structured = program.replace("    continue\n  endif", "  else")
    structured = structured.replace("endloop", "  endif\n  endif\nendloop")
    assert expected == g.trace(structured)
    assert expected != g.trace(program.replace("v2.x", "v2.z"))
    terminal = program.replace("endloop", "break\nendloop")
    assert expected != g.trace(terminal)
    assert g.trace(terminal) != g.trace(terminal.replace("v3.x", "v3.w"))


@pytest.mark.parametrize("body", [
    "continue", "if_nz v0.x\ncontinue\nendif",
    "loop\nbreakc_z v0.x\nif_nz v0.x\ncontinue\nendif\nbreakc_z v0.y\nendloop",
])
def test_unmodeled_continue_paths_are_rejected(body: str) -> None:
    with pytest.raises(ValueError):
        ValueGraph().trace(body)


def test_typed_store_keeps_dispatch_shape_and_only_the_addressed_coordinates():
    graph = ValueGraph()
    body = """
cs_5_0
dcl_uav_typed_texture2d (float,float,float,float) u0
dcl_thread_group 16, 8, 1
mov r0.xy, vThreadID.xyxx
store_uav_typed u0.xyzw, r0.xyxx, vThreadIDInGroup.xyxy
"""
    original = graph.trace(body)
    assert set(original.outputs) == {"threads", "u0"}
    assert original == graph.trace(body.replace("r0.xyxx", "vThreadID.xyyy"))
    for edit in [
        body.replace("16, 8", "8, 16"),
        body.replace("r0.xyxx", "r0.yxxx"),
        body.replace("vThreadIDInGroup", "vThreadGroupID"),
        body.replace("InGroup.xyxy", "InGroup.xyxx"),
    ]:
        assert original != graph.trace(edit)


def test_structured_load_observes_writes_in_the_right_order_and_resource():
    graph = ValueGraph()
    body = """
dcl_uav_structured u0, 16
dcl_uav_structured u1, 4
if_nz cb0[vThreadID.x + 1].w
    store_structured u0.xy, vThreadID.x, l(4), vThreadGroupID.xyxx
endif
ld_structured_indexable(structured_buffer, stride=16)(mixed,mixed,mixed,mixed) r0.x, vThreadID.x, l(4), u0.yxxx
store_structured u1.x, vThreadID.x, l(0), r0.x
"""
    trace = graph.trace(body)
    for edit in (
        body.replace("if_nz", "if_z"), body.replace("l(4), v", "l(0), v"),
        body.replace("u0.xy,", "u0.x,"), body.replace("xyxx", "xxxx"),
    ):
        changed = graph.trace(edit)
        assert all(trace.outputs[u] != changed.outputs[u] for u in ("u0", "u1"))
    read = next(line for line in body.splitlines() if line.startswith("ld_structured"))
    before = graph.trace(body.replace(read, "").replace("if_nz", read + "\nif_nz"))
    assert trace.outputs["u0"] == before.outputs["u0"]
    assert trace.outputs["u1"] != before.outputs["u1"]


def test_group_sync_and_shared_load_are_part_of_the_observable_trace():
    graph = ValueGraph()
    body = """
dcl_tgsm_structured g0, 12, 256
dcl_uav_structured u3, 4
store_structured g0.xyz, vThreadIDInGroup.x, l(0), vThreadID.xyzx
sync_g_t
ld_structured r0.z, vThreadIDInGroup.y, l(0), g0.xxyx
store_structured u3.x, vThreadID.x, l(0), r0.z
"""
    original = graph.trace(body)
    assert original.outputs.keys() == {"u3", "g0", "sync"}
    for edit in (
        body.replace("sync_g_t", ""), body.replace("g0.xxyx", "g0.xxxx"),
        body.replace("12, 256", "16, 256"), body.replace("vThreadID.xyzx", "vThreadID.yxzx"),
        body.replace("sync_g_t", "") + "sync_g_t\n",
    ):
        assert original.outputs["u3"] != graph.trace(edit).outputs["u3"]


def test_atomic_operation_offset_path_and_loop_carry_are_live():
    graph = ValueGraph()
    body = """
dcl_uav_structured u7, 16
mov r0.x, vThreadIDInGroup.x
loop
    breakc_z r0.x
    atomic_iadd u7, vThreadID.xyxx, r0.x
    iadd r0.x, r0.x, l(1)
endloop
"""
    original = graph.trace(body)
    assert original == graph.trace(body.replace("vThreadID.xyxx", "vThreadID.xyzw"))
    for edit in (
        body.replace("atomic_iadd", "atomic_umax"), body.replace("l(1)", "l(2)"),
        body.replace("breakc_z", "breakc_nz"), body.replace(".xyxx", ".xxxx"),
    ):
        assert graph.trace(edit) != original


def test_compute_minimum_precision_survives_moves_and_source_modifiers():
    graph = ValueGraph()
    body = """
dcl_uav_typed_texture2d (float,float,float,float) u0
mov r0.x {min16f}, vThreadID.y {def32 as min16f}
f32tof16 r1.x, -|r0.x {min16f}|
store_uav_typed u0.xyzw, vThreadID.xyxx, r1.xxxx
"""
    original = graph.trace(body)
    assert original == graph.trace(body.replace("r0.x {min16f}|", "vThreadID.y {def32 as min16f}|"))
    assert original != graph.trace(body.replace("min16f", "min16i"))
    assert original != graph.trace(body.replace("-|r0", "|r0"))


@pytest.mark.parametrize("line", [
    "store_structured u0.x, vThreadID.x, l(0), l(1)",
    "dcl_uav_structured u0, 16\nstore_structured u0.xz, vThreadID.x, l(0), vThreadID.xyxx",
    "sync_uglobal", "dcl_tgsm_raw g0, 4",
])
def test_unsupported_compute_effects_fail_closed(line: str):
    with pytest.raises(ValueError):
        ValueGraph().trace(line)


@pytest.mark.parametrize(("lt", "ge", "equivalent"), [
    ("ult", "uge", True), ("ilt", "ige", True), ("lt", "ge", False),
])
def test_early_return_inverts_integer_bounds_only(lt, ge, equivalent):
    graph = ValueGraph()
    common = "dcl_uav_structured u0, 4\n"
    args = "r0.x, vThreadID.x, cb0[0].y\n"
    store = "store_structured u0.x, vThreadID.x, l(0), vThreadGroupID.x\n"
    guarded = graph.trace(common + f"{lt} " + args + "if_nz r0.x\n" + store + "endif\nret")
    early = graph.trace(common + f"{ge} " + args + "if_nz r0.x\nret\nendif\n" + store + "ret")
    assert (guarded == early) == equivalent


def test_compute_trace_cli_checks_real_uav_address_changes(tmp_path):
    semantic = tmp_path / "semantic"
    semantic.mkdir()
    source = """
RWStructuredBuffer<uint> mask : register(u0);
[numthreads(8, 1, 1)]
void mainCS(uint3 id : SV_DispatchThreadID) {
    InterlockedAdd(mask[id.x], 1u);
}
"""
    (tmp_path / "a.dxbc").write_bytes(D3DCompiler().compile(source, "mainCS", "cs_5_0"))
    record = dict(
        source_name="compute", selector="SM_SHADER_1234567890ABCDEF", entry_point="mainCS",
        stage="compute", defines=[], dxbc_path="a.dxbc", semantic_hlsl_path="semantic/a.hlsl",
        dxbc_sha256=hashlib.sha256((tmp_path / "a.dxbc").read_bytes()).hexdigest(),
    )
    (tmp_path / "manifest.json").write_text(json.dumps({"shaders": [record]}))
    (semantic / "a.hlsl").write_text("// SM_SHARED_MODULE 1\n" + source.replace("id.x", "id.y"))
    script = Path(__file__).parents[1] / "scripts" / "trace-shader.py"
    result = subprocess.run(
        [sys.executable, script, tmp_path, "compute", "--lane", "u0"],
        capture_output=True, text=True,
    )
    assert result.returncode == 2, result.stderr
    assert "atomic_iadd" in result.stdout and "changed" in result.stdout
