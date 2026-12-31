"""Construct small, independently replayable witnesses for difficult SAT queries.

Only negative diagnostics use this restriction. Each free word is assigned
a concrete value and each uninterpreted function a total word expression.
The *entire* original assertion set must simplify to true, including the
symmetry hypotheses. Failure to find a witness never implies equivalence.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from itertools import count

import z3

from .relation import Goal

_FUNCTION = re.compile(r"^\(declare-fun (f_\S+) \(([W ]+)\) W\)$", re.MULTILINE)
_WORD = re.compile(r"^\(declare-const (\S+) W\)$", re.MULTILINE)
_DEFINED = re.compile(r"^\(assert \(= (v\d+) (.*)\)\) ; definition$", re.MULTILINE)


@dataclass
class Witness:
    smt2: str
    details: dict


def _word(value: int) -> str:
    return f"#x{value:08x}"


def _parameter(name: str, index: int) -> str:
    # A stable assignment for each symbol across processes and solver versions.
    return "#x" + hashlib.sha256(f"{name}{index}".encode()).hexdigest()[:8]


def _interpret(name: str, arity: int, index: int) -> str:
    """A small family of affine maps of rotated words. Equal weights on
    exchangeable arguments preserve the symmetry premises by construction."""
    result = _parameter(name, index)
    for i in range(arity):
        weight = i
        if name in {"f_dp2", "f_dp3", "f_dp4"}:
            weight %= arity // 2
        elif i == 1 and name in {"f_add", "f_mul", "f_min", "f_max", "f_mad", "f_float_eq"}:
            weight = 0
        shift = (weight * 7 + 5) % 32
        result = f"(bvadd {result} ((_ rotate_left {shift}) x{i}))"
    # Comparisons often guard several nested paths. Give both zero and
    # nonzero results a chance, including runs of true range checks.
    if name in {"f_lt", "f_ge", "f_float_eq"}:
        mask = 3 if name == "f_lt" else 1
        result = f"(bvand (bvlshr {result} {_word(index % 32)}) {_word(mask)})"
    return result


def instantiate(
    query: str, index: int, *, interpret: Callable[[str, int, int], str] = _interpret,
) -> tuple[str, dict[str, str]]:
    """Close every declaration while preserving the original assertions."""
    inputs = {}
    definitions = dict(_DEFINED.findall(query))

    def constant(match: re.Match[str]) -> str:
        name = match[1]
        if name in definitions:
            return f"(define-fun {name} () W {definitions[name]})"
        word = _parameter(name, index)
        if name.startswith("$input_"):
            inputs[name[7:]] = "0x" + word[2:]
        return f"(define-fun {name} () W {word})"

    def function(match: re.Match[str]) -> str:
        name, args = match.groups()
        arity = len(args.split())
        params = " ".join(f"(x{i} W)" for i in range(arity))
        return f"(define-fun {name} ({params}) W {interpret(name, arity, index)})"

    text = _FUNCTION.sub(function, _WORD.sub(constant, query))
    if "(declare-" in text:
        raise ValueError("unrecognized declaration in witness query")
    return (
        "; Concrete countermodel of the abstraction. This is not a GPU input fixture.\n"
        "; Only declarations differ from the original shader query.\n" + text,
        inputs,
    )


def find_witness(query: str, goals: list[Goal], timeout_ms: int) -> Witness | None:
    """Search only after the general solver returned unknown.

    No assertions are dropped, normalized away, or weakened. The closed
    expression is checked by Z3 and can also be evaluated in another solver.
    """
    deadline = time.monotonic() + min(timeout_ms, 2000) / 1000
    ctx = z3.Context()
    # Range checks in _interpret sample a different bit at each step. Even
    # one sweep takes 32 assignments. Let the time budget bound the search.
    for index in count():
        if time.monotonic() >= deadline:
            break
        closed, inputs = instantiate(query, index)
        assertions = z3.parse_smt2_string(closed.removesuffix("(check-sat)\n"), ctx=ctx)
        if not z3.is_true(z3.simplify(z3.And(*assertions))):
            continue
        differences = []
        for goal, predicate in zip(goals, assertions[-1].children(), strict=True):
            if z3.is_true(z3.simplify(predicate)):
                left, right = predicate.children()
                differences.append({
                    "goal": goal.label,
                    "original": f"0x{z3.simplify(left).as_long():08x}",
                    "rebuilt": f"0x{z3.simplify(right).as_long():08x}",
                })
                if len(differences) == 8:
                    break
        if differences:
            return Witness(closed, {"inputs": inputs, "mismatches": differences})
    return None
