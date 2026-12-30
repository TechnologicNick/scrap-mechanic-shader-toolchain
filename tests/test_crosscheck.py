"""The fast cvc5 parse must represent the exact asserted equations."""

import pytest

from shader_toolchain.proof import crosscheck


pytest.importorskip("cvc5")

QUERY = """(set-logic QF_UFBV)
(define-sort W () (_ BitVec 32))
(declare-fun f_mad (W W W) W)
(declare-const x W)
(declare-const y W)
(declare-const z W)
(define-fun v1 () W (f_mad x y z))
(declare-const v2 W)
(assert (= v2 (f_mad x y z))) ; symmetry of mad at v2, oriented by v1
(assert (= v2 (f_mad y x z))) ; definition
(assert (distinct v1 v2))
(check-sat)
"""


def test_cvc5_bindings_keep_the_original_assertions_and_removable_hypotheses():
    proof = crosscheck.check(QUERY, 5000)
    assert proof["checked"] and proof["verified_bindings"] == 1
    direct = crosscheck.check(QUERY.replace("; symmetry of", "; original"), 5000)
    assert direct["checked"] and "verified_bindings" not in direct
    ordered = "".join(line for line in QUERY.splitlines(keepends=True) if "; symmetry" not in line)
    assert crosscheck.check(ordered, 5000)["solver_result"] == "sat"


@pytest.mark.parametrize("old,new", [
    ("(f_mad x y z)", "(f_mad x y x)"),
    ("(f_mad y x z)", "(f_mad x y z)"),
    ("(distinct v1 v2)", "false"),
    ("(assert (= v2 (f_mad y x z)))", ""),
    ("(check-sat)", "(assert false)"),
    ("(declare-const z W)", "(declare-const z W)\n(declare-const extra W)"),
])
def test_cvc5_rejects_rebinding_that_changes_the_query(monkeypatch, old, new):
    proposed, count = crosscheck._bind(QUERY)
    assert count == 1 and old in proposed
    monkeypatch.setattr(crosscheck, "_bind", lambda _: (proposed.replace(old, new), count))
    with pytest.raises(ValueError, match="binding changed"):
        crosscheck.check(QUERY, 5000)
