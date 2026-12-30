"""Discharge the arithmetic premises under one explicit binary32 policy.

These are reusable theorems about operations, not a simulator. The shader
queries quantify over all shared implementations satisfying the selected
laws. Proving those laws for a concrete profile provides one such model.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

import z3

from ..publish import publish_new
from ..reconstruct import ToolchainError
from . import crosscheck
from .solver import refutation


PROFILE = "binary32-rne-ftz-v1"
POLICY = (
    "Binary32 with round-to-nearest, ties-to-even. Flush subnormal arithmetic inputs "
    "and results to signed zero. Encode every arithmetic NaN as 0x7fc00000. "
    "Min and max select the number over NaN and resolve mixed zeros to -0 and +0, "
    "respectively. Both programs use the same fused or split multiply-add at each "
    "step. Dot products accumulate from x to w."
)

_PREFIX = """; Binary32 reference arithmetic. Search all input and result words.
(set-logic QF_FPBV)
(define-sort F () (_ FloatingPoint 8 24))
(define-sort W () (_ BitVec 32))
(define-fun positive () F (_ +zero 8 24))
(define-fun negative () F (_ -zero 8 24))
(define-fun flush ((x F)) F
  (ite (fp.isSubnormal x) (ite (fp.isNegative x) negative positive) x))

; Structural equality on SMT floating-point values distinguishes the two
; zeros. Each non-NaN result therefore has exactly one binary32 encoding.
(define-fun encodes ((bits W) (value F)) Bool
  (ite (fp.isNaN value) (= bits #x7fc00000) (= ((_ to_fp 8 24) bits) value)))
"""

_PRIMITIVES = {
    "add": "(fp.add RNE a b)",
    "mul": "(fp.mul RNE a b)",
    "fma": "(fp.fma RNE a b c)",
    "min": """(ite (fp.isNaN a) b (ite (fp.isNaN b) a
    (ite (and (fp.isZero a) (fp.isZero b))
      (ite (or (fp.isNegative a) (fp.isNegative b)) negative positive)
      (ite (fp.lt a b) a b))))""",
    "max": """(ite (fp.isNaN a) b (ite (fp.isNaN b) a
    (ite (and (fp.isZero a) (fp.isZero b))
      (ite (and (fp.isNegative a) (fp.isNegative b)) negative positive)
      (ite (fp.lt a b) b a))))""",
}


@dataclass(frozen=True)
class Lemma:
    name: str
    query: str
    requires: tuple[str, ...] = ()


def _primitive(name: str, formula: str) -> Lemma:
    args = "xyz" if name == "fma" else "xy"
    parameters = " ".join(f"({a} F)" for a in "abc"[:len(args)])
    lines = [_PREFIX, f"(define-fun operation ({parameters}) F\n  (flush {formula}))"]
    for var in args:
        lines.extend([
            f"(declare-const bits_{var} W)",
            f"(define-fun {var} () F (flush ((_ to_fp 8 24) bits_{var})))",
        ])
    for side, order in (("left", args), ("right", "yx" + args[2:])):
        lines.extend([
            f"(declare-const {side} W)",
            f"(assert (encodes {side} (operation {' '.join(order)})))",
        ])
    return Lemma(name, "\n".join([*lines, "(assert (distinct left right))", "(check-sat)", ""]))


def _composition(name: str, width: int) -> Lemma:
    """Instantiate already proved universal facts, then use congruence.

    The addend of an FMA is never permuted. A Boolean per site quantifies
    over fused and split implementations, including mixed dot reductions.
    """
    lines = [
        "; Prerequisites: mul.smt2 and fma.smt2, each for every input word.",
        "(set-logic QF_UFBV)", "(define-sort W () (_ BitVec 32))",
        "(declare-fun mul (W W) W)", "(declare-fun add (W W) W)",
        "(declare-fun fma (W W W) W)",
        "(define-fun mac ((x W) (y W) (z W) (fused Bool)) W",
        "  (ite fused (fma x y z) (add (mul x y) z)))",
    ]
    if name == "mad":
        lines.append("(declare-const z W)")
    for i in range(width):
        x, y = f"x{i}", f"y{i}"
        lines.extend([
            f"(declare-const {x} W)", f"(declare-const {y} W)",
            f"(assert (= (mul {x} {y}) (mul {y} {x}))) ; mul",
        ])
        if i or name == "mad":
            a, b = (f"left{i-1}", f"right{i-1}") if i else ("z", "z")
            lines.extend([
                f"(declare-const fuse{i} Bool)",
                f"(assert (= (fma {x} {y} {a}) (fma {y} {x} {a}))) ; fma",
            ])
            left, right = f"(mac {x} {y} {a} fuse{i})", f"(mac {y} {x} {b} fuse{i})"
        else:
            left, right = f"(mul {x} {y})", f"(mul {y} {x})"
        lines.extend([
            f"(define-fun left{i} () W {left})",
            f"(define-fun right{i} () W {right})",
        ])
    lines.extend([f"(assert (distinct left{width-1} right{width-1}))", "(check-sat)", ""])
    return Lemma(name, "\n".join(lines), ("mul", "fma"))


def lemmas() -> list[Lemma]:
    return [
        *(_primitive(name, formula) for name, formula in _PRIMITIVES.items()),
        _composition("mad", 1),
        *(_composition(f"dp{n}", n) for n in (2, 3, 4)),
    ]


def _check(lemma: Lemma, timeout_ms: int, cross_check: bool, dest: Path | None, tree: bool) -> dict:
    ctx = z3.Context(proof=True)
    solver = z3.Solver(ctx=ctx)
    solver.set(timeout=timeout_ms)
    solver.from_string(lemma.query.removesuffix("(check-sat)\n"))
    result = solver.check()
    if result != z3.unsat:
        reason = solver.reason_unknown() if result == z3.unknown else "counterexample"
        raise ToolchainError(f"{lemma.name}: FP32 law failed ({reason})")
    proof = refutation(solver)
    record = {
        "requires": list(lemma.requires),
        "solver": f"Z3 {z3.get_version_string()}",
        "solver_result": "unsat", "proof_rule": str(proof.decl()),
        "query_sha256": hashlib.sha256(lemma.query.encode()).hexdigest(),
    }
    if cross_check:
        primitive = lemma.name in _PRIMITIVES
        second = crosscheck.check(lemma.query, timeout_ms, floating_point=primitive)
        if second["solver_result"] != "unsat" or (not primitive and not second["checked"]):
            raise ToolchainError(f"{lemma.name}: cvc5 could not confirm the FP32 law")
        record["cross_check"] = second
    if dest:
        (dest / f"{lemma.name}.smt2").write_bytes(lemma.query.encode())
        if tree:
            refutation_text = (proof.sexpr() + "\n").encode()
            (dest / f"{lemma.name}.proof").write_bytes(refutation_text)
            record["proof_sha256"] = hashlib.sha256(refutation_text).hexdigest()
    return record


def prove_laws(
    *, evidence: Path | None = None, timeout_ms: int = 10000,
    cross_check: bool = False, keep_proof: bool = False,
) -> dict:
    if timeout_ms < 1:
        raise ToolchainError("solver timeout must be positive")
    if keep_proof and not evidence:
        raise ToolchainError("--proof-tree requires --evidence DIR")
    if evidence:
        if evidence.exists() or evidence.is_symlink():
            raise ToolchainError(f"output path already exists: {evidence}")
        evidence.parent.mkdir(parents=True, exist_ok=True)
    records = {}
    with tempfile.TemporaryDirectory(dir=evidence.parent if evidence else None) as temp:
        dest = Path(temp) / "fp32" if evidence else None
        if dest:
            dest.mkdir()
        for lemma in lemmas():
            if not set(lemma.requires).issubset(records):
                raise ValueError(f"unproved prerequisite for {lemma.name}")
            records[lemma.name] = _check(lemma, timeout_ms, cross_check, dest, keep_proof)
        result = {"profile": PROFILE, "policy": POLICY, "lemmas": records}
        if dest and evidence:
            (dest / "laws.json").write_bytes((json.dumps(result, indent=2) + "\n").encode())
            publish_new(dest, evidence)
    return result


def coverage(rows: list[dict], laws: dict) -> dict:
    """Keep the original conditional labels and report what the policy covers."""
    covered = {"symmetric-" + op for op in laws["lemmas"]}
    residual = [
        set(row["assumptions"]) - covered for row in rows if row["status"] == "conditional"
    ]
    return {
        "profile": laws["profile"],
        "conditional_covered": sum(not items for items in residual),
        "conditional_remaining": sum(bool(items) for items in residual),
        "remaining_assumptions": sorted(set().union(*residual)),
    }
