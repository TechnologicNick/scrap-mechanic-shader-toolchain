"""Emit an independently replayable QF_UFBV counterexample query.

Integer and bit operations use the SM5 word width. Floating point arithmetic,
filtering, conversions and table reads are deterministic uninterpreted
functions of their ordered inputs. Consequently UNSAT covers every common
interpretation, while SAT can be spurious for a particular GPU.
"""

from __future__ import annotations

from dataclasses import dataclass

from .relation import Problem, _numbers, dependencies, swap
from .tokens import Unsupported


_BINARY = {
    "and": "bvand", "or": "bvor", "xor": "bvxor", "iadd": "bvadd",
    "imul": "bvmul", "umul": "bvmul", "udiv": "bvudiv",
}
_COMPARISONS = {
    "ieq": "=", "ine": "distinct", "ilt": "bvslt", "ige": "bvsge",
    "ult": "bvult", "uge": "bvuge",
}
_SHIFTS = {"ishl": "bvshl", "ishr": "bvashr", "ushr": "bvlshr"}
_MINMAX = {"imin": "bvslt", "imax": "bvsgt", "umin": "bvult", "umax": "bvugt"}
_SYMMETRIC = {
    "and", "or", "xor", "ieq", "ine", "eq", "ne", "iadd", "imul", "umul", "imad", "umad",
    *_MINMAX,
}
_ZERO = "#x00000000"
_ONES = "#xffffffff"


def _mask(predicate: str) -> str:
    return f"(ite {predicate} {_ONES} {_ZERO})"


def _expression(op: str, a: tuple[str, ...], functions: dict[str, int]) -> str:
    """Only total, exact word operations are reduced. Leave the rest opaque."""
    if op in _BINARY:
        return f"({_BINARY[op]} {a[0]} {a[1]})"
    if op in _COMPARISONS:
        return _mask(f"({_COMPARISONS[op]} {a[0]} {a[1]})")
    if op in _SHIFTS:
        return f"({_SHIFTS[op]} {a[0]} (bvand {a[1]} #x0000001f))"
    if op in _MINMAX:
        return f"(ite ({_MINMAX[op]} {a[0]} {a[1]}) {a[0]} {a[1]})"
    if op == "select":
        return f"(ite (= {a[0]} {_ZERO}) {a[2]} {a[1]})"
    if op == "fneg":
        return f"(bvxor {a[0]} #x80000000)"
    if op == "fabs":
        return f"(bvand {a[0]} #x7fffffff)"
    if op == "not":
        return f"(bvnot {a[0]})"
    if op == "ineg":
        return f"(bvneg {a[0]})"
    if op in ("imad", "umad"):
        return f"(bvadd (bvmul {a[0]} {a[1]}) {a[2]})"
    if op in ("imul_hi", "umul_hi"):
        ext = "sign_extend" if op == "imul_hi" else "zero_extend"
        return f"((_ extract 63 32) (bvmul ((_ {ext} 32) {a[0]}) ((_ {ext} 32) {a[1]})))"
    if op == "urem":
        return f"(ite (= {a[1]} {_ZERO}) {_ONES} (bvurem {a[0]} {a[1]}))"
    if op in ("eq", "ne"):
        # A symmetric predicate on bit patterns, including both zeros and NaNs.
        # Arguments have already been oriented. Bit equality is incorrect here.
        functions["float_eq"] = 2
        return _mask(f"({'=' if op == 'ne' else 'distinct'} (f_float_eq {a[0]} {a[1]}) {_ZERO})")
    if op in ("lt", "ge"):
        # Ordered comparisons both fail for unordered values. In particular
        # never replace !(a < b) by a >= b.
        functions[op] = 2
        return _mask(f"(distinct (f_{op} {a[0]} {a[1]}) {_ZERO})")
    if functions.setdefault(op, len(a)) != len(a):
        raise Unsupported(f"inconsistent arity for {op}")
    return f"(f_{op} {' '.join(a)})"


@dataclass(frozen=True)
class Query:
    text: str
    laws: tuple[str, ...]
    nodes: int
    functions: tuple[str, ...]

    def standalone(self) -> str:
        return self.text + "(check-sat)\n"


class Encoding:
    def __init__(self, problem: Problem):
        self.problem = problem
        self.live = dependencies(
            problem.terms, problem.goals,
            {key: (value,) for key, value in problem.substitutions.items()},
        )
        self.ranks = _numbers(problem.terms, self.live, problem.substitutions, {})

    def query(self, *, symmetry: bool = False, exclude: frozenset[str] = frozenset()) -> Query:
        p = self.problem
        definitions, claims = [], []
        functions: dict[str, int] = {}
        names: dict[int, str] = {}
        laws = set()
        orientations = set()
        for i in self.live:
            op, operands = p.terms.nodes[i]
            if i in p.substitutions:
                names[i] = names[p.substitutions[i]]
                definitions.append(f"; invariant {op} = {names[i]}")
            elif op.startswith("#x"):
                names[i] = op
            elif op.startswith("$"):
                names[i] = op
                definitions.append(f"(declare-const {op} W)")
            else:
                # Integer commutativity and symmetry of the equality predicate
                # are exact for all words. No floating-point arithmetic here.
                if op in _SYMMETRIC and self.ranks[operands[0]] > self.ranks[operands[1]]:
                    operands = (operands[1], operands[0], *operands[2:])
                args = tuple(names[a] for a in operands)
                raw = _expression(op, args, functions)
                expression = raw
                if symmetry and op.partition("_mp")[0] not in exclude and (other := swap(op, operands)):
                    # The rank merely chooses an orientation. The actual
                    # symmetry equation is an explicit SMT hypothesis, never
                    # a conclusion drawn from the ranks of the inputs.
                    order = tuple(self.ranks[a] for a in operands)
                    reverse = tuple(self.ranks[a] for a in other)
                    if order != reverse and (op, reverse) in orientations:
                        flipped = tuple(names[a] for a in other)
                        expression = _expression(op, flipped, functions)
                        laws.add(op.partition("_mp")[0])
                        definitions.append(f"(assert (= {raw} {expression})) ; symmetry of {op}")
                    else:
                        orientations.add((op, order))
                names[i] = f"v{i}"
                definitions.append(f"(define-fun v{i} () W {expression})")

        for goal in p.goals:
            claims.append(f"  (distinct {names[goal.left]} {names[goal.right]}) ; {goal.label}")
        source = [
            "; SM5 translation validation. UNSAT proves all listed obligations.",
            "; Free words include every input, environment response and arbitrary loop state.",
            *(f"; Requires {item}" for item in p.assumptions),
            *(f"; Requires symmetric {op}" for op in sorted(laws)),
            "(set-logic QF_UFBV)", "(define-sort W () (_ BitVec 32))",
            *(f"(declare-fun f_{op} ({' '.join(['W'] * n)}) W)" for op, n in functions.items()),
            *definitions,
            "; Is any output, event, or induction obligation different?",
            "(assert (or", *claims, "))", "",
        ]
        return Query("\n".join(source), tuple(sorted(laws)), len(self.live), tuple(functions))
