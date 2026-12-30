"""Independent SMT-LIB parsing, solving and proof checking with cvc5."""

from __future__ import annotations

from ..reconstruct import ToolchainError


def require_cvc5():
    try:
        import cvc5
    except ImportError as error:
        raise ToolchainError(
            "cvc5 is optional. Run with 'uv run --extra cvc5 sm-shaders ... --cvc5'"
        ) from error
    return cvc5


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
    }
    if not floating_point:
        for name, value in strict.items():
            solver.setOption(name, value)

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

    result = solver.checkSat()
    record = {
        "solver": "cvc5 " + solver.getVersion().decode("ascii"),
        "solver_result": str(result),
        "checked": False,
    }
    if not result.isUnsat() or floating_point:
        return record

    # FULL proofs discharge the definitions and assertions with SCOPE. Check
    # the conclusion inside those scopes and reject trust placeholders even
    # if a particular build of the solver accepts them.
    rule = cvc5.ProofRule
    proof, = solver.getProof()
    conclusion = proof
    while conclusion.getRule() == rule.SCOPE:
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
