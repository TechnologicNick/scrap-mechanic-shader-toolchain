"""Compare cyclic SM5 dependencies without unrolling loops.

Work with one value graph for both programs. A loop header introduces a
temporary name for each mutable lane. Record its initial value, update and
exits. Split provisional equivalence classes until every member of a class
has the same initial value and the same update under those assumptions.
This is the optimistic partitioning idea in Alpern, Wegman and Zadeck,
https://research.ibm.com/publications/detecting-equality-of-variables-in-programs

The comparison assumes corresponding structured loops in lexical order.
It models per-invocation values, including memory operations and barriers.
It cannot establish inter-thread scheduling or floating-point behavior.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .dataflow import LANES, Slice, TraceComparison, ValueGraph

# Reserve lanes even if the first write is inside the loop. A conditional
# assignment can leave the previous iteration's value live.
_MUTABLE = re.compile(r"\b([ro]\d+)\.([xyzw]+)")


@dataclass(frozen=True)
class _Carry:
    loop: int
    initial: int
    update: int


@dataclass
class _Header:
    index: int
    states: dict[str, int]


class LoopEquations:
    def __init__(self, graph: ValueGraph):
        self.graph = graph
        self.tests: list[int] = []
        self._stack: list[_Header] = []
        self._carries: dict[int, _Carry] = {}
        self._next_id = 0

    @property
    def in_loop(self) -> bool:
        return bool(self._stack)

    def start(self, lines: list[str], registers: dict[str, int]) -> None:
        """Reset loop numbering between programs, keeping both sets of equations."""
        self.tests = []
        discarded = 0
        for line in lines:
            if line.startswith(("dcl_", "//")):
                continue
            if line.startswith("sync_"):
                registers["sync"] = self.graph.undefined
            if line.startswith("discard_"):
                registers[f"discard{discarded}"] = self.graph.undefined
                discarded += 1
            for name, lanes in _MUTABLE.findall(line):
                for lane in lanes:
                    registers[f"{name}.{lane}"] = self.graph.undefined

    def enter(self, registers: dict[str, int], tables: dict[str, int]) -> None:
        for name, size in tables.items():
            if name.startswith("x"):
                for row in range(size):
                    for lane in LANES:
                        registers.setdefault(f"{name}[{row}].{lane}", self.graph.undefined)

        header = _Header(len(self.tests), {})
        self._stack.append(header)
        self.tests.append(self.graph.undefined)
        for key in sorted(registers):
            if key.startswith(("v", "icb")):
                continue
            # The placeholder is unique even for two registers initialized
            # to zero. Their updates can become distinguishable much later.
            ref = self.graph.intern(f"pending#{self._next_id}", registers[key])
            self._next_id += 1
            header.states[key] = ref
            registers[key] = ref

    def leave(
        self, registers: dict[str, int], breaks: list[tuple[int, dict[str, int]]],
    ) -> dict[str, int]:
        """Keep the value at each break and the value on the back edge distinct."""
        header = self._stack.pop()
        index = header.index
        parent = self._stack[-1].index if self._stack else "root"
        self.tests[index] = self.graph.intern(f"repeat[{parent}]", *(test for test, _ in breaks))
        result = {}
        for key in sorted(set(registers).union(*(state for _, state in breaks))):
            update = registers.get(key, self.graph.undefined)
            ref = header.states.get(key, self.graph.undefined)
            if key in header.states:
                initial = self.graph.values[ref].operands[0]
                self._carries[ref] = _Carry(index, initial, update)
            terms = [(test, state.get(key, self.graph.undefined)) for test, state in breaks]
            first = terms[0][1]
            if not self.graph.values[first].operands and all(v == first for _, v in terms):
                # FXC may spill an unchanged input or literal through a temp.
                result[key] = first
            elif key in header.states and update == ref and all(v == ref for _, v in terms):
                result[key] = self._carries[ref].initial
            else:
                result[key] = self.graph.intern(
                    f"exit[{index}]", *(node for pair in terms for node in pair)
                )
        return result

    def _live(self, before: Slice, after: Slice) -> tuple[list[int], dict[int, int]]:
        """Follow both operands of every live recurrence and discard identities."""
        pending = [
            root for program in (before, after)
            for root in (*program.outputs.values(), *program.loop_tests)
        ]
        live: set[int] = set()
        aliases = {}
        while pending:
            number = pending.pop()
            if number in live:
                continue
            live.add(number)
            pending.extend(self.graph.values[number].operands)
            if carry := self._carries.get(number):
                if carry.update in (number, carry.initial):
                    aliases[number] = carry.initial
                else:
                    pending.append(carry.update)
        return sorted(live), aliases

    def _number(
        self, nodes: list[int], aliases: dict[int, int], classes: dict[int, int],
    ) -> tuple[ValueGraph, list[int]]:
        """Re-evaluate the original DAG under a proposed partition of its inputs."""
        graph = ValueGraph()
        numbers = [graph.undefined] * len(self.graph.values)
        for node in nodes:
            if node in aliases:
                numbers[node] = numbers[aliases[node]]
                continue
            value = self.graph.values[node]
            op = value.operation
            operands = tuple(numbers[v] for v in value.operands)
            if node in classes:
                op = f"state[{self._carries[node].loop},{classes[node]}]"
            elif op in ("dp2", "dp3", "dp4"):
                # Reordering whole vectors preserves the dot's summation order.
                width = len(operands) // 2
                if operands[:width] > operands[width:]:
                    operands = operands[width:] + operands[:width]
            numbers[node] = graph.intern(op, *operands)
        return graph, numbers

    def resolve(self, before: Slice, after: Slice) -> TraceComparison:
        nodes, aliases = self._live(before, after)
        classes = {n: 0 for n in nodes if n in self._carries and n not in aliases}
        while True:
            graph, numbers = self._number(nodes, aliases, classes)
            labels: dict[tuple[int, ...], int] = {}
            refined = {}
            for ref, group in classes.items():
                state = self._carries[ref]
                # Including the old class permits only splits. Each pass
                # either reaches a fixed point or increases the class count.
                key = group, state.loop, numbers[state.initial], numbers[state.update]
                refined[ref] = labels.setdefault(key, len(labels))
            if refined == classes:
                break
            classes = refined

        # Until now the graph was acyclic. Close the back edges only after
        # splitting has propagated to every output and loop termination test.
        graph.bind_loop_values({
            numbers[ref]: (self._carries[ref].loop, numbers[self._carries[ref].update])
            for ref in classes
        })

        def remap(program: Slice) -> Slice:
            return Slice(
                {key: numbers[v] for key, v in program.outputs.items()},
                program.loops, tuple(numbers[v] for v in program.loop_tests),
            )

        return TraceComparison(graph, remap(before), remap(after), len(labels))
