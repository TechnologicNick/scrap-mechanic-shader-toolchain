"""Isolate the last alpha max in a glass comparison or a one-swap control.

The other premises stay fixed. A concrete interpretation of the abstract
operators proves that the two signed-zero hypotheses are jointly possible
in this model. It does not describe the rest of a physical GPU.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import z3

from ..dxbc import parse
from ..reconstruct import ToolchainError
from . import crosscheck
from .control import execute
from .premises import _BLOCK
from .smt import Query
from .solver import Evidence, _solver, refutation
from .terms import Terms
from .tokens import decode
from .witness import instantiate


def frame_first_max(bytecode: bytes) -> int | None:
    """Select the glass family whose two alphas use max(frame, opacity).

    Follow the final SSA values through copies and register packing. A max
    on RGB or on an unrelated texture is not a suitable regression control.
    """
    terms = Terms()
    outputs = execute(terms, decode(parse(bytecode)), "original", {"o0.w": "a", "o1.w": "b"}).outputs
    value = outputs.get("o0.w")
    if value is None or value != outputs.get("o1.w"):
        return None
    op, args = terms.nodes[value]
    origin = terms.origins[value]
    if (origin and op == "max" and len(args) == 2
            and bool(re.fullmatch(r"sample_l_\w+_s11__t15_3", terms.nodes[args[0]][0]))
            and terms.nodes[args[1]][0] == "sat"):
        return origin[1]
    return None


def alpha_premise(proof: Evidence) -> str | None:
    """Find a single swapped max that directly feeds both render targets."""
    if "symmetric-max" not in proof.record.get("assumptions", ()):
        return None
    goals = re.findall(
        r"^  \(distinct (v\d+) (v\d+)\) ; output SV_TARGET([01])\.w$", proof.smt2, re.MULTILINE,
    )
    if len(goals) != 2 or {goal[2] for goal in goals} != {"0", "1"} or goals[0][:2] != goals[1][:2]:
        return None
    before, after, _ = goals[0]
    if f"; symmetry of max at {after}, oriented by {before}\n" in proof.smt2:
        return after
    return None


def _definition(query: str, name: str) -> str:
    match = re.search(rf"^\(define-fun {name} \(\) W \(([^()\n]+)\)\)$", query, re.MULTILINE)
    if not match:
        raise ToolchainError(f"missing glass SSA definition for {name}")
    return match[1]


def _witness(text: str, sample: str) -> str:
    """Choose one total function for each opaque operation, for SAT only."""
    def body(name: str, arity: int, index: int) -> str:
        # Only the two specified max responses matter. Define the function
        # on all other pairs too, preserving congruence at repeated calls.
        if name == "f_max":
            return "(ite (and (= x0 #x00000000) (= x1 #x80000000)) #x80000000 #x00000000)"
        return "#x80000000" if name == sample else "#x00000000"

    return instantiate(text, 0, interpret=body)[0]


def _queries(proof: Evidence, site: str, *, control: bool = False) -> tuple[dict, dict[str, str]]:
    text = proof.smt2
    matches = [m for m in _BLOCK.finditer(text) if m[1] == site and m[2] == "max"]
    if len(matches) != 1 or proof.record["status"] != "conditional":
        raise ToolchainError("expected one conditional glass max premise")
    swap, = matches
    direction = re.search(r"oriented by (v\d+)\n", swap[0])
    if not direction:
        raise ToolchainError("missing glass max counterpart")
    original = direction[1]
    frame, opacity = swap[3].split()
    if swap[4] != f"{opacity} {frame}":
        raise ToolchainError("glass max does not swap the two sources")
    other = _definition(text, original).split()
    sample = _definition(text, frame).split()[0]
    if (len(other) != 3 or other[0] != "f_max"
            or not re.fullmatch(r"f_sample_l_\w+_s11__t15_3", sample)
            or not _definition(text, opacity).startswith("f_sat ")):
        raise ToolchainError("expected a frame alpha sample and saturated opacity at the max")

    # Remove just the symmetry assertion. Keep the actual FXC definition
    # and every other equation, including the other max if present.
    _, premise, _ = swap[0].splitlines()
    prefix, end = text.replace(premise + "\n", "", 1).split("(assert (or\n")
    goals = end.removesuffix("))\n(check-sat)\n").splitlines()
    outputs = [f"  (distinct {original} {site}) ; output SV_TARGET{i}.w" for i in (0, 1)]
    rest = [goal for goal in goals if goal not in outputs]
    if (len(goals) != proof.record["obligations"] or not all(g.startswith("  (distinct ") for g in goals)
            or any(goals.count(goal) != 1 for goal in outputs)):
        raise ToolchainError("glass max does not feed both alpha goals directly")
    comment = f"; Retain all premises except the max symmetry equation at {site}.\n"
    if "; symmetry of max at " not in prefix:
        prefix = prefix.replace("; Requires symmetric max\n", "")

    def query(hypotheses: str, differences: list[str]) -> str:
        return (comment + prefix + hypotheses + "(assert (or\n" + "\n".join(differences)
                + "\n))\n(check-sat)\n")

    same = [
        f"  (distinct {other[1]} {frame}) ; frame alpha",
        f"  (distinct {other[2]} {opacity}) ; saturated opacity",
    ]
    tie = (
        "; Assume signed zeros and a second-operand tie on precisely this pair.\n"
        f"(assert (= {frame} #x80000000))\n"
        f"(assert (= {opacity} #x00000000))\n"
        "(assert (= (f_max #x80000000 #x00000000) #x00000000))\n"
        "(assert (= (f_max #x00000000 #x80000000) #x80000000))\n"
    )
    left, right = ("FXC", "deliberately swapped copy") if control else ("game", "FXC")
    words = [f"  (distinct {original} #x00000000) ; {left} +0",
             f"  (distinct {site} #x80000000) ; {right} -0"]
    return {
        "query_sha256": proof.record["query_sha256"], "premise": site,
        "original": original, "frame_alpha": frame, "saturated_opacity": opacity,
        "other_obligations": len(rest), "outputs": [line.split("; output ")[1] for line in outputs],
        "remaining_equations": len(list(_BLOCK.finditer(prefix))),
    }, {
        "other-goals": query("", rest + same),
        "signed-zero": query(tie, words),
        "witness": _witness(query(tie, goals), sample),
    }


def explain(
    proof: Evidence, site: str, *, cross_check: bool = False, timeout_ms: int = 10000,
    output: Path | None = None, control: bool = False,
) -> dict:
    """Use only the in-memory result of re-lifting the two binaries."""
    record, queries = _queries(proof, site, control=control)
    record["checks"] = {}
    for name, text in queries.items():
        witness = name == "witness"
        expected = "sat" if witness else "unsat"
        laws = tuple(re.findall(r"^; Requires symmetric (\w+)$", text, re.MULTILINE))
        solver = _solver(Query(text.removesuffix("(check-sat)\n"), laws, 0, ()), timeout_ms)
        result = solver.check()
        if str(result) != expected:
            raise ToolchainError(f"glass {name} expected {expected}, Z3 returned {result}")
        if not witness:
            refutation(solver)
        check = {"solver_result": expected, "query_sha256": hashlib.sha256(text.encode()).hexdigest()}
        if cross_check:
            other = crosscheck.check(text, timeout_ms)
            if other["solver_result"] != expected or not (witness or other["checked"]):
                raise ToolchainError(f"cvc5 did not confirm glass {name}: {other['solver_result']}")
            check["cross_check"] = other
        record["checks"][name] = check
        if output is not None:
            (output / (name + ".smt2")).write_bytes(text.encode())
    return record
