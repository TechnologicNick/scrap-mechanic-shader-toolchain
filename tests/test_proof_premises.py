"""The proof generator must not be able to certify a spurious premise."""

from dataclasses import replace

import pytest

from shader_toolchain.proof import smt
from shader_toolchain.proof.premises import check_premises
from shader_toolchain.proof.relation import Goal, Problem
from shader_toolchain.proof.solver import _discharge
from shader_toolchain.proof.terms import Terms
from shader_toolchain.proof.tokens import Unsupported


def problem(op="mad", order=(1, 0, 2)):
    t = Terms()
    args = [t.app(f"$x{i}") for i in range(len(order))]
    left = t.app(op, *args)
    right = t.app(op, *(args[i] for i in order))
    return Problem(t, [Goal("result", left, right)], {}, 0, 0, 0, 0, 1)


@pytest.mark.parametrize("op,order", [
    ("add", (1, 0)), ("mul", (1, 0)), ("min", (1, 0)), ("max", (1, 0)),
    ("mad", (1, 0, 2)), ("mad_mp1111", (1, 0, 2)),
    ("dp2", (2, 3, 0, 1)), ("dp3", (3, 4, 5, 0, 1, 2)),
    ("dp4", (4, 5, 6, 7, 0, 1, 2, 3)),
])
def test_audit_every_schema(op, order):
    encoding = smt.Encoding(problem(op, order))
    assert check_premises(encoding.query(), encoding.query(symmetry=True), 1) == {op: 1}


@pytest.mark.parametrize("op,order", [
    ("mad", (2, 1, 0)),  # Addend swapped with first factor.
    ("dp3", (2, 1, 0, 3, 4, 5)),  # Mirrored one input vector only.
    ("div", (1, 0)),  # An operation with no symmetry theorem.
])
def test_faulty_swap_heuristic_cannot_introduce_a_false_law(monkeypatch, op, order):
    monkeypatch.setattr(smt, "swap", lambda name, args: tuple(args[i] for i in order))
    with pytest.raises(Unsupported, match=f"invalid {op} symmetry"):
        _discharge(problem(op, order), {}, 5000, False, False)


def test_refuse_extra_constraints_undisclosed_premises_and_altered_goals():
    encoding = smt.Encoding(problem())
    ordered, conditional = encoding.query(), encoding.query(symmetry=True)
    for forged in [
        replace(conditional, text=conditional.text + "(assert false)\n"),
        replace(conditional, laws=()),
        replace(conditional, text=conditional.text.replace("; Requires symmetric mad\n", "")),
        replace(conditional, text=conditional.text.replace("distinct", "=")),
        replace(conditional, text=conditional.text.replace(" ; definition", " ; dropped")),
        replace(conditional, text=conditional.text.replace("$x2", "$x1")),
    ]:
        with pytest.raises(Unsupported):
            check_premises(ordered, forged, 1)
    bad = replace(ordered, text=ordered.text + "( assert false)\n")
    with pytest.raises(Unsupported, match="assertions"):
        check_premises(bad, bad, 1)
    with pytest.raises(Unsupported, match="assertions"):
        check_premises(ordered, ordered, 2)


@pytest.mark.parametrize("crossed", [False, True])
def test_repeated_operand_orders_must_match_at_the_actual_uses(crossed):
    t = Terms()
    a, b, c, d = [t.app(f"$x{i}") for i in range(4)]
    x, y = t.app("dp2", a, b, c, d), t.app("dp2", c, d, a, b)
    m = t.app("mul", a, b)
    t.begin_side()
    u, v = t.app("dp2", a, b, c, d), t.app("dp2", c, d, a, b)
    n = t.app("mul", b, a)
    if crossed:
        u, v = v, u
    goals = [Goal("first", x, u), Goal("second", y, v), Goal("product", m, n)]
    p = Problem(t, goals, {}, 0, 0, 0, 0, 3)
    keys = {"original_sha256": "a" * 64, "rebuilt_sha256": "b" * 64}
    evidence = _discharge(p, keys, 5000, False, False)
    assert evidence.record["status"] == "conditional"
    initial = {"mul": 1, "dp2": 2}
    if crossed:
        assert evidence.record["symmetry_instances"] == initial
        assert evidence.previous is None
    else:
        assert evidence.record["symmetry_instances"] == {"mul": 1}
        assert evidence.previous["symmetry_instances"] == initial
        assert "symmetry of dp2" not in evidence.smt2
