"""Independent SMT-LIB parsing, solving and proof checking with cvc5."""

from __future__ import annotations

import re

from ..reconstruct import ToolchainError


def require_cvc5():
    try:
        import cvc5
    except ImportError as error:
        raise ToolchainError(
            "cvc5 is optional. Run with 'uv run --extra cvc5 sm-shaders ... --cvc5'"
        ) from error
    return cvc5


def _parse(cvc5, solver, smt2: str):
    parser = cvc5.InputParser(solver)
    parser.setStringInput(
        cvc5.InputLanguage.SMT_LIB_2_6, smt2.removesuffix("(check-sat)\n"), "translation",
    )
    symbols = parser.getSymbolManager()
    while not (cmd := parser.nextCommand()).isNull():
        if cmd.getCommandName() not in {
            "set-logic", "define-sort", "declare-fun", "declare-const", "define-fun", "assert",
        }:
            raise ValueError(f"unexpected SMT command {cmd.getCommandName()}")
        if message := cmd.invoke(solver, symbols):
            raise ValueError(f"cvc5 rejected the generated query: {message}")
    return symbols.getDeclaredTerms()


_BINDING = re.compile(
    r"^\(declare-const (v\d+) W\)\n"
    r"\(assert \(= \1 (\(f_\w+ [^()\n;]+\))\)\) (?=; symmetry of )",
    re.MULTILINE,
)


def _bind(smt2: str) -> tuple[str, int]:
    # Offer the solver an SSA definition for an equality it would otherwise
    # have to rediscover. The ordered equation remains a separate assertion.
    return _BINDING.subn(r"(define-fun \1 () W \2) ", smt2)


def _same_assertions(cvc5, manager, original, proposed) -> None:
    """Compare the two cvc5 ASTs under a bijection of identically named symbols."""
    def terms(parsed):
        solver, declared = parsed
        # getAssertions includes the equalities introduced by define-fun.
        # Only the declaration list differs between the two parses.
        assertions = solver.getAssertions()
        names = list(declared)
        names.extend(t[0] for t in assertions if t.getKind() == cvc5.Kind.EQUAL and t[0].hasSymbol())
        by_name = {v.getSymbol(): v for v in names}
        if len(by_name) != len(set(names)) or len(assertions) < 2:
            raise ValueError("unexpected symbols or assertions in cvc5 input")
        return manager.mkTerm(cvc5.Kind.AND, *assertions), by_name

    before, left = terms(original)
    after, right = terms(proposed)
    if left.keys() != right.keys() or any(v.getSort() != right[k].getSort() for k, v in left.items()):
        raise ValueError("cvc5 binding changed the input signature")
    # Simultaneous renaming only. No simplification, solver query, or use of
    # the proposed symmetry laws is needed to compare these terms.
    if before.substitute(list(left.values()), [right[k] for k in left]) != after:
        raise ValueError("cvc5 binding changed the assertion list")


def check(smt2: str, timeout_ms: int, *, floating_point: bool = False) -> dict:
    """Check a *regenerated* query. Never execute commands from a downloaded file."""
    cvc5 = require_cvc5()
    manager = cvc5.TermManager()
    solver = cvc5.Solver(manager)
    solver.setOption("tlimit-per", str(timeout_ms))
    # cvc5's FP rewrites can contain trust steps. Use its independent
    # decision procedure on the FP lemmas and make no proof-checking claim
    # there. Every shader query itself is QF_UFBV and always uses strict mode.
    strict = {
        "proof-mode": "full-proof-strict",
        "check-proofs": "true",
        "proof-check": "lazy",
        "check-proofs-complete": "true",
        "proof-allow-trust": "false",
        "proof-granularity": "dsl-rewrite-strict",
        # Keep parameterized helpers (the FP32 MAC lemma) in the lambda
        # form returned by getAssertions instead of a quantified restatement.
        "proof-define-fun-quant": "false",
    }
    if not floating_point:
        for name, value in strict.items():
            solver.setOption(name, value)

    text, count = _bind(smt2) if not floating_point else (smt2, 0)
    declared = _parse(cvc5, solver, text)
    if count:
        reference = cvc5.Solver(manager)
        inputs = _parse(cvc5, reference, smt2)
        _same_assertions(cvc5, manager, (reference, inputs), (solver, declared))

    result = solver.checkSat()
    record = {
        "solver": "cvc5 " + solver.getVersion().decode("ascii"),
        "solver_result": str(result),
        "checked": False,
        **({"verified_bindings": count} if count else {}),
    }
    if not result.isUnsat() or floating_point:
        return record

    # FULL proofs discharge the definitions and assertions with SCOPE. Check
    # the conclusion inside those scopes and reject trust placeholders even
    # if a particular build of the solver accepts them.
    rule = cvc5.ProofRule
    proof, = solver.getProof()
    conclusion = proof
    assertions = set(solver.getAssertions())
    while conclusion.getRule() == rule.SCOPE:
        if not assertions.issuperset(conclusion.getArguments()):
            raise ValueError("cvc5 proof used an assumption outside the input")
        conclusion, = conclusion.getChildren()
    if conclusion.getResult() != manager.mkFalse():
        raise ValueError("cvc5 proof does not conclude false")
    seen = set()
    pending = [proof]
    forbidden = {rule.TRUST, rule.TRUST_THEORY_REWRITE, rule.UNKNOWN}
    while pending:
        step = pending.pop()
        if step in seen:
            continue
        if step.getRule() in forbidden:
            raise ValueError(f"incomplete cvc5 proof at {step.getRule()}")
        seen.add(step)
        pending.extend(step.getChildren())
    return {**record, "checked": True, "proof_nodes": len(seen)}
