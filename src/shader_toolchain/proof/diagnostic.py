"""Locate differing SSA inputs in a satisfying assignment, after solving.

Read word values from the actual SMT definitions, including mask lowering and
loop substitutions. Only diagnostics use this traversal. It does not decide
equivalence, select premises, alter the query or constrain either solver.
"""

from __future__ import annotations

import z3

from .relation import Goal, Problem, swap
from .smt import Encoding
from .terms import Terms


def _word(bits: int) -> str:
    return f"0x{bits:08x}"


def _assignment(
    encoding: Encoding, text: str, model: z3.ModelRef | None,
) -> tuple[dict[int, str], dict[int, int]]:
    """Evaluate definitions in batches without depending on Z3's printed model."""
    problem = encoding.problem
    names: dict[int, str] = {}
    for i in encoding.live:
        op, args = problem.terms.nodes[i]
        if i in problem.substitutions:
            names[i] = names[problem.substitutions[i]]
        else:
            names[i] = f"v{i}" if args else op

    # define-fun does not add a model declaration. Parse an extra reference
    # to each term, in the same context. These expressions are never asserted.
    # Batching shares Z3's evaluation of common subexpressions within a block.
    references = []
    size = 128
    for start in range(0, len(encoding.live), size):
        block = encoding.live[start:start + size]
        symbols = " ".join(names[i] for i in block)
        value = symbols if len(block) == 1 else f"(concat {symbols})"
        references.append(f"(assert (= {value} (_ bv0 {len(block) * 32})))")
    ctx = model.ctx if model is not None else z3.Context()
    program = text.removesuffix("(check-sat)\n") + "\n" + "\n".join(references)
    expressions = z3.parse_smt2_string(program, ctx=ctx)
    words = {}
    for block_index, start in enumerate(range(0, len(encoding.live), size)):
        packed = expressions[len(expressions) - len(references) + block_index].arg(0)
        if model is None:  # Closed, already-checked witness after a timeout.
            result = z3.simplify(packed)
        else:
            result = model.eval(packed, model_completion=True)
        if not z3.is_bv_value(result):
            return {}, {}
        bits = result.as_long()
        for i in reversed(encoding.live[start:start + size]):
            words[i] = bits & 0xFFFFFFFF
            bits >>= 32
    return names, words


def _follow(
    terms: Terms, goal: Goal, words: dict[int, int],
) -> tuple[int, int, int, str]:
    """Follow one unequal operand at a time. Stop at a changed operation,
    a changed leaf, or an exact operand reversal in the model. A select
    with equal decisions can only differ through the selected arm.
    """
    left, right = goal.left, goal.right
    hops = 0
    while True:
        op, a = terms.nodes[left]
        other, b = terms.nodes[right]
        if not a and not b:
            return left, right, hops, "leaf"
        if op != other or len(a) != len(b):
            return left, right, hops, "operation"
        av = tuple(words[i] for i in a)
        bv = tuple(words[i] for i in b)
        if av == swap(op, bv) and av != bv:
            return left, right, hops, "order"
        if op in ("mul", "mad") and av[2:] == bv[2:]:
            # -x*y and x*-y can select different NaN signs and payloads.
            # Keep the multiply visible instead of comparing x with y.
            flipped = (av[0] ^ 0x80000000, av[1] ^ 0x80000000)
            if bv[:2] in (flipped, flipped[::-1]):
                return left, right, hops, "factor-signs"
        if op == "select":
            if bool(av[0]) != bool(bv[0]):
                index = 0
            else:
                index = 1 if av[0] else 2
            x, y = a[index], b[index]
        else:
            unequal = [(i, j) for i, j in zip(a, b, strict=True) if words[i] != words[j]]
            if not unequal:
                return left, right, hops, "definition"
            x, y = unequal[0]
        if not terms.nodes[x][1] and not terms.nodes[y][1]:
            # Keep the instruction for changed inputs and literals. Both
            # operand values are displayed next to their consuming site.
            return left, right, hops, "operand"
        left, right = x, y
        hops += 1


def diagnose(
    encoding: Encoding, text: str, mismatches: list[dict], model: z3.ModelRef | None = None,
) -> list[dict]:
    """Suggest one source of differing words per failing goal in this model."""
    if not mismatches:
        return []
    p = encoding.problem
    try:
        names, words = _assignment(encoding, text, model)
    except z3.Z3Exception:
        # A failed diagnostic must leave the existing SAT result intact.
        return []
    if not words:
        return []

    def node(i: int) -> dict:
        op, args = p.terms.nodes[i]
        result: dict = {
            "name": names[i], "word": _word(words[i]), "op": op,
            "operands": [{"name": names[j], "word": _word(words[j])} for j in args],
        }
        site = p.terms.origins[i]
        if site and args:
            result.update(side=site[0], offset=site[1])
        return result

    targets = {(m["goal"], m["original"], m["rebuilt"]) for m in mismatches}
    pairs = []
    for index, goal in enumerate(p.goals):
        key = goal.label, _word(words[goal.left]), _word(words[goal.right])
        if key not in targets:
            continue
        targets.remove(key)
        a, b, depth, kind = _follow(p.terms, goal, words)
        if words[a] != words[b]:
            pairs.append({
                "goal": goal.label, "index": index, "kind": kind, "steps": depth,
                "left": node(a), "right": node(b),
            })
    return pairs


def difference_hint(record: dict) -> str:
    """Keep terminal output concise even for a shader with many output lanes."""
    differences = record.get("countermodel", {}).get("differences", [])
    if not differences:
        return ""
    pair = differences[0]

    def location(node: dict) -> str:
        site = f" ({node['side']} DWORD {node['offset']})" if "offset" in node else ""
        return node["op"] + site

    return f"{pair['goal']} | {location(pair['left'])} vs {location(pair['right'])}"
