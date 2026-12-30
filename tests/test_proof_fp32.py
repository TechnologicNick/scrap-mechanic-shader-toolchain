"""The reference policy discharges exactly the symmetry assumptions it models."""

import hashlib

import pytest
import z3

from shader_toolchain.proof.fp32 import PROFILE, coverage, lemmas, prove_laws


def solve(script, extra=""):
    solver = z3.Solver()
    solver.from_string(script.removesuffix("(check-sat)\n") + extra)
    return solver.check()


def test_arithmetic_laws_and_dependencies_are_replayable(tmp_path):
    destination = tmp_path / "fp32"
    result = prove_laws(evidence=destination)
    assert result["profile"] == PROFILE
    checked = set()
    for name, row in result["lemmas"].items():
        query = (destination / f"{name}.smt2").read_bytes()
        assert hashlib.sha256(query).hexdigest() == row["query_sha256"]
        assert solve(query.decode()) == z3.unsat
        assert set(row["requires"]) <= checked
        assert row["solver_result"] == "unsat" and row["proof_rule"]
        checked.add(name)
    assert checked == {"add", "mul", "fma", "min", "max", "mad", "dp2", "dp3", "dp4"}
    rows = [
        {"status": "proved", "assumptions": []},
        {"status": "conditional", "assumptions": ["symmetric-mul", "symmetric-dp3"]},
        {"status": "conditional", "assumptions": ["symmetric-add", "stable-reads-u0"]},
        {"status": "conditional", "assumptions": ["symmetric-mul_mp111"]},
    ]
    assert coverage(rows, result) == {
        "profile": PROFILE, "conditional_covered": 1, "conditional_remaining": 2,
        "remaining_assumptions": ["stable-reads-u0", "symmetric-mul_mp111"],
    }


@pytest.mark.parametrize("op,x,y,value", [
    ("min", "00000000", "80000000", "80000000"),
    ("max", "00000000", "80000000", "00000000"),
    ("mul", "80000001", "3f800000", "80000000"),  # negative subnormal
    ("add", "7fc12345", "7fc00003", "7fc00000"),
    ("mul", "00000000", "7f800000", "7fc00000"),
    ("min", "7fc00003", "3f800000", "3f800000"),
])
def test_reference_word_encodings_are_nonvacuous(op, x, y, value):
    query = next(l.query for l in lemmas() if l.name == op)
    query = query.partition("(assert (distinct left right))")[0]
    inputs = f"(assert (= bits_x #x{x}))(assert (= bits_y #x{y}))"
    assert solve(query, inputs + f"(assert (= left #x{value}))") == z3.sat
    assert solve(query, inputs + f"(assert (distinct left #x{value}))") == z3.unsat


def test_a_tie_rule_permitted_by_d3d11_can_break_bit_symmetry():
    query = next(l.query for l in lemmas() if l.name == "min")
    query = query.replace("(ite (or (fp.isNegative a) (fp.isNegative b)) negative positive)", "a")
    assert solve(query, "(assert (= bits_x #x00000000))(assert (= bits_y #x80000000))") == z3.sat


def test_derived_proof_needs_the_fused_product_lemma():
    query = next(l.query for l in lemmas() if l.name == "dp3")
    query = "\n".join(line for line in query.splitlines() if not line.endswith("; fma"))
    assert solve(query) == z3.sat


def test_cvc5_confirms_every_lemma_and_checks_the_derived_proofs():
    pytest.importorskip("cvc5")
    result = prove_laws(cross_check=True)
    for row in result["lemmas"].values():
        assert row["cross_check"]["solver_result"] == "unsat"
        assert row["cross_check"]["checked"] == bool(row["requires"])
