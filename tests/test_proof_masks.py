"""Prove the predicate lowering rules against the direct word definitions."""

from itertools import product

import z3

from shader_toolchain.proof.smt import _Masks


def test_mask_rewrites_hold_for_arbitrary_32_bit_inputs():
    definitions = []
    masks = _Masks(definitions)
    functions = {}
    mismatches = []
    zero = "#x00000000"

    def check(op, args, expected):
        name = f"v{len(mismatches)}"
        value = masks.expression(name, op, args, functions)
        definitions.append(f"(define-fun {name} () W {value})")
        mismatches.append(f"(distinct {name} {expected})")
        return name

    def mask(test):
        return f"(ite {test} #xffffffff {zero})"

    # Comparisons may return either mask. In particular we make no
    # assumption about the floating predicates on NaNs or signed zeros.
    for op, predicate in [
        ("ilt", "(bvslt x y)"), ("ige", "(bvsge x y)"),
        ("ult", "(bvult x y)"), ("uge", "(bvuge x y)"),
        ("ieq", "(= x y)"), ("ine", "(distinct x y)"),
        ("eq", f"(distinct (f_float_eq x y) {zero})"),
        ("ne", f"(= (f_float_eq x y) {zero})"),
        ("lt", f"(distinct (f_lt x y) {zero})"),
        ("ge", f"(distinct (f_ge x y) {zero})"),
    ]:
        check(op, ("x", "y"), mask(predicate))

    def cases(word):
        positive = check("ine", (word, zero), mask(f"(distinct {word} {zero})"))
        negative = check("ieq", (zero, word), mask(f"(= {word} {zero})"))
        return word, positive, negative

    for a, b in product(cases("x"), cases("y")):
        values = [
            a, check("not", (a,), f"(bvnot {a})"),
            check("and", (a, b), f"(bvand {a} {b})"),
            check("or", (a, b), f"(bvor {a} {b})"),
        ]
        for v in values:
            check("select", (v, "z", "w"), f"(ite (= {v} {zero}) w z)")
            check("and", ("z", v), f"(bvand z {v})")
            check("ine", (zero, v), mask(f"(distinct {v} {zero})"))
            check("ieq", (v, zero), mask(f"(= {v} {zero})"))

    solver = z3.Solver()
    solver.from_string("\n".join([
        "(define-sort W () (_ BitVec 32))",
        *(f"(declare-const {name} W)" for name in "xyzw"),
        *(f"(declare-fun f_{name} (W W) W)" for name in ("float_eq", "lt", "ge")),
        *definitions,
        "(assert (or", *mismatches, "))",
    ]))
    assert solver.check() == z3.unsat


def test_nonzero_does_not_mean_all_bits_are_set():
    definitions = []
    masks = _Masks(definitions)
    masks.expression("v1", "ine", ("x", "#x00000000"), {})
    assert masks.expression("v2", "and", ("x", "y"), {}) == "(bvand x y)"
    assert masks.expression("v3", "not", ("x",), {}) == "(bvnot x)"
