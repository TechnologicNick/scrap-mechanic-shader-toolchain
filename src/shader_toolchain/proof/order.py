"""Propose instruction-local swaps, then re-lift the emitted bytes from scratch.

All alignment heuristics live outside the checker. A wrong guess can prevent
restoration, but it cannot justify equivalence.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass

from .. import dxbc, operand_order
from ..reconstruct import ToolchainError
from ..reflect import ShaderReflector
from .control import execute
from .diagnostic import difference_hint
from .relation import relate, swap
from .smt import Encoding
from .solver import Evidence, verify_bytecodes
from .terms import Terms, output_lanes
from .tokens import Unsupported, decode


class _Occurrences(Terms):
    """Distinguish repeated computations even when FXC reused an SSA value."""

    def __init__(self) -> None:
        super().__init__()
        self.sites: dict[int, list[int]] = defaultdict(list)

    def app(self, op: str, *args: int) -> int:
        index = super().app(op, *args)
        if self.site and swap(op, args):
            # Two occurrences can require opposite orders in the reference.
            # Keep their uses distinct until after live-lane analysis.
            self._numbers.pop((op, args))
            if self.site[0] == "rebuilt":
                self.sites[self.site[1]].append(index)
        return index


def _align(encoding: Encoding, boundary: int) -> dict[int, bool]:
    groups = defaultdict(lambda: ([], []))
    terms = encoding.problem.terms
    for node in encoding.live:
        op, args = terms.nodes[node]
        if not swap(op, args):
            continue
        direct = tuple(encoding.ranks[a] for a in args)
        reverse = swap(op, direct)
        if direct == reverse:
            continue
        # Same operator, same ranked sources, including the MAD addend.
        # The boolean captures orientation relative to a canonical key.
        key = op, min(direct, reverse)
        groups[key][node >= boundary].append((node, direct > reverse))

    changes = {}
    for before, after in groups.values():
        orders = {direction for _, direction in before}
        if len(orders) == 1:
            desired = orders.pop()
            for node, actual in after:
                changes[node] = desired != actual
        elif len(before) == len(after):
            # If both orders occur, pair by instruction order within the
            # class. Only an independent proof can confirm this pairing.
            for (_, desired), (node, actual) in zip(before, after, strict=True):
                changes[node] = desired != actual
    return changes


def propose(original: bytes, fxc: bytes, reflector: ShaderReflector) -> operand_order.Plan:
    labels = output_lanes(reflector.abi(original, include_bindings=True)["outputs"])
    terms = _Occurrences()
    left = execute(terms, decode(dxbc.parse(original)), "original", labels)
    boundary = len(terms.nodes)
    program = decode(dxbc.parse(fxc))
    right = execute(terms, program, "rebuilt", labels)
    changes = _align(Encoding(relate(terms, left, right, labels)), boundary)
    plan = []
    for op in program.body:
        nodes = terms.sites.get(op.offset, ())
        if not any(changes.get(node) for node in nodes):
            continue
        lanes = op.args[0].lanes
        if len(nodes) != len(lanes):
            raise Unsupported(f"cannot identify writes at DWORD {op.offset}")
        # Dead or unmatched lanes can follow the live ones to avoid splitting.
        all_swapped = not any(changes.get(node) is False for node in nodes)
        mask = sum(
            1 << lane for lane, node in zip(lanes, nodes, strict=True)
            if changes.get(node, all_swapped)
        )
        plan.append((op.offset, mask))
    return tuple(plan)


@dataclass
class Restoration:
    bytecode: bytes
    evidence: Evidence
    locations: dict | None = None


def restore(
    original: bytes, fxc: bytes, *, reflector: ShaderReflector, timeout_ms: int = 5000,
    keep_proof: bool = False, cross_check: bool = False, locations: dict | None = None,
) -> Restoration:
    """Return a result only when no extra arithmetic premise was needed."""
    plan = propose(original, fxc, reflector)
    emitted = operand_order.apply(fxc, plan)
    proof = verify_bytecodes(
        original, emitted.bytecode, reflector=reflector, timeout_ms=timeout_ms,
        ordered_only=True, keep_proof=keep_proof, cross_check=cross_check,
    )
    row = proof.record
    if row["status"] not in {"dxbc-exact", "program-exact", "proved"} or row["assumptions"]:
        raise Unsupported(
            f"operand order restoration failed ({row['status']}): "
            + row.get("reason", "ordered equivalence not established")
        )
    row["operand_order"] = {
        "fxc_sha256": hashlib.sha256(fxc).hexdigest(),
        "swaps": [[offset, mask] for offset, mask in plan],
        "splits": emitted.splits,
    }
    if proof.proof:
        row["proof_sha256"] = hashlib.sha256(proof.proof.encode()).hexdigest()
    return Restoration(emitted.bytecode, proof, emitted.locations(locations))


def require_ordered_raw(selector: str, record: dict) -> None:
    """Only unmodified FXC with an assumption-free ordered check can be published."""
    if (record.get("ordered_only") is True
            and record.get("status") in {"dxbc-exact", "program-exact", "proved"}
            and record.get("assumptions") == []
            and "restored" not in record and "operand_order" not in record):
        return
    detail = difference_hint(record) or record.get("reason", "ordered equivalence not established")
    raise ToolchainError(f"{selector}: --ordered-only rejected raw FXC ({record.get('status')}): {detail}")


def validated_output(
    selector: str, original: bytes, fxc: bytes, *, ordered_only: bool = False,
) -> tuple[bytes, dict]:
    """Strict build/device path. Never substitute reference bytes on failure."""
    reflector = ShaderReflector()
    raw = verify_bytecodes(original, fxc, reflector=reflector, ordered_only=ordered_only).record
    if ordered_only:
        raw["ordered_only"] = True
        require_ordered_raw(selector, raw)
        return fxc, {"validation": raw}
    if raw["status"] in {"dxbc-exact", "program-exact", "proved"} and not raw["assumptions"]:
        return fxc, {"validation": raw}
    if raw["status"] != "conditional":
        raise ToolchainError(
            f"{selector}: cannot restore order after {raw['status']} "
            + raw.get("reason", "FXC validation failed")
        )
    try:
        ordered = restore(original, fxc, reflector=reflector)
    except Unsupported as error:
        raise ToolchainError(f"{selector}: {error}") from error
    return ordered.bytecode, {"fxc_validation": raw, "validation": ordered.evidence.record}
