"""Build a relational induction problem from two symbolic executions.

The optimistic value numbers below only *propose* invariants. No equality
between different terms follows from having the same number. Every proposed
equality must have a base case and a preservation proof in the final query.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from itertools import groupby

from ..dataflow import ValueGraph
from .terms import Carry, Event, Execution, Terms
from .tokens import Unsupported


@dataclass(frozen=True, slots=True)
class Goal:
    label: str
    left: int
    right: int


@dataclass
class Problem:
    terms: Terms
    goals: list[Goal]
    substitutions: dict[int, int]
    assumptions: list[str]
    loops: int
    states: int
    quad_calls: int
    memory_events: int
    outputs: int


def _shape(e: Event) -> tuple:
    return e.scope, e.kind, e.slot, len(e.args), len(e.response)


def _by_slot(events: list[Event]) -> list[Event]:
    # Only commute operations on distinct slots. Never cross a barrier,
    # discard, loop entry, back edge or control transfer.
    return [
        event
        for memory, group in groupby(events, key=lambda e: bool(e.slot))
        for event in (sorted(group, key=lambda e: e.slot) if memory else group)
    ]


def _literal_reads(
    terms: Terms, left: list[Event], right: list[Event],
) -> tuple[list[Event], list[str]]:
    """Propose a permutation only for contiguous literal loads from an
    otherwise read-only slot. Pair guards and addresses in the proof too.
    No barrier, control-flow event, write or other slot can be crossed.
    """
    writes = {e.slot for e in (*left, *right) if e.slot and not e.response}
    changed = set()
    result = right.copy()
    offset = 0
    for (slot, has_result), group in groupby(left, key=lambda e: (e.slot, bool(e.response))):
        a = list(group)
        end = offset + len(a)
        b = right[offset:end]
        if (
            has_result and slot.startswith("u") and slot not in writes and len(a) > 1
            and all(terms.nodes[arg][0].startswith("#x") for e in a + b for arg in e.args)
        ):
            keys = [(_shape(e), e.args) for e in a]
            others = [(_shape(e), e.args) for e in b]
            if keys != others and sorted(keys) == sorted(others):
                by_key = defaultdict(list)
                for key, event in reversed(list(zip(others, b, strict=True))):
                    by_key[key].append(event)
                result[offset:end] = [by_key[key].pop() for key in keys]
                changed.add(slot)
        offset = end
    return result, [f"stable-reads-{slot}" for slot in sorted(changed)]


def _uniform(t: Terms, node: int) -> bool:
    """Conservative proof that a path decision is constant across the quad."""
    pending = [node]
    seen = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        name, args = t.nodes[current]
        if not name.startswith(("#x", "cb")) and name not in ("ieq", "ine", "and", "or", "not"):
            return False
        pending.extend(args)
    return True


def _quad_pairs(t: Terms, a: Execution, b: Execution) -> dict[str, str]:
    """Pair scalar derivatives and implicit samples by scope and arguments.

    An input match is a scheduling hint. Both masks and arguments still have
    to be checked, and results may only be coupled in a common causal order.
    """
    if a.quads.keys() != b.quads.keys():
        raise Unsupported("different implicit LOD or derivative sites")
    groups = defaultdict(list)
    for key, event in a.quads.items():
        groups[event.scope, event.kind].append(key)
    pairs = {key: key for key in a.quads}
    if any(len(group) > 1 for group in groups.values()):
        roots = [Goal(key, i, i) for x in (a, b) for key, e in x.quads.items() for i in e.args]
        ranks = _numbers(t, dependencies(t, roots, {}), {}, {})
        for group in groups.values():
            def order(x: Execution) -> list[str]:
                return sorted(group, key=lambda k: tuple(ranks[v] for v in x.quads[k].args))
            pairs.update(zip(order(a), order(b), strict=True))
    if any(x != y for x, y in pairs.items()):
        graph = TopologicalSorter()
        for trace, mapping in ((a, {k: k for k in pairs}), (b, {v: k for k, v in pairs.items()})):
            owners = {
                v: mapping[k] for k, words in trace.replies.items() for v in words.values()
            }
            for key, event in trace.quads.items():
                roots = [Goal(key, i, i) for i in (event.guard, *event.args)]
                deps = [owners[i] for i in dependencies(t, roots, {}) if i in owners]
                graph.add(mapping[key], *deps)
        try:
            graph.prepare()
        except CycleError as error:
            raise Unsupported("cyclic derivative response pairing") from error
    return pairs


def _observations(
    terms: Terms, left: Execution, right: Execution, labels: dict[str, str],
) -> tuple[list[Goal], list[str], dict[int, int]]:
    if left.loops != right.loops:
        raise Unsupported("different number of loops")
    if left.outputs.keys() != right.outputs.keys():
        raise Unsupported("different output lanes")
    assumptions = []
    a, b = left.events, right.events
    if list(map(_shape, a)) != list(map(_shape, b)):
        a, b = _by_slot(a), _by_slot(b)
        if list(map(_shape, a)) != list(map(_shape, b)):
            raise Unsupported("different control flow or memory event sequence")
        assumptions.append("independent-memory-slots")
    b, stable = _literal_reads(terms, a, b)
    assumptions.extend(stable)
    goals = [
        Goal(f"output {labels.get(key, key)}", value, right.outputs[key])
        for key, value in left.outputs.items()
    ]

    def events(name: str, x: Event, y: Event, *, pure_quad: bool = False) -> None:
        if _shape(x) != _shape(y):
            raise Unsupported(f"different event signatures at {name}")
        gx, gy = x.guard, y.guard
        if pure_quad and gx != gy and _uniform(terms, gx) and _uniform(terms, gy):
            # A pure sample can move out of a uniform branch. If both sites
            # execute, both have the whole quad. Otherwise only one result is
            # consumed, and it remains completely arbitrary in all the goals.
            gx = gy = terms.both(gx, gy)
            name += " when both active"
        else:
            goals.append(Goal(name + " guard", gx, gy))
        for i, (v, w) in enumerate(zip(x.args, y.args, strict=True)):
            # An inactive operation has no observable address or value.
            goals.append(Goal(
                f"{name} operand {i}", terms.both(gx, v), terms.both(gy, w)
            ))

    replies = {}
    for i, (x, y) in enumerate(zip(a, b, strict=True)):
        events(f"event {i} {x.kind} {x.slot}".rstrip(), x, y)
        replies.update(zip(y.response, x.response, strict=True))
    for x, y in _quad_pairs(terms, left, right).items():
        events(f"quad {x}", left.quads[x], right.quads[y], pure_quad=True)
        for c, word in right.replies[y].items():
            if c in left.replies[x]:
                replies[word] = left.replies[x][c]
    return goals, assumptions, replies


def dependencies(terms: Terms, goals: list[Goal], extra: dict[int, tuple[int, ...]]) -> list[int]:
    """Collect live nodes, following candidate loop dependencies explicitly."""
    pending = [node for goal in goals for node in (goal.left, goal.right)]
    live: set[int] = set()
    while pending:
        node = pending.pop()
        if node not in live:
            live.add(node)
            pending.extend(terms.nodes[node][1])
            pending.extend(extra.get(node, ()))
    return sorted(live)


def swap(op: str, args: tuple[int, ...]) -> tuple[int, ...] | None:
    base = op.partition("_mp")[0]
    if base in ("add", "mul", "mad", "min", "max"):
        return (args[1], args[0], *args[2:])
    if base in ("dp2", "dp3", "dp4"):
        width = len(args) // 2
        return args[width:] + args[:width]
    return None


def _numbers(
    t: Terms, live: list[int], aliases: dict[int, int], classes: dict[int, tuple[int, int]],
) -> list[int]:
    numbers = [0] * len(t.nodes)
    # Reuse the heuristic tracer for proposal quality. It is intentionally
    # outside the trusted checker and never computes either side of a goal.
    graph = ValueGraph()
    zero = graph.intern("0x00000000")
    for node in live:
        if node in aliases:
            numbers[node] = numbers[aliases[node]]
            continue
        op, args = t.nodes[node]
        if node in classes:
            numbers[node] = graph.intern(f"provisional{classes[node]}")
        else:
            args = tuple(numbers[a] for a in args)
            if op.startswith("#x"):
                op = "0" + op[1:]
            elif op == "select":
                op = "movc"
            elif op == "fneg":
                op = "neg"
            elif op == "ieq" and args[1] == zero:
                op, args = "zero", args[:1]
            elif op == "ine" and args[1] == zero:
                numbers[node] = args[0]
                continue
            elif other := swap(op, args):
                args = min(args, other)
            numbers[node] = graph.intern(op, *args)
    return numbers


def _infer(
    t: Terms, goals: list[Goal], states: dict[int, Carry], replies: dict[int, int],
) -> dict[int, int]:
    if not states:
        return {}
    live = dependencies(t, goals, {
        **{k: (s.initial, s.update) for k, s in states.items()},
        **{k: (v,) for k, v in replies.items()},
    })
    aliases = {}
    classes = {}
    for node in live:
        if state := states.get(node):
            if state.update in (node, state.initial):
                aliases[node] = state.initial
            else:
                classes[node] = (state.loop, 0)
    # Start with a single class per loop, then only split. Including the
    # previous class in the key guarantees convergence even on cyclic shifts.
    while classes:
        numbers = _numbers(t, live, {**aliases, **replies}, classes)
        refined = {}
        leaders = {}
        for node, group in classes.items():
            state = states[node]
            key = group, numbers[state.initial], numbers[state.update]
            refined[node] = (state.loop, leaders.setdefault(key, node))
        if refined == classes:
            break
        classes = refined
    return {**aliases, **{k: leader for k, (_, leader) in classes.items() if leader != k}}


def _induction(
    t: Terms, goals: list[Goal], states: dict[int, Carry], hypotheses: dict[int, int],
) -> None:
    for node, representative in hypotheses.items():
        state = states[node]
        label = f"loop {state.loop} {t.nodes[node][0]} = {t.nodes[representative][0]}"
        if representative == state.initial:
            # Candidate invariant "this lane is constant since loop entry".
            # The initial value is a pre-header expression. Its base equality
            # is reflexive. Check the update against that same expression.
            initial, update = state.initial, state.initial
        else:
            other = states[representative]
            if other.loop != state.loop or representative in hypotheses:
                raise Unsupported("invalid loop invariant")
            initial, update = other.initial, other.update
        # The initial expressions cannot reference this header's phi values.
        # Thus a simultaneous substitution in all goals only assumes outer
        # invariants in the base case and current invariants in the step.
        if representative >= node or state.initial >= node or initial >= node:
            raise Unsupported("invalid cyclic loop base")
        goals.append(Goal(label + " base", state.initial, initial))
        goals.append(Goal(label + " step", state.update, update))


def relate(t: Terms, left: Execution, right: Execution, labels: dict[str, str]) -> Problem:
    goals, assumptions, replies = _observations(t, left, right, labels)
    states = {**left.carries, **right.carries}
    hypotheses = _infer(t, goals, states, replies)
    _induction(t, goals, states, hypotheses)
    return Problem(
        t, goals, {**hypotheses, **replies}, assumptions, left.loops, len(states), len(left.quads),
        sum(bool(e.slot) or e.kind.startswith("sync") for e in left.events), len(labels),
    )
