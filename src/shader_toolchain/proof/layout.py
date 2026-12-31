"""Explain a subset of already proved translations directly from instruction tokens.

No classification can turn a failed SSA check into a success. The register
check relates values at instruction boundaries. A physical component can hold
many unrelated values over the lifetime of a shader.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from itertools import groupby, product
import struct

from ..dxbc import Container
from .machine import Machine, destinations
from .terms import Terms
from .tokens import Op, Operand, Program, Unsupported, _Reader

# (temporary number, original component, rebuilt component)
Pair = tuple[int, int, int]


class _Mismatch(Exception):
    pass


def _require(matches: bool) -> None:
    if not matches:
        raise _Mismatch


def _lane(arg: Operand, index: int) -> int:
    _require(not arg.mask and len(arg.lanes) in (1, 4))
    return arg.lanes[0 if len(arg.lanes) == 1 else index]


def _check_tokens(a: Container, b: Container) -> None:
    """Permit only masks, swizzles and reordered immediate-vector words."""
    for left, right in zip(a.instructions(), b.instructions(), strict=True):
        if left.words == right.words:
            continue
        x, y = left.words, right.words
        _require(x[0] == y[0] and len(x) == len(y))
        reader = _Reader(x)
        while x[reader.i - 1] >> 31:
            _require(x[reader.i] == y[reader.i])
            reader.take()
        while reader.i < len(x):
            pos = reader.i
            arg = reader.operand()
            mask = 0
            if not arg.bits and x[pos] & 3 == 2:
                mask = (0xf0, 0xff0, 0x30)[(x[pos] >> 2) & 3]
            _require(not (x[pos] ^ y[pos]) & ~mask)
            end = reader.i - len(arg.bits)
            _require(x[pos + 1:end] == y[pos + 1:end])


@dataclass
class _Step:
    reads: set[Pair] = field(default_factory=set)
    writes: set[Pair] = field(default_factory=set)

    def read(self, a: Operand, b: Operand, i: int, j: int) -> None:
        x, y = _lane(a, i), _lane(b, j)
        if a.bank == "r":
            self.reads.add((a.indices[0], x, y))
        elif a.bank == "literal":
            _require(a.bits[x] == b.bits[y])
        else:
            _require(x == y)

    def sample(
        self, sources: list[tuple[Operand, Operand]], dest: Operand, other: Operand,
    ) -> list[tuple[int, int]]:
        # The texture swizzle selects the reply component. Coordinates,
        # gradients and bias use their own positions, independent of the mask.
        channels = []
        for a, b in sources:
            if a.bank == "t":
                left = sorted((_lane(a, i), i) for i in dest.lanes)
                right = sorted((_lane(b, j), j) for j in other.lanes)
                for (x, i), (y, j) in zip(left, right, strict=True):
                    _require(x == y and (dest.bank == "r" or i == j))
                    channels.append((i, j))
            elif a.bank == "s":
                _require(a == b)
            else:
                # Checking even the padding lanes is conservative.
                for i in range(len(a.lanes)):
                    self.read(a, b, i, i)
        _require(len(channels) == len(dest.lanes))
        return channels


def _pair(a: Op, b: Op) -> _Step:
    _require(a.offset == b.offset and a.name == b.name)
    _require(a.controls == b.controls and a.extensions == b.extensions)
    _require(a.name != "sync" and not a.name.startswith(("store_", "atomic_")))
    result = _Step()
    if not a.args:
        return result
    args = list(zip(a.args, b.args, strict=True))
    for x, y in args:
        _require(x.bank == y.bank and x.bank not in {"x", "u", "g"})
        _require(x.indices == y.indices and x.relative == y.relative)
        _require(x.mask == y.mask and x.precision == y.precision and x.modifier == y.modifier)
        _require(len(x.lanes) == len(y.lanes) and sorted(x.bits) == sorted(y.bits))
        if x.relative:
            result.read(x.relative, x.relative, 0, 0)

    dests = destinations(a)
    if not dests:
        _require(len(args) == 1)
        result.read(*args[0], 0, 0)
        return result
    sources = args[len(dests):]
    for dest, other in args[:len(dests)]:
        _require(dest.bank == "r" or dest == other)
        if dest.bank == "null":
            continue
        lanes = list(zip(dest.lanes, other.lanes, strict=True))
        if a.name.startswith(("sample", "ld", "gather")):
            lanes = result.sample(sources, dest, other)
        else:
            # Scalar dot results always consume the entire ordered vector.
            reads = [(i, i) for i in range(int(a.name[-1]))] if a.name.startswith("dp") else lanes
            for x, y in sources:
                for i, j in reads:
                    result.read(x, y, i, j)
        if dest.bank == "r":
            for i, j in lanes:
                _require(i == j or not a.controls & 0x780000)  # precise component flags
                result.writes.add((dest.indices[0], i, j))
    return result


def _successors(ops: list[Op]) -> list[list[int]]:
    """Build edges for the common, already validated structured control flow."""
    edges = [[i + 1] for i in range(len(ops))]
    choices: list[int] = []
    loops: list[tuple[int, list[int]]] = []
    for i, op in enumerate(ops):
        name = op.name
        if name == "if":
            choices.append(i)
        elif name == "else":
            edges[choices.pop()].append(i + 1)
            choices.append(i)
        elif name == "endif":
            start = choices.pop()
            if ops[start].name == "else":
                edges[start] = [i + 1]
            else:
                edges[start].append(i + 1)
        elif name == "loop":
            loops.append((i + 1, []))
        elif name == "endloop":
            entry, exits = loops.pop()
            edges[i] = [entry]
            for j in exits:
                edges[j].append(i + 1)
        elif name in ("break", "breakc", "continue", "continuec"):
            if not name.endswith("c"):
                edges[i] = []
            if name.startswith("continue"):
                edges[i].append(loops[-1][0])
            else:
                loops[-1][1].append(i)
        elif name == "ret":
            edges[i] = []
    return edges


def _check_paths(ops: list[Op], steps: list[_Step]) -> None:
    # Each incoming set can only shrink. Intersect all predecessors, including
    # loop backedges. No temporary is assumed initialized on entry. Test the
    # reads before killing either side of every simultaneous assignment.
    edges = _successors(ops)
    incoming: dict[int, set[Pair]] = {0: set()}
    todo = deque([0])
    while todo:
        i = todo.popleft()
        step = steps[i]
        _require(step.reads <= incoming[i])
        left = {(r, x) for r, x, _ in step.writes}
        right = {(r, y) for r, _, y in step.writes}
        after = step.writes | {
            (r, x, y) for r, x, y in incoming[i] if (r, x) not in left and (r, y) not in right
        }
        for j in edges[i]:
            if j not in incoming or not incoming[j] <= after:
                incoming[j] = incoming[j] & after if j in incoming else after
                todo.append(j)


def _relocated_move(a: Container, b: Container, body: list[Op]) -> dict:
    """Recognize one exact MOV crossing only independent ALU instructions."""
    left, right = [
        [op.words for op in program.instructions() if op.offset >= body[0].offset]
        for program in (a, b)
    ]
    changed = [i for i in range(len(body)) if left[i] != right[i]]
    _require(len(changed) >= 2)
    lo, hi = changed[0], changed[-1]
    first, last = lo, hi
    if body[lo].name == "mov" and left[lo] == right[hi] and left[lo + 1:hi + 1] == right[lo:hi]:
        crossed = body[lo + 1:hi + 1]
    else:
        _require(left[hi] == right[lo] and left[lo:hi] == right[lo + 1:hi + 1])
        first, last = hi, lo
        crossed = body[lo:hi]
    _require(body[first].name == "mov")

    def access(op: Op):
        dests = destinations(op)
        _require(bool(dests) and not op.name.startswith(("sample", "ld", "gather", "deriv")))
        _require(all(not p.relative and p.bank in {"r", "v", "o", "literal", "cb"} for p in op.args))
        return [
            {(p.slot, i) for p in args for i in p.lanes if p.bank in {"o", "r"}}
            for args in (dests, op.args[len(dests):])
        ]

    writes, reads = access(body[first])
    for op in crossed:
        dst, src = access(op)
        _require(not (writes & (dst | src) or reads & dst))
    # DW offsets differ across the reordered sequence. The new start
    # follows the complete prefix of instructions on the rebuilt side.
    offset = body[0].offset + sum(map(len, right[:last]))
    return {"kind": "move", "original": body[first].offset, "rebuilt": offset, "crossed": hi - lo}


def _statistics(c: Container) -> tuple[int, ...]:
    chunk = c.chunks.get("STAT", b"")
    _require(len(chunk) == 148)
    return struct.unpack("<37I", chunk)


def _extra_copy(a: Container, b: Container, body: list[Op]) -> dict:
    """Identify a single scalar MOV to itself in an otherwise identical program."""
    # The word count in the second DWORD necessarily changes. Compare all
    # other program bytes, including declarations, on either side of the MOV.
    _require(a.program[:4] == b.program[:4])
    offset = next((new.offset for old, new in zip(a.instructions(), b.instructions())
                   if old.words != new.words), None)
    index = next((i for i, op in enumerate(body) if op.offset == offset), -1)
    _require(index > 0)
    op = body[index]
    _require(op.name == "mov" and not op.controls and not op.extensions)
    dst, src = op.args
    _require(dst.bank == src.bank == "r" and dst.indices == src.indices and dst.mask and not src.mask)
    _require(not any(arg.modifier or arg.precision or arg.relative for arg in op.args))
    _require(len(dst.lanes) == 1 and dst.lanes == src.lanes)
    lane = dst.lanes[0]
    # Restrict the explanation to a value already defined in this block.
    for previous in reversed(body[:index]):
        _require(previous.name not in {"if", "else", "endif", "loop", "endloop", "break",
                                       "continue", "ret"})
        if any(d.slot == dst.slot and lane in d.lanes for d in destinations(previous)):
            break
    else:
        raise _Mismatch
    at = op.offset * 4
    _require(a.program[8:at] == b.program[8:at] and a.program[at:] == b.program[at + 20:])
    # FXC counts one additional instruction and one additional MOV.
    before, after = _statistics(a), _statistics(b)
    _require(all(y == x + (i in (0, 19)) for i, (x, y) in enumerate(zip(before, after))))
    return {"kind": "self-copy", "rebuilt": op.offset, "component": dst.slot + "." + "xyzw"[lane]}


class _CaseTerms(Terms):
    """Value-number both straight-line fragments in one arena per mask case."""

    def begin_side(self) -> None:
        # Unlike the proof log, this comparison needs common expression IDs.
        pass

    def app(self, op: str, *args: int) -> int:
        if op == "select":
            test, yes, no = args
            _require(test in (self.zero, self.ones))
            return yes if test == self.ones else no
        if op in ("and", "or"):
            absorbing, identity = (self.zero, self.ones) if op == "and" else (self.ones, self.zero)
            if absorbing in args:
                return absorbing
            _require(identity in args)
            return args[1] if args[0] == identity else args[0]
        return super().app(op, *args)


def _access(op: Op) -> tuple[set[str], set[str]]:
    # Include padding swizzles and address registers, even on destinations.
    dests = destinations(op)
    addresses = tuple(a.relative for a in op.args if a.relative)

    def lanes(args: tuple[Operand, ...]) -> set[str]:
        return {a.slot + "." + "xyzw"[i] for a in args if a.bank in ("r", "o") for i in a.lanes}

    return lanes(op.args[len(dests):] + addresses), lanes(dests)


def _live(body: list[Op]) -> list[set[str]]:
    """Compute live inputs at each instruction, including loop backedges."""
    edges = _successors(body)
    access = [_access(op) for op in body]
    live = [set() for _ in body]
    changed = True
    while changed:
        changed = False
        for i in reversed(range(len(body))):
            reads, writes = access[i]
            before = reads | (set().union(*(live[j] for j in edges[i])) - writes)
            if before != live[i]:
                live[i] = before
                changed = True
    return live


def _category(op: Op) -> int:
    """FXC STAT counter affected by a supported instruction."""
    _require(op.name in ("mov", "movc", "and", "or", "mul"))
    _require(not op.controls and not op.extensions and op.args[0].bank in ("r", "o"))
    for arg in op.args:
        _require(not arg.precision and arg.bank in ("r", "o", "v", "literal", "icb"))
        if arg.relative:
            _require(arg.bank == "icb" and arg.relative.bank in ("r", "v"))
            _require(not arg.relative.precision and not arg.relative.modifier)
        _require(not arg.modifier or (op.name == "mov" and arg.modifier == 1))
    if op.name == "mov":
        return 4 if op.args[1].modifier else 19
    return {"mul": 4, "and": 6, "or": 6, "movc": 20}[op.name]


def _fragment_words(c: Container, body: list[Op], temps: int):
    # Preserve the order and raw encoding of every declaration. Only
    # dcl_temps may change and it must agree with the corresponding STAT.
    header, words = [], []
    seen = False
    for inst in c.instructions():
        if inst.offset >= body[0].offset:
            words.append(inst.words)
        elif inst.opcode == 104:
            _require(not seen and inst.words[1] == temps)
            seen = True
            header.append(inst.words[:1])
        else:
            header.append(inst.words)
    _require(seen and len(words) == len(body) and body[-1].name == "ret")
    for op in body:
        for arg in op.args:
            for p in (arg, arg.relative):
                if p and p.bank == "r":
                    _require(p.indices[0] < temps)
    return header, words


def _guarded(a: Container, b: Container, left: Program, right: Program) -> dict:
    """Explain short replacements that lower the same choice to different ALU ops."""
    x, y = left.body, right.body
    stats = _statistics(a), _statistics(b)
    temps = [s[1] for s in stats]
    head_x, words_x = _fragment_words(a, x, temps[0])
    head_y, words_y = _fragment_words(b, y, temps[1])
    _require(a.program[:4] == b.program[:4] and head_x == head_y)
    changed = [i for i, (p, q) in enumerate(zip(words_x, words_y)) if p != q]
    _require(0 < len(changed) <= 16)
    delta = Counter({1: temps[1] - temps[0]})
    for i in changed:
        delta[_category(y[i])] += 1
        delta[_category(x[i])] -= 1
    _require(all(q - p == delta[i] for i, (p, q) in enumerate(zip(*stats))))

    live_x, live_y = _live(x), _live(y)
    regions = tests = cases = 0
    for _, run in groupby(enumerate(changed), lambda pair: pair[1] - pair[0]):
        indices = [i for _, i in run]
        start, end = indices[0], indices[-1] + 1
        _require(end < len(x))
        reads, writes = set(), set()
        for op in x[start:end] + y[start:end]:
            r, w = _access(op)
            reads.update(r)
            writes.update(w)
        outputs = {k for k in writes if k.startswith("o") or k in live_x[end] or k in live_y[end]}
        _require(bool(outputs))
        guards = []
        if start and x[start - 1].name == "ieq":
            compare = x[start - 1]
            _require(not compare.controls and not any(p.precision for p in compare.args))
            guards = sorted(reads & _access(compare)[1])
        # Each IEQ component is a full 32-bit mask. Include even combinations
        # that are unreachable because two comparisons use the same input.
        regions += 1
        tests += len(guards)
        cases += (1 << len(guards)) if guards else 0
        for bits in product((False, True), repeat=len(guards)):
            arena = _CaseTerms()
            initial = {k: arena.app("$old_" + k) for k in reads | writes}
            initial.update({k: arena.ones if bit else arena.zero for k, bit in zip(guards, bits)})
            values = []
            for p in (left, right):
                m = Machine(arena, p, "local")
                m.values = initial.copy()
                for op in p.body[start:end]:
                    m.data(op)
                values.append({k: m.values[k] for k in outputs})
            _require(values[0] == values[1])
    _require(tests > 0)
    return {"kind": "guarded", "regions": regions, "tests": tests, "cases": cases, "temporaries": temps}


def classify_layout(a: Container, b: Container, left: Program, right: Program) -> dict | None:
    """Explain a proved executable difference, declining unfamiliar patterns."""
    x, y = left.body, right.body
    if not x or a.program_tag != b.program_tag:
        return None
    try:
        if len(y) == len(x) + 1 and len(b.program) == len(a.program) + 20:
            return _extra_copy(a, b, y)
        _require(len(x) == len(y))
        if a.chunks.get("STAT") != b.chunks.get("STAT"):
            return _guarded(a, b, left, right)
        _require(a.program[:4 * x[0].offset] == b.program[:4 * y[0].offset])
        if any(m.name != n.name or m.offset != n.offset for m, n in zip(x, y)):
            return _relocated_move(a, b, x)
        _check_tokens(a, b)
        steps = [_pair(m, n) for m, n in zip(x, y)]
        changed = [step for m, n, step in zip(x, y, steps) if m != n]
        _require(bool(changed))
        registers = set()
        for step in changed:
            touched = {r for r, i, j in step.reads | step.writes if i != j}
            _require(bool(touched))
            registers.update(touched)
        _check_paths(x, steps)
        return {
            "kind": "temporary-lanes", "instructions": len(changed),
            "registers": [f"r{i}" for i in sorted(registers)],
        }
    except (_Mismatch, Unsupported):
        return None
