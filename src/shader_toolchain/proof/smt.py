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
BITFIELDS = frozenset({"ubfe", "ibfe", "bfi"})


def _bitfield(op: str, a: tuple[str, ...]) -> str:
    """SM5 bit fields, including zero width and fields crossing the MSB."""
    width = f"(bvand {a[0]} #x0000001f)"
    offset = f"(bvand {a[1]} #x0000001f)"
    if op == "ibfe":
        # Moving the sign bit down first covers a field that runs past
        # bit 31. Then extend the requested field. SMT shifts by 32 are
        # defined, so width zero clears the word before sign extension.
        pad = f"(bvadd #x00000020 (bvneg {width}))"
        signed = f"(bvashr {a[2]} {offset})"
        return f"(bvashr (bvshl {signed} {pad}) {pad})"
    low = f"(bvadd (bvshl #x00000001 {width}) {_ONES})"
    if op == "ubfe":
        return f"(bvand (bvlshr {a[2]} {offset}) {low})"
    mask = f"(bvshl {low} {offset})"
    inserted = f"(bvand (bvshl {a[2]} {offset}) {mask})"
    return f"(bvor {inserted} (bvand {a[3]} (bvnot {mask})))"


@dataclass(frozen=True, slots=True)
class _Predicate:
    atom: str
    negated: bool = False

    def inverse(self) -> _Predicate:
        return _Predicate(self.atom, not self.negated)

    def text(self) -> str:
        return f"(not {self.atom})" if self.negated else self.atom

    def select(self, yes: str, no: str) -> str:
        if self.negated:
            yes, no = no, yes
        return f"(ite {self.atom} {yes} {no})"


class _Masks:
    """Keep the Bool and BV32 views of comparison results together.

    Testing an arbitrary word for nonzero does NOT turn that word into a
    mask. Only comparisons and closed operations on known masks guarantee
    the exact bit pattern 0 or 0xffffffff. Keep both definitions in the
    proof file so selects need no reasoning about individual bits.
    """

    def __init__(self, definitions: list[str]):
        self.definitions = definitions
        self.known: dict[str, _Predicate] = {}

    def _test(self, word: str) -> _Predicate:
        return self.known.get(word) or _Predicate(f"(distinct {word} {_ZERO})")

    def _define(self, name: str, expression: str) -> _Predicate:
        predicate = "p" + name[1:]
        self.definitions.append(f"(define-fun {predicate} () Bool {expression})")
        return _Predicate(predicate)

    def _predicate(
        self, name: str, op: str, a: tuple[str, ...], functions: dict[str, int],
    ) -> _Predicate | None:
        if op in ("ieq", "ine") and _ZERO in a:
            test = self._test(a[1] if a[0] == _ZERO else a[0])
            return test if op == "ine" else test.inverse()
        if op in _COMPARISONS:
            return self._define(name, f"({_COMPARISONS[op]} {a[0]} {a[1]})")
        if op in ("eq", "ne", "ge", "lt"):
            # Floating equality is symmetric but is not bit equality. NE
            # complements EQ, whereas GE and LT both fail on unordered inputs.
            func = "float_eq" if op in ("eq", "ne") else op
            functions[func] = 2
            test = self._define(name, f"(distinct (f_{func} {a[0]} {a[1]}) {_ZERO})")
            return test.inverse() if op == "ne" else test
        if op == "not" and a[0] in self.known:
            return self.known[a[0]].inverse()
        if op in ("and", "or") and a[0] in self.known and a[1] in self.known:
            x, y = self.known[a[0]], self.known[a[1]]
            if x.negated and y.negated:
                other = "or" if op == "and" else "and"
                return self._define(name, f"({other} {x.atom} {y.atom})").inverse()
            return self._define(name, f"({op} {x.text()} {y.text()})")
        return None

    def expression(self, name: str, op: str, a: tuple[str, ...], functions: dict[str, int]) -> str:
        if test := self._predicate(name, op, a, functions):
            self.known[name] = test
            return test.select(_ONES, _ZERO)
        if op == "select":
            return self._test(a[0]).select(a[1], a[2])
        if op == "and":
            if a[0] in self.known:
                return self.known[a[0]].select(a[1], _ZERO)
            if a[1] in self.known:
                return self.known[a[1]].select(a[0], _ZERO)
        return _expression(op, a, functions)


def _expression(op: str, a: tuple[str, ...], functions: dict[str, int]) -> str:
    """Only total, exact word operations are reduced. Leave the rest opaque."""
    if op in _BINARY:
        return f"({_BINARY[op]} {a[0]} {a[1]})"
    if op in _SHIFTS:
        return f"({_SHIFTS[op]} {a[0]} (bvand {a[1]} #x0000001f))"
    if op in _MINMAX:
        return f"(ite ({_MINMAX[op]} {a[0]} {a[1]}) {a[0]} {a[1]})"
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
    if functions.setdefault(op, len(a)) != len(a):
        raise Unsupported(f"inconsistent arity for {op}")
    return f"(f_{op} {' '.join(a)})"


@dataclass(frozen=True)
class Query:
    text: str
    laws: tuple[str, ...]
    nodes: int
    functions: tuple[str, ...]
    # For choosing premises and recognizing earlier evidence only. Both
    # solvers receive the explicit equations in text.
    inlined: str = ""
    repeated: frozenset[int] = frozenset()
    excluded: frozenset[str] = frozenset()

    def standalone(self) -> str:
        return self.text + "(check-sat)\n"


class Encoding:
    def __init__(self, problem: Problem, *, exact_bitfields: bool = False):
        self.problem = problem
        self.exact_bitfields = exact_bitfields
        self.live = dependencies(
            problem.terms, problem.goals,
            {key: (value,) for key, value in problem.substitutions.items()},
        )
        self.ranks = _numbers(problem.terms, self.live, problem.substitutions, {})

    def query(
        self, *, symmetry: bool = False, exclude: frozenset[str] = frozenset(),
        skip_sites: frozenset[int] = frozenset(),
    ) -> Query:
        p = self.problem
        definitions, claims = [], []
        masks = _Masks(definitions)
        functions: dict[str, int] = {}
        names: dict[int, str] = {}
        laws = set()
        orientations = {}
        swapped: dict[int, list[int]] = {}
        inlined = {}
        previous_site = None
        for i in self.live:
            op, operands = p.terms.nodes[i]
            site = p.terms.origins[i]
            if site != previous_site and not op.startswith("#x"):
                definitions.append(f"; {site[0]} DWORD {site[1]}" if site else "; join")
                previous_site = site
            if i in p.substitutions:
                names[i] = names[p.substitutions[i]]
                role = "invariant" if op.startswith("$phi_") else "matched response"
                definitions.append(f"; {role} {op} = {names[i]}")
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
                if self.exact_bitfields and op in BITFIELDS:
                    raw = _bitfield(op, args)
                else:
                    raw = masks.expression(f"v{i}", op, args, functions)
                names[i] = f"v{i}"
                if (
                    symmetry and op not in exclude and op.partition("_mp")[0] not in exclude
                    and (other := swap(op, operands))
                ):
                    # The rank merely chooses an orientation. The actual
                    # symmetry equation is an explicit SMT hypothesis, never
                    # a conclusion drawn from the ranks of the inputs.
                    order = tuple(self.ranks[a] for a in operands)
                    reverse = tuple(self.ranks[a] for a in other)
                    if order != reverse and (op, reverse) in orientations:
                        if i in skip_sites:
                            definitions.append(f"(define-fun v{i} () W {raw})")
                            continue
                        flipped = tuple(names[a] for a in other)
                        expression = _expression(op, flipped, functions)
                        # The FP32 lemmas do not cover minimum precision.
                        laws.add(op)
                        earlier = orientations[op, reverse]
                        swapped.setdefault(earlier, []).append(i)
                        note = f"; symmetry of {op} at v{i}, oriented by v{earlier}"
                        inlined[len(definitions)] = (
                            f"(assert (= {raw} {expression})) {note}\n"
                            f"(define-fun v{i} () W {expression})"
                        )
                        # The ordered definition stays in the query. A solver
                        # may substitute the first equation for efficiency,
                        # but dropping the hypothesis restores the raw DAG.
                        definitions.append(
                            f"(declare-const v{i} W)\n"
                            f"(assert (= v{i} {expression})) {note}\n"
                            f"(assert (= v{i} {raw})) ; definition"
                        )
                        continue
                    else:
                        orientations.setdefault((op, order), i)
                definitions.append(f"(define-fun v{i} () W {raw})")

        for goal in p.goals:
            claims.append(f"  (distinct {names[goal.left]} {names[goal.right]}) ; {goal.label}")
        header = [
            "; SM5 translation validation. UNSAT proves all listed obligations.",
            "; Free words include every input, environment response and arbitrary loop state.",
            *(f"; Requires symmetric {op}" for op in sorted(laws)),
            "(set-logic QF_UFBV)", "(define-sort W () (_ BitVec 32))",
            *(f"(declare-fun f_{op} ({' '.join(['W'] * n)}) W)" for op, n in functions.items()),
        ]
        footer = [
            "; Is any output, event, or induction obligation different?",
            "(assert (or", *claims, "))", "",
        ]
        text = "\n".join([*header, *definitions, *footer])
        preview = ""
        if inlined:
            for index, pair in inlined.items():
                definitions[index] = pair
            preview = "\n".join([*header, *definitions, *footer])
        # If both programs independently use both operand orders, a global
        # orientation can propose two needless equations. Repeated matches
        # identify candidates for removal, never proof of redundancy.
        repeated = frozenset(i for group in swapped.values() if len(group) > 1 for i in group)
        return Query(
            text, tuple(sorted(laws)), len(self.live), tuple(functions), preview, repeated, exclude,
        )
