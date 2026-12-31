"""Construct independently replayable witnesses for satisfiable shader queries.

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


def _close(
    query: str, assign: Callable[[str], str], interpret: Callable[[str, int], str],
) -> tuple[str, dict[str, str]]:
    """Close every declaration while preserving the original assertions."""
    inputs = {}
    definitions = dict(_DEFINED.findall(query))

    def constant(match: re.Match[str]) -> str:
        name = match[1]
        if name in definitions:
            return f"(define-fun {name} () W {definitions[name]})"
        word = assign(name)
        if name.startswith("$input_"):
            inputs[name[7:]] = "0x" + word[2:]
        return f"(define-fun {name} () W {word})"

    def function(match: re.Match[str]) -> str:
        name, args = match.groups()
        arity = len(args.split())
        params = " ".join(f"(x{i} W)" for i in range(arity))
        return f"(define-fun {name} ({params}) W {interpret(name, arity)})"

    text = _FUNCTION.sub(function, _WORD.sub(constant, query))
    if "(declare-" in text:
        raise ValueError("unrecognized declaration in witness query")
    return (
        "; Concrete countermodel of the abstraction. This is not a GPU input fixture.\n"
        "; Only declarations differ from the original shader query.\n" + text,
        inputs,
    )


def instantiate(
    query: str, index: int, *, interpret: Callable[[str, int, int], str] = _interpret,
) -> tuple[str, dict[str, str]]:
    """Try a deterministic interpretation when no solver model is available."""
    return _close(
        query, lambda name: _parameter(name, index),
        lambda name, arity: interpret(name, arity, index),
    )


def _extension(rows: dict[tuple[int, ...], int]) -> str:
    """Extend a finite function graph to a total SMT expression.

    Split on an argument that distinguishes keys. Each branch has fewer
    observed inputs. Unobserved tuples can take either branch's value.
    """
    if not rows:
        return _word(0)
    if len(set(rows.values())) == 1:
        return _word(next(iter(rows.values())))
    axes = range(len(next(iter(rows))))
    i = max(axes, key=lambda axis: len({args[axis] for args in rows}))
    values = sorted({args[i] for args in rows})
    pivot = values[len(values) // 2]
    left = {k: v for k, v in rows.items() if k[i] < pivot}
    right = {k: v for k, v in rows.items() if k[i] >= pivot}
    return f"(ite (bvult x{i} {_word(pivot)}) {_extension(left)} {_extension(right)})"


def from_model(query: str, solver: z3.Solver) -> str:
    """Capture the model on all ground applications in the original assertions.

    Solver-specific function defaults can reference auxiliary symbols. Only
    the values at calls in this query matter. Evaluate their arguments and
    results together, then close and recheck the *same* SMT-LIB assertions.
    """
    model = solver.model()
    pending = list(solver.assertions())
    seen = set()
    words = {}
    calls = []
    while pending:
        term = pending.pop()
        if term.get_id() in seen:
            continue
        seen.add(term.get_id())
        args = term.children()
        pending.extend(args)
        if term.decl().kind() == z3.Z3_OP_UNINTERPRETED:
            calls.append((term.decl().name(), term.get_id(), tuple(a.get_id() for a in args)))
            for value in (term, *args):
                words[value.get_id()] = value

    # One evaluation per batch lets Z3 reuse shared subexpressions.
    ids = list(words)
    numbers = {}
    for start in range(0, len(ids), 256):
        block = ids[start:start + 256]
        terms = [words[i] for i in block]
        expr = terms[0] if len(block) == 1 else z3.Concat(*terms)
        packed = model.eval(expr, model_completion=True).as_long()
        for i in reversed(block):
            numbers[i] = packed & 0xFFFFFFFF
            packed >>= 32

    tables: dict[str, dict[tuple[int, ...], int]] = {}
    for name, result, args in calls:
        key = tuple(numbers[i] for i in args)
        table = tables.setdefault(name, {})
        if table.setdefault(key, numbers[result]) != numbers[result]:
            raise RuntimeError("inconsistent function values in solver model")
    closed, _ = _close(
        query, lambda name: _word(tables.get(name, {}).get((), 0)),
        lambda name, arity: _extension(tables.get(name, {})),
    )
    assertions = z3.parse_smt2_string(closed.removesuffix("(check-sat)\n"), ctx=solver.ctx)
    if not z3.is_true(z3.simplify(z3.And(*assertions))):
        raise RuntimeError("saved assignment does not satisfy the shader query")
    return closed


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
