"""Acyclic SSA expressions for two disjoint symbolic executions.

Every value has sort BV32, including predicates (all zeros or all ones).
Application nodes preserve source order and exact bits. The two sides share
names for external inputs but never names for uninitialized lanes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .tokens import Unsupported


class Terms:
    def __init__(self) -> None:
        self.nodes: list[tuple[str, tuple[int, ...]]] = []
        # Audit metadata only. Record the first instruction that materialized
        # a definition on this side. Synthetic join nodes can lack a site.
        self.site: tuple[str, int] | None = None
        self.origins: list[tuple[str, int] | None] = []
        self._numbers: dict[tuple[str, tuple[int, ...]], int] = {}
        self.zero = self.word(0)
        self.ones = self.word(-1)

    def app(self, op: str, *args: int) -> int:
        node = (op, args)
        index = self._numbers.setdefault(node, len(self.nodes))
        if index == len(self.nodes):
            self.nodes.append(node)
            self.origins.append(self.site)
        return index

    def word(self, bits: int) -> int:
        return self.app(f"#x{bits & 0xFFFFFFFF:08x}")

    def begin_side(self) -> None:
        # Keep distinct definitions in the audit file even if the two
        # expressions happen to be syntactically identical.
        self._numbers = {key: i for i, key in enumerate(self.nodes) if not key[1]}

    def choose(self, test: int, yes: int, no: int) -> int:
        if yes == no or test == self.ones:
            return yes
        if test == self.zero:
            return no
        return self.app("select", test, yes, no)

    def both(self, a: int, b: int) -> int:
        if a == self.ones or b == self.zero:
            return b
        if b == self.ones or a == self.zero:
            return a
        return self.app("and", a, b)


@dataclass(frozen=True, slots=True)
class Carry:
    loop: int
    lane: str
    initial: int
    update: int


@dataclass(frozen=True, slots=True)
class Event:
    scope: tuple[int, ...]
    kind: str
    guard: int
    args: tuple[int, ...] = ()
    slot: str = ""
    response: tuple[int, ...] = ()


@dataclass(slots=True)
class Execution:
    carries: dict[int, Carry] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    quads: dict[str, Event] = field(default_factory=dict)
    replies: dict[str, dict[int, int]] = field(default_factory=dict)
    outputs: dict[str, int] = field(default_factory=dict)
    loops: int = 0


def output_lanes(signature: list[dict]) -> dict[str, str]:
    """Physical register lane -> human-readable semantic from the ABI."""
    special = {
        "SV_DEPTH": "depth", "SV_DEPTHGREATEREQUAL": "depthGE", "SV_DEPTHLESSEQUAL": "depthLE",
    }
    lanes = {}
    for entry in signature:
        slot = f"o{entry['register']}"
        if entry["register"] == 0xFFFFFFFF:
            if entry["semantic"] not in special:
                raise Unsupported(f"system output {entry['semantic']}")
            slot = special[entry["semantic"]]
        for lane, component in enumerate("xyzw"):
            if entry["mask"] & ~entry["read_write_mask"] & (1 << lane):
                key = f"{slot}.{component}"
                if key in lanes:
                    raise Unsupported(f"duplicate output {key}")
                lanes[key] = f"{entry['semantic']}{entry['index']}.{component}"
    return lanes
