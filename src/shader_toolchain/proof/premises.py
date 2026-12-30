"""Check the exact delta from ordered semantics to a conditional query.

This little checker works on the serialized formulas, independently of
value numbering and the encoder's operand-swap code. Its only accepted
change is an instance of one of the arithmetic symmetry schemas.
"""

from __future__ import annotations

import re
from collections import Counter

from .smt import Query
from .tokens import Unsupported


# Index into the original argument list. In particular MAD keeps its
# addend, and a dot product never exchanges individual vector components.
_PERMUTATIONS = {
    "add": (1, 0), "mul": (1, 0), "min": (1, 0), "max": (1, 0),
    "mad": (1, 0, 2),
    "dp2": (2, 3, 0, 1),
    "dp3": (3, 4, 5, 0, 1, 2),
    "dp4": (4, 5, 6, 7, 0, 1, 2, 3),
}
_BLOCK = re.compile(
    r"^\(declare-const (v\d+) W\)\n"
    r"\(assert \(= \1 \(f_(\w+) ([^()\n;]+)\)\)\) ; symmetry of \2 at \1, oriented by v\d+\n"
    r"\(assert \(= \1 \(f_\2 ([^()\n;]+)\)\)\) ; definition$",
    re.MULTILINE,
)
_HEADER = re.compile(r"^; Requires symmetric (\w+)\n", re.MULTILINE)
_ASSERT = re.compile(r"\(\s*assert\b")


def check_premises(ordered: Query, selected: Query, goals: int) -> dict[str, int]:
    """Erase each checked instance. Require the exact ordered query back."""
    if (
        ordered.laws or goals < 1 or len(_ASSERT.findall(ordered.text)) != 1
        or ordered.text.count("\n(assert (or\n") != 1
        or ordered.text.count("\n  (distinct ") != goals
    ):
        raise Unsupported("unexpected assertions in ordered proof")
    if ordered is selected:
        return {}
    counts: Counter[str] = Counter()

    def erase(match: re.Match[str]) -> str:
        name, op, swapped, raw = match.groups()
        base = re.sub(r"_mp[0-9]+$", "", op)
        indices = _PERMUTATIONS.get(base)
        args = raw.split()
        if (
            not indices or len(args) != len(indices)
            or [args[i] for i in indices] != swapped.split()
        ):
            raise Unsupported(f"invalid {op} symmetry at {name}")
        counts[op] += 1
        return f"(define-fun {name} () W (f_{op} {raw}))"

    recovered = _BLOCK.sub(erase, selected.text)
    if (
        tuple(sorted(counts)) != selected.laws
        or tuple(_HEADER.findall(recovered)) != selected.laws
        or _HEADER.sub("", recovered) != ordered.text
    ):
        raise Unsupported("arithmetic premises do not recover the ordered proof")
    return dict(sorted(counts.items()))
