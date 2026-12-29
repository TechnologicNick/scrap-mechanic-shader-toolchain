"""Regression cases for cyclic value numbering of structured SM5 loops."""

import pytest

from shader_toolchain.dataflow import ValueGraph, compare_assembly


DELAY = """\
mov r9.x, v0.x
mov r0.xyzw, l(0x00000000)
loop
  breakc_z r9.x
  iadd r9.x, r9.x, l(0xffffffff)
  mov r0.xyz, r0.yzww
  mov r0.w, v1.x
endloop
mov o0.x, r0.x
mov o0.y, v1.y
"""


def test_fourth_shift_is_visible_without_unrolling_and_reports_the_changed_producer():
    changed = DELAY.replace("v1.x", "v2.x")
    graph = ValueGraph()
    assert graph.trace(DELAY) == graph.trace(changed)  # Two transfers only.
    comparison = compare_assembly(DELAY, changed)
    assert not comparison.matches
    assert comparison.changed == ["o0.x"]
    assert comparison.changed_loops == []
    graph = comparison.graph
    a = comparison.before.outputs["o0.x"]
    b = comparison.after.outputs["o0.x"]
    assert [(graph.format(x), graph.format(y)) for x, y in graph.differences(a, b)] == [
        ("v1.x", "v2.x")
    ]


def test_loop_equations_survive_renaming_swizzles_and_an_unused_back_edge():
    changed = DELAY.replace("r0.", "r5.").replace("r9.", "r4.").replace(
        "endloop", "add r3.x, r3.x, v7.x\nendloop"
    )
    comparison = compare_assembly(DELAY, changed)
    assert comparison.matches and comparison.loop_values == 5
    assert "phi[0]" in comparison.graph.format(comparison.before.outputs["o0.x"], 3)
    assert comparison.graph.values[comparison.before.outputs["o0.y"]].operation == "v1.y"


def test_identical_exits_still_require_the_same_loop_condition():
    source = "loop\nbreakc_z v0.x\nendloop\nmov o0.x, v2.x"
    comparison = compare_assembly(source, source.replace("v0.x", "v0.y"))
    assert not comparison.matches
    assert not comparison.changed
    assert comparison.changed_loops == [0]


def test_constant_spill_and_unchanged_lane_survive_register_reuse():
    source = "mov r1.x, v0.x\nloop\nmov r1.x, v0.x\nbreakc_z v1.x\nendloop\nmov o0.x, r1.x"
    direct = "loop\nbreakc_z v1.x\nendloop\nmov o0.x, v0.x"
    assert compare_assembly(source, direct).matches
    assert not compare_assembly(source, direct.replace("o0.x, v0.x", "o0.x, v0.y")).matches


def test_the_break_takes_the_value_at_the_test_and_continue_joins_the_update():
    source = """\
mov r0.x, v0.x
loop
  breakc_z r0.x
  iadd r0.x, r0.x, l(0xffffffff)
  if_nz v0.y
    continue
  endif
  imad r0.x, r0.x, v0.z, v0.w
endloop
mov o0.x, r0.x
"""
    alternative = source.replace("    continue\n  endif", "  else").replace("endloop", "  endif\nendloop")
    assert compare_assembly(source, alternative).matches
    for operand in ("v0.x", "v0.y", "v0.z", "v0.w"):
        comparison = compare_assembly(source, source.replace(operand, "v1.x"))
        assert comparison.changed == ["o0.x"] and comparison.changed_loops == [0]
    assert not compare_assembly(source, source.replace("endloop", "break\nendloop")).matches


def test_nested_loop_headers_are_distinct_even_with_equal_tests():
    nested = "loop\nbreakc_z v0.x\nloop\nbreakc_z v0.x\nendloop\nendloop"
    sequential = "loop\nbreakc_z v0.x\nendloop\n" * 2
    assert compare_assembly(nested, sequential).changed_loops == [1]
    deep = "loop\nbreakc_z v0.x\n" * 12 + "endloop\n" * 12
    assert compare_assembly(deep, deep).matches


@pytest.mark.parametrize("effect,output", [
    ("discard_nz r0.x", "discard0"),
    ("store_structured u0.x, v0.z, l(0x00000000), r0.x", "u0"),
    ("atomic_iadd u0, v0.xyxx, r0.x", "u0"),
    ("mov o1.x, r0.x", "o1.x"),
])
def test_loop_tracks_delayed_side_effects_and_output_writes(effect, output):
    source = DELAY.replace("mov o0.x, r0.x", "").replace("endloop", effect + "\nendloop")
    if output == "u0":
        source = "dcl_uav_structured u0, 4\n" + source
    comparison = compare_assembly(source, source.replace("v1.x", "v2.x"))
    assert comparison.changed == [output]
    assert compare_assembly(source, source.replace("r0.", "r1.")).matches


def test_late_update_to_a_dynamic_row_is_not_hidden_by_loop_reentry():
    source = "dcl_indexableTemp x0[2], 4\n" + DELAY.replace(
        "endloop", "mov x0[v3.x + 0].x, r0.x\nendloop"
    ).replace("mov o0.x, r0.x", "mov o0.x, x0[v2.w + 0].x")
    assert compare_assembly(source, source.replace("x0[", "x1[")).matches
    assert compare_assembly(source, source.replace("v1.x", "v2.x")).changed == ["o0.x"]
