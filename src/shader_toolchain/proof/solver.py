"""Prove a single FXC translation or report precisely where validation stopped."""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass

import z3

from .. import dxbc
from ..reflect import ShaderReflector
from . import crosscheck
from .control import execute
from .diagnostic import diagnose
from .layout import classify_layout
from .premises import check_premises
from .relation import Problem, relate
from .smt import BITFIELDS, Encoding, Query
from .terms import Terms, output_lanes
from .tokens import Unsupported, decode


SUCCESS = frozenset({"dxbc-exact", "program-exact", "proved", "conditional"})
_KNOWN_CHUNKS = {"RDEF", "ISGN", "OSGN", "ISG1", "OSG1", "SFI0", "STAT", "SHEX", "SHDR"}


@dataclass
class Evidence:
    record: dict
    smt2: str = ""
    proof: str = ""
    witness: str = ""
    inlined_sha256: str = ""
    previous: dict | None = None


_local = threading.local()


def _context() -> z3.Context:
    # Native Z3 objects must never cross threads, including when a caller
    # validates the candidate immediately before dispatching it to a device.
    if not hasattr(_local, "context"):
        _local.context = z3.Context(proof=True)
    return _local.context


def refutation(solver: z3.Solver) -> z3.ExprRef:
    """Require a refutation even for goals solved entirely by simplification."""
    tree = solver.proof()
    if not tree.num_args() or not z3.is_false(tree.arg(tree.num_args() - 1)):
        raise RuntimeError("Z3 did not supply a refutation")
    return tree


def _solver(query: Query, timeout_ms: int) -> z3.Solver:
    # solve-eqs can choose different substitutions depending on internal
    # symbol IDs left by earlier queries. Isolate each conditional proof.
    ctx = z3.Context(proof=True) if query.laws else _context()
    simplify = z3.With(z3.Tactic("simplify", ctx=ctx), bv_ite2id=True)
    steps = [simplify]
    if query.laws:
        steps.extend([z3.Tactic("solve-eqs", ctx=ctx), simplify])
    strategy = z3.Then(*steps, z3.Tactic("smt", ctx=ctx), ctx=ctx)
    solver = strategy.solver()
    solver.set(timeout=timeout_ms)
    solver.from_string(query.text)
    return solver


def _promising(query: Query) -> bool:
    """This shortcut only selects a query. The full proof is mandatory."""
    assertion = z3.parse_smt2_string(query.inlined or query.text, ctx=_context())[-1]
    return z3.is_false(z3.simplify(assertion, bv_ite2id=True))


def _choose_query(encoding: Encoding, ordered: Query) -> Query:
    """Avoid extra arithmetic premises, particularly min/max on signed zeros."""
    candidate = encoding.query(symmetry=True)
    if not candidate.laws or _promising(ordered):
        return ordered
    excluded = frozenset({"min", "max"})
    if excluded.intersection(candidate.laws) and not set(candidate.laws) <= excluded:
        alternate = encoding.query(symmetry=True, exclude=excluded)
        if _promising(alternate):
            return alternate
    return candidate


def _prune(encoding: Encoding, query: Query) -> Query:
    if not query.repeated:
        return query
    # Preserve the choices already made about min/max. Other orientations
    # do not change when a site uses its original definition.
    smaller = encoding.query(symmetry=True, exclude=query.excluded, skip_sites=query.repeated)
    return smaller if _promising(smaller) else query


def _countermodel(solver: z3.Solver, encoding: Encoding, query: Query) -> dict:
    model = solver.model()
    mismatches = []
    goals = encoding.problem.goals
    for goal, predicate in zip(goals, solver.assertions()[-1].children(), strict=True):
        if z3.is_true(model.eval(predicate, model_completion=True)):
            a, b = predicate.children()
            mismatches.append({
                "goal": goal.label,
                "original": f"0x{model.eval(a, model_completion=True).as_long():08x}",
                "rebuilt": f"0x{model.eval(b, model_completion=True).as_long():08x}",
            })
            if len(mismatches) == 8:
                break
    inputs = {
        str(key).removeprefix("$input_"): f"0x{model[key].as_long():08x}"
        for key in model if str(key).startswith("$input_")
    }
    return {
        "mismatches": mismatches, "inputs": inputs,
        "differences": diagnose(encoding, query.text, mismatches, model),
    }


def _discharge(
    problem: Problem, record: dict, timeout_ms: int, ordered_only: bool, keep_proof: bool,
) -> Evidence:
    # Congruence is often enough even for bit fields, keeping large loop
    # proofs small. If the coarse query cannot prove equivalence, refine
    # before looking for a counterexample, including after a timeout.
    # Otherwise a timeout witness can assign impossible values to extracts.
    for exact_bitfields in (False, True):
        encoding = Encoding(problem, exact_bitfields=exact_bitfields)
        ordered = encoding.query()
        initial = ordered if ordered_only else _choose_query(encoding, ordered)
        query = _prune(encoding, initial)
        counts = check_premises(ordered, query, len(problem.goals))
        solver = _solver(query, timeout_ms)
        result = solver.check()
        if result == z3.unsat or BITFIELDS.isdisjoint(query.functions):
            break
    if exact_bitfields:
        record["exact_bitfields"] = True
    if counts:
        record["symmetry_instances"] = counts
    assumptions = [f"symmetric-{law}" for law in query.laws]
    prefix = (
        f"; Original DXBC SHA256 {record['original_sha256']}\n"
        f"; Rebuilt DXBC SHA256 {record['rebuilt_sha256']}\n"
    )
    smt2 = prefix + query.standalone()
    record.update({
        "solver": f"Z3 {z3.get_version_string()}",
        "logic": "QF_UFBV",
        "query_sha256": hashlib.sha256(smt2.encode()).hexdigest(),
        "assumptions": assumptions,
        "obligations": len(problem.goals),
        "invariants": sum(g.label.endswith(" step") for g in problem.goals),
        "ssa_values": query.nodes,
        "loops": problem.loops,
        "output_lanes": problem.outputs,
        "quad_calls": problem.quad_calls,
        "memory_events": problem.memory_events,
    })
    record["solver_result"] = str(result)
    proof = ""
    witness = ""
    if result == z3.unsat:
        tree = refutation(solver)
        record["proof_rule"] = str(tree.decl())
        if keep_proof:
            proof = tree.sexpr() + "\n"
        record["status"] = "conditional" if assumptions else "proved"
    elif result == z3.sat:
        record.update({
            "status": "inconclusive",
            "reason": "A model of the abstraction violates an obligation.",
            "countermodel": _countermodel(solver, encoding, query),
        })
        if keep_proof:
            from .witness import from_model

            witness = from_model(smt2, solver)
            record["witness_sha256"] = hashlib.sha256(witness.encode()).hexdigest()
    else:
        reason = solver.reason_unknown()
        record.update({"status": "unknown", "reason": reason})
        if reason == "timeout":
            from .witness import find_witness

            model = find_witness(smt2, problem.goals, timeout_ms)
            if model:
                # Satisfying one closed instance witnesses SAT for the full
                # query. Its failure could never establish UNSAT.
                model.details["differences"] = diagnose(
                    encoding, model.smt2, model.details["mismatches"],
                )
                record.update({
                    "status": "inconclusive", "solver_result": "sat",
                    "general_check": reason, "countermodel": model.details,
                    "witness_sha256": hashlib.sha256(model.smt2.encode()).hexdigest(),
                    "reason": "A checked assignment violates an obligation in the abstraction.",
                })
                return Evidence(record, smt2, witness=model.smt2)
    evidence = Evidence(record, smt2, proof, witness)
    if query.inlined:
        previous = prefix + query.inlined + "(check-sat)\n"
        evidence.inlined_sha256 = hashlib.sha256(previous.encode()).hexdigest()
    if initial is not query and result == z3.unsat:
        # Older exports used the same equations before pruning. Record
        # only regenerated digests and audited counts for replay.
        legacy = prefix + initial.inlined + "(check-sat)\n"
        evidence.previous = {
            "hashes": {
                hashlib.sha256((prefix + initial.standalone()).encode()).hexdigest(),
                hashlib.sha256(legacy.encode()).hexdigest(),
            },
            "assumptions": [f"symmetric-{law}" for law in initial.laws],
            "symmetry_instances": check_premises(ordered, initial, len(problem.goals)),
        }
    return evidence


def verify_bytecodes(
    original: bytes, rebuilt: bytes, *, reflector: ShaderReflector | None = None,
    timeout_ms: int = 5000, ordered_only: bool = False, keep_proof: bool = False,
    cross_check: bool = False,
) -> Evidence:
    """Compare actual DXBC, including the register ABI, before proving the math.

    'proved' is universal in the shared deterministic instruction model.
    'conditional' lists extra assumptions. SAT in the overapproximation is
    not necessarily a device counterexample.
    """
    if timeout_ms < 1:
        raise ValueError("solver timeout must be positive")
    record = {
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "rebuilt_sha256": hashlib.sha256(rebuilt).hexdigest(),
        "assumptions": [],
    }
    try:
        a, b = dxbc.parse(original), dxbc.parse(rebuilt)
        record.update(dxbc.binary_comparison(original, rebuilt))
        reflector = reflector or ShaderReflector()
        differences = reflector.runtime_differences(original, rebuilt)
        if a.chunks.get("SFI0") != b.chunks.get("SFI0"):
            differences.append("feature flags")
        if differences:
            record.update({"status": "interface-changed", "abi_differences": differences})
            return Evidence(record)
        if record["dxbc_exact"]:
            return Evidence({**record, "status": "dxbc-exact"})
        if extra := (a.chunks.keys() | b.chunks.keys()) - _KNOWN_CHUNKS:
            raise Unsupported(f"unmodeled chunks: {sorted(extra)}")
        if record["program_exact"]:
            return Evidence({**record, "status": "program-exact"})

        left, right = decode(a), decode(b)
        if left.declarations != right.declarations:
            raise Unsupported("external program declarations differ")
        labels = output_lanes(reflector.abi(original, include_bindings=True)["outputs"])
        terms = Terms()
        before = execute(terms, left, "original", labels)
        after = execute(terms, right, "rebuilt", labels)
        problem = relate(terms, before, after, labels)
        evidence = _discharge(problem, record, timeout_ms, ordered_only, keep_proof)
        if cross_check and keep_proof and evidence.witness:
            # A second SAT result on a *closed* query checks this particular
            # assignment. It can never count as a proof of equivalence.
            try:
                record["witness_cross_check"] = crosscheck.check(evidence.witness, timeout_ms)
            except (RuntimeError, ValueError) as error:
                record["witness_cross_check"] = {"checked": False, "reason": str(error)}
        if cross_check and record["status"] in SUCCESS:
            try:
                second = crosscheck.check(evidence.smt2, timeout_ms)
            except (RuntimeError, ValueError) as error:
                second = {"checked": False, "reason": str(error)}
            record["cross_check"] = second
            if not second["checked"]:
                record["status"] = "unconfirmed"
                record["reason"] = "Independent check failed: " + second.get(
                    "reason", second.get("solver_result", "incomplete cvc5 proof")
                )
        if record["status"] == "proved" and set(record["changed_chunks"]) <= {a.program_tag, "STAT"}:
            if layout := classify_layout(a, b, left, right):
                record["layout"] = layout
        return evidence
    except Unsupported as error:
        return Evidence({**record, "status": "unsupported", "reason": str(error)})
