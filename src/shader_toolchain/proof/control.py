"""Path-sensitive symbolic execution with a cut at each structured loop.

Represent one arbitrary visit to each header. A later phase proposes a
relation on the fresh header variables and checks initialization and
preservation. Nothing here assumes an iteration count or termination.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .machine import Machine, destinations
from .terms import Carry, Execution, Terms
from .tokens import Op, Program, Unsupported


@dataclass
class _Path:
    guard: int
    values: dict[str, int]


@dataclass
class _Choice:
    before: _Path
    predicate: int
    true_guard: int
    false_guard: int
    taken: _Path | None = None


@dataclass
class _Loop:
    number: int
    before: _Path
    header: dict[str, int]
    depth: int
    exits: list[_Path] = field(default_factory=list)
    continues: list[_Path] = field(default_factory=list)


class _Executor(Machine):
    def __init__(self, arena: Terms, program: Program, side: str):
        super().__init__(arena, program, side)
        self.choices: list[_Choice] = []
        self.loops: list[_Loop] = []
        self.returns: list[_Path] = []

    def _snapshot(self) -> _Path:
        return _Path(self.guard, self.values.copy())

    def _test(self, op: Op) -> int:
        value = self.read(op.args[0], 0)
        return self.t.app("ine" if op.controls & (1 << 18) else "ieq", value, self.t.zero)

    def _split(self, test: int) -> tuple[int, int]:
        return self.t.both(self.guard, test), self.t.both(self.guard, self.t.app("not", test))

    def _join(self, paths: list[_Path], key: str) -> int:
        # Edges are mutually exclusive. The value when none of the edges was
        # taken is irrelevant at a join. Use the last as the default arm.
        value = self.previous(paths[-1].values, key)
        for path in reversed(paths[:-1]):
            value = self.t.choose(path.guard, self.previous(path.values, key), value)
        return value

    def _union(self, paths: list[_Path]) -> int:
        value = paths[0].guard
        for path in paths[1:]:
            value = self.t.app("or", value, path.guard)
        return value

    def _branch(self, op: Op) -> None:
        if op.name == "if":
            predicate = self._test(op)
            yes, no = self._split(predicate)
            self.choices.append(_Choice(self._snapshot(), predicate, yes, no))
            self.guard = yes
            return
        if not self.choices or (self.loops and len(self.choices) <= self.loops[-1].depth):
            raise Unsupported(f"unmatched {op.name}")
        branch = self.choices[-1]
        if op.name == "else":
            if branch.taken:
                raise Unsupported("duplicate else")
            branch.taken = self._snapshot()
            self.guard = branch.false_guard
            self.values = branch.before.values.copy()
            return
        self.choices.pop()
        if branch.taken is None:
            left, right = self._snapshot(), _Path(branch.false_guard, branch.before.values)
        else:
            left, right = branch.taken, self._snapshot()
        if left.guard == branch.true_guard and right.guard == branch.false_guard:
            self.guard = branch.before.guard
        else:
            self.guard = self._union([left, right])
        self.values = {
            key: self.t.choose(
                branch.predicate, self.previous(left.values, key), self.previous(right.values, key)
            )
            for key in sorted(left.values.keys() | right.values.keys())
        }

    def _enter(self, writes: set[str]) -> None:
        index = self.trace.loops
        self.trace.loops += 1
        self.scope += (index,)
        self.event("enter")
        # Materialize undefined incoming values in the pre-header too. All
        # initial expressions must precede every phi for this loop in the DAG.
        for lane in sorted(writes):
            self.values[lane] = self.previous(self.values, lane)
        header = {
            lane: self.t.app(f"$phi_{self.side}_{index}_{lane}") for lane in sorted(writes)
        }
        self.loops.append(_Loop(index, self._snapshot(), header, len(self.choices)))
        self.values.update(header)

    def _leave(self) -> None:
        if not self.loops or len(self.choices) != self.loops[-1].depth:
            raise Unsupported("unmatched endloop")
        loop = self.loops.pop()
        if not loop.exits:
            raise Unsupported("loop without a break")
        back = [*loop.continues, self._snapshot()]
        self.guard = self._union(back)
        self.event("repeat")
        self.scope = self.scope[:-1]
        self.guard, self.values = loop.before.guard, loop.before.values
        for lane, phi in loop.header.items():
            initial = self.previous(self.values, lane)
            self.trace.carries[phi] = Carry(loop.number, lane, initial, self._join(back, lane))
            # If the loop exits, this is its state at the actual last visit.
            self.values[lane] = self._join(loop.exits, lane)

    def _transfer(self, op: Op) -> None:
        if not self.loops:
            raise Unsupported(f"{op.name} outside loop")
        edge = "break" if op.name.startswith("break") else "continue"
        loop = self.loops[-1]
        self.guard, fall = self._split(self._test(op)) if op.args else (self.guard, self.t.zero)
        self.event(edge)
        (loop.exits if edge == "break" else loop.continues).append(self._snapshot())
        self.guard = fall

    def _run(self, op: Op, writes: dict[int, set[str]]) -> None:
        name = op.name
        if name in ("if", "else", "endif"):
            self._branch(op)
        elif name == "loop":
            self._enter(writes[op.offset])
        elif name == "endloop":
            self._leave()
        elif name in ("break", "breakc", "continue", "continuec"):
            self._transfer(op)
        elif name in ("ret", "retc"):
            if self.loops:
                raise Unsupported("return from inside loop")
            self.guard, fall = self._split(self._test(op)) if op.args else (self.guard, self.t.zero)
            self.returns.append(self._snapshot())
            self.guard = fall
        elif name == "discard":
            if self.loops:
                raise Unsupported("discard inside loop")
            # Helper invocations can continue executing after discard. Compare
            # the kill decisions as well as all values, even on killed paths.
            self.event("discard", self._test(op))
        elif name != "nop":
            self.data(op)

    def _writes(self) -> dict[int, set[str]]:
        """Give every potentially modified component a header input, even
        if its first assignment occurs inside a nested loop or branch."""
        writes: dict[int, set[str]] = {}
        active = []
        for op in self.program.body:
            if op.name == "loop":
                active.append(op.offset)
                writes[op.offset] = set()
            elif op.name == "endloop":
                if not active:
                    raise Unsupported("unmatched endloop")
                active.pop()
            elif active:
                for dest in destinations(op):
                    for lane in dest.lanes:
                        targets = self.targets(dest, lane)
                        for offset in active:
                            writes[offset].update(targets)
        return writes

    def execute(self, outputs: dict[str, str]) -> Execution:
        writes = self._writes()
        for op in self.program.body:
            try:
                self.t.site = (self.side, op.offset)
                self._run(op, writes)
            except Unsupported as error:
                raise Unsupported(f"DWORD {op.offset} {op.name}: {error}") from error
        self.t.site = None
        if self.choices or self.loops or not self.returns or self.program.body[-1].name != "ret":
            raise Unsupported("unterminated shader")
        self.trace.outputs = {key: self._join(self.returns, key) for key in outputs}
        self.trace.outputs["return"] = self._union(self.returns)
        return self.trace


def execute(t: Terms, program: Program, side: str, outputs: dict[str, str]) -> Execution:
    return _Executor(t, program, side).execute(outputs)
