"""Trace value dependencies in SM5 disassembly.

A destination mask updates individual channels in parallel. Interning the value
of each channel lets us compare two slices independently of register packing,
instruction scheduling, copies and unused calculations. Use hexadecimal
D3DDisassemble listings so adjacent float constants stay distinguishable.

The comparison inserts a select at each branch join and checks loop-carried
values as recurrences. Compute shaders carry a separate memory version for
each writable resource. Interactions between threads and the behavior of
texture hardware still require execution tests.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .sbc import D3DCompiler

if TYPE_CHECKING:
    from .loop_values import LoopEquations

LANES = "xyzw"
_LOOP = re.compile(r"(?m)^[ \t]*loop\s*$")
_SIGNATURE = re.compile(r"//\s+(\w+)\s+(\d+)\s+([xyzw]+)\s+(\d+)\s+")
_OPERAND = re.compile(r"(-?)(\|?)([a-zA-Z]+\d*)(?:\[(.*?)\])?\.([xyzw]+)\2$")
_DESTINATION = re.compile(r"([ro]\d+|x\d+\[\d+\]|(x\d+)\[(\w+\.[xyzw]) \+ (\d+)\])\.([xyzw]+)$")
_ARGUMENTS = re.compile(r",\s*(?![^()]*\))")
_COMPONENTWISE = frozenset("""
    add mul mad div rcp rsq sqrt exp log frc round_ne round_ni round_pi round_z
    min max ge lt eq ne mov movc iadd imad ineg imin imax ieq ine ilt ige
    umax umin uge ult and or xor not ishl ishr ushr ubfe ibfe bfi
    utof itof ftou ftoi firstbit_lo firstbit_hi countbits bfrev f16tof32 f32tof16
    deriv_rtx_coarse deriv_rty_coarse deriv_rtx_fine deriv_rty_fine
""".split())
_DUAL = {
    "sincos": ("sin", "cos"),
    "imul": ("imul_hi", "imul"),
    "umul": ("umul_hi", "umul"),
    "udiv": ("udiv", "urem"),
    "swapc": ("movc", "movc"),
}
_COMMUTATIVE = frozenset("""
    add mul mad iadd imul imad umul min max and or xor eq ne ieq ine
""".split())
_MASK_INVERSE = {
    "eq": "ne", "ne": "eq", "ieq": "ine", "ine": "ieq",
    "ult": "uge", "uge": "ult", "ilt": "ige", "ige": "ilt",
}
_COMPARISON_MASKS = frozenset("lt ge eq ne ilt ige ieq ine ult uge".split())
# Integer loads use the post-swizzle W lane for the mip even for 1D/2D.
# https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/ld--sm4---asm-
_LOAD_LANES = {
    "buffer": "x",
    "texture1d": "xw",
    "texture1darray": "xyw",
    "texture2d": "xyw",
    "texture2darray": "xyzw",
    "texture3d": "xyzw",
}
# A slice index is part of the address, but never part of a gradient.
_SAMPLE_WIDTHS = {
    "texture1d": (1, 1),
    "texture1darray": (2, 1),
    "texture2d": (2, 2),
    "texture2darray": (3, 2),
    "texture3d": (3, 3),
    "texturecube": (3, 3),
    "texturecubearray": (4, 3),
}
_DEPTH_OUTPUTS = {
    "oDepth": "SV_DEPTH0.x",
    "oDepthGE": "SV_DEPTHGREATEREQUAL0.x",
    "oDepthLE": "SV_DEPTHLESSEQUAL0.x",
}


@dataclass(frozen=True)
class Value:
    operation: str
    operands: tuple[int, ...]


@dataclass
class Slice:
    outputs: dict[str, int]
    loops: int
    loop_tests: tuple[int, ...] = ()


@dataclass
class TraceComparison:
    """Keep both traces in one arena. Values from separate graphs are incomparable."""

    graph: ValueGraph
    before: Slice
    after: Slice
    loop_values: int = 0

    @property
    def lanes(self) -> list[str]:
        return sorted(self.before.outputs.keys() | self.after.outputs.keys())

    @property
    def changed(self) -> list[str]:
        return [
            key for key in self.lanes
            if self.before.outputs.get(key) != self.after.outputs.get(key)
        ]

    @property
    def changed_loops(self) -> list[int]:
        """Loop ordinals with a changed set of exit tests or nesting."""
        a, b = self.before.loop_tests, self.after.loop_tests
        return [i for i in range(max(len(a), len(b))) if a[i:i + 1] != b[i:i + 1]]

    @property
    def matches(self) -> bool:
        return self.before == self.after


def compare_traces(
    original: bytes, candidate: bytes, compiler: D3DCompiler
) -> TraceComparison:
    """Compare SM5 output roots, discards and loop updates with exact constants."""
    return compare_assembly(*(
        compiler.to_assembly(code, hex_literals=True).decode("utf-8")
        for code in (original, candidate)
    ))


def compare_assembly(original: str, candidate: str) -> TraceComparison:
    """Number both programs together so renamed registers can share a value."""
    graph = ValueGraph()
    if not (_LOOP.search(original) or _LOOP.search(candidate)):
        return TraceComparison(graph, graph.trace(original), graph.trace(candidate))

    from .loop_values import LoopEquations

    equations = LoopEquations(graph)
    return equations.resolve(
        _Trace(graph).run(original, equations), _Trace(graph).run(candidate, equations)
    )


@dataclass
class _Scope:
    kind: str
    predicate: int | None
    before: dict[str, int]
    taken: dict[str, int] | None = None
    then_returned: bool = False
    breaks: list[tuple[int, dict[str, int]]] = field(default_factory=list)
    continues: list[tuple[int, dict[str, int]]] = field(default_factory=list)


def _prepare_loops(lines: list[str], *, replay: bool) -> list[str]:
    """Normalize break and continue edges before building the value graph.

    For a standalone, acyclic trace, nest a second test inside the first
    one to show the first two iterations. Comparisons consume one body
    per loop and record its back edge instead.
    """
    program: list[str] = []
    starts: list[int] = []
    skip = 0
    for index, line in enumerate(lines):
        if skip:
            skip -= 1
            continue
        # FXC often emits the ray/height intersection as an if around
        # a single break immediately after the maximum step guard.
        if line.startswith(("if_z ", "if_nz ")) and lines[index + 1:index + 3] == ["break", "endif"]:
            line = "breakc_" + line.removeprefix("if_")
            skip = 2
        if line == "continue" and lines[index + 1:index + 2] == ["endif"]:
            line = "continue_endif"
            skip = 1
        if line == "loop":
            # Each additional level doubles the size of its body. The cluster
            # programs currently need two levels (words and bits).
            if replay and len(starts) >= 4:
                raise ValueError("loop nesting exceeds the trace budget")
            starts.append(len(program))
        elif line == "endloop":
            if not starts:
                raise ValueError("unmatched endloop")
            # The next iteration sees the join of all guarded continues
            # and the values at the end of the body. A terminal break can
            # only be reached by paths that did not continue.
            if program[-1] == "break":
                program[-1] = "join_break"
            else:
                program.append("join_loop")
            start = starts.pop()
            if replay:
                program.extend(program[start:])
                program.append("endloop")
        program.append(line)
    if starts:
        raise ValueError("unclosed loop")
    return program


class ValueGraph:
    """One value-numbering arena for the original and the recompiled program."""

    def __init__(self) -> None:
        self.values: list[Value] = []
        self._numbers: dict[Value, int] = {}
        self.undefined = self.intern("undefined")

    def intern(self, op: str, *args: int) -> int:
        if op == "mov":
            return args[0]
        if op in ("min16f", "min16i", "min16u") and self.values[args[0]].operation == op:
            return args[0]
        if op == "neg" and self.values[args[0]].operation == "neg":
            # Source modifiers flip the sign bit. FXC sometimes spills the
            # negative view direction and negates it again at a later use.
            return self.values[args[0]].operands[0]
        if op == "zero":
            # Integer comparisons are exhaustive. Ordered float comparisons
            # can be unordered for NaNs, so never turn a negated lt into ge.
            condition = self.values[args[0]]
            if condition.operation in _MASK_INVERSE:
                return self.intern(_MASK_INVERSE[condition.operation], *condition.operands)
        if op in _COMMUTATIVE and args[0] > args[1]:
            args = (args[1], args[0], *args[2:])
        if op == "and":
            # Comparisons write all bits set or clear, so masking a word
            # is equivalent to choosing between that word and positive zero.
            # Ordinary nonzero words are only truthy for movc, not bit masks.
            # https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/lt--sm4---asm-
            masks = [self.values[arg].operation in _COMPARISON_MASKS for arg in args]
            if masks[0] != masks[1]:
                predicate, word = args if masks[0] else reversed(args)
                return self.intern("movc", predicate, word, self.intern("0x00000000"))
        if op == "movc":
            if args[1] == args[2]:
                return args[1]
            condition = self.values[args[0]]
            if condition.operation == "zero":
                args = (condition.operands[0], args[2], args[1])
            elif condition.operation in ("ne", "ine", "uge", "ige"):
                inverse = self.intern(_MASK_INVERSE[condition.operation], *condition.operands)
                args = (inverse, args[2], args[1])
            # Early returns inside an else repeat the enclosing predicate
            # when the paths rejoin. Only the already-taken arm can be live.
            predicate, yes, no = args
            for arm, number in enumerate((yes, no), start=1):
                child = self.values[number]
                if child.operation == "movc" and child.operands[0] == predicate:
                    if arm == 1:
                        yes = child.operands[1]
                    else:
                        no = child.operands[2]
            if yes == no:
                return yes
            args = (predicate, yes, no)
        value = Value(op, args)
        number = self._numbers.setdefault(value, len(self.values))
        if number == len(self.values):
            self.values.append(value)
        return number

    def trace(self, assembly: str) -> Slice:
        """Inspect the first two iterations. Use compare_assembly for recurrences."""
        return _Trace(self).run(assembly)

    def bind_loop_values(self, updates: dict[int, tuple[int, int]]) -> None:
        """Close back edges after numbering has reached a fixed point."""
        for number, (loop, step) in updates.items():
            header = self.values[number]
            del self._numbers[header]
            value = Value(f"phi[{loop}]", (*header.operands, step))
            self.values[number] = value
            self._numbers[value] = number

    def format(self, number: int, depth: int = 3, *, max_operands: int = 12) -> str:
        value = self.values[number]
        if not value.operands:
            return value.operation
        if not depth:
            return f"%{number}"
        arguments = ", ".join(
            self.format(arg, depth - 1, max_operands=max_operands)
            for arg in value.operands[:max_operands]
        )
        if len(value.operands) > max_operands:
            arguments += f", ... {len(value.operands) - max_operands} more"
        return f"{value.operation}({arguments})"

    def differences(self, left: int, right: int) -> list[tuple[int, int]]:
        """Walk past identical consumers to the first changed producers."""
        pending = [(left, right)]
        seen = set()
        differences = []
        while pending:
            pair = pending.pop()
            if pair[0] == pair[1] or pair in seen:
                continue
            seen.add(pair)
            a, b = (self.values[i] for i in pair)
            if a.operation != b.operation or len(a.operands) != len(b.operands):
                differences.append(pair)
                continue
            args = b.operands
            if a.operation in _COMMUTATIVE and (
                a.operands[0] == args[1] or a.operands[1] == args[0]
            ):
                args = (args[1], args[0], *args[2:])
            if a.operation in ("dp2", "dp3", "dp4"):
                width = len(args) // 2
                if a.operands[:width] == args[width:] or a.operands[width:] == args[:width]:
                    args = args[width:] + args[:width]
            pending.extend(zip(a.operands, args))
        return differences


def _precision(text: str) -> tuple[str, str]:
    if " {" not in text:
        return text, ""
    match = re.fullmatch(r"(.+) \{(?:def32 as )?(min16[fiu])\}", text)
    if not match:
        raise ValueError(f"unsupported operand precision: {text}")
    return match[1], match[2]


class _Trace:
    def __init__(self, graph: ValueGraph) -> None:
        self.graph = graph
        self.node = graph.intern
        self.registers: dict[str, int] = {}
        self.outputs: dict[str, str] = {}
        self.tables: dict[str, int] = {}
        self.memory: dict[str, int] = {}

    def _signature(self, line: str, file: str) -> None:
        match = _SIGNATURE.match(line)
        if match:
            name, index, mask, register = match.groups()
            for component, lane in zip(LANES, mask):
                key = f"{file}{register}.{lane}"
                semantic = f"{name.upper()}{index}.{component}"
                if file == "v":
                    self.registers[key] = self.node(semantic)
                else:
                    self.outputs[key] = semantic

    def _source(self, text: str, width: int = 4) -> tuple[int, ...]:
        if " {" in text:
            if text.startswith("-"):
                return tuple(self.node("neg", v) for v in self._source(text[1:], width))
            if text.startswith("|") and text.endswith("|"):
                return tuple(self.node("abs", v) for v in self._source(text[1:-1], width))
            operand, precision = _precision(text)
            return tuple(self.node(precision, v) for v in self._source(operand, width))
        if text.startswith("l("):
            values = tuple(self.node(v.strip()) for v in text[2:-1].split(","))
            return values * width if len(values) == 1 else values[:width]
        match = _OPERAND.fullmatch(text)
        if not match:
            raise ValueError(f"unsupported source {text!r}")
        negative, absolute, register, index, swizzle = match.groups()
        if len(swizzle) == 1:
            swizzle *= width
        offset = None
        if index is not None:
            if " + " in index:
                address, index = index.split(" + ")
                offset = self._source(address, 1)[0]
            if not index.isdecimal():
                raise ValueError(f"unsupported index {index}")
        result = []
        for lane in swizzle[:width]:
            if register in self.tables and offset is not None:
                rows = tuple(
                    self.registers.get(f"{register}[{i}].{lane}", self.graph.undefined)
                    for i in range(self.tables[register])
                )
                value = self.node("lookup+" + str(index), offset, *rows)
            elif register.startswith("cb"):
                name = f"{register}[{index}].{lane}"
                value = self.node(name) if offset is None else self.node(name, offset)
            elif register.startswith("v") and index is None:
                # Listings without a signature can still be compared by slot.
                key = f"{register}.{lane}"
                value = self.registers[key] if key in self.registers else self.node(key)
            elif offset is None:
                base = register if index is None else f"{register}[{index}]"
                value = self.registers.get(f"{base}.{lane}", self.graph.undefined)
            else:
                raise ValueError(f"unsupported relative read {text}")
            if absolute:
                value = self.node("abs", value)
            if negative:
                value = self.node("neg", value)
            result.append(value)
        return tuple(result)

    def _sample(self, op: str, args: list[str]) -> tuple[int, ...]:
        if op.startswith("ld_structured"):
            address, offset, resource = args
            inputs = (*self._source(address, 1), *self._source(offset, 1))
            slot = resource.partition(".")[0]
            if slot.startswith(("g", "u")):
                inputs = (self._version(slot), *inputs)
        elif op.startswith(("ld_indexable", "ld_aoffimmi")):
            address, resource = args
            kind = next((name for name in _LOAD_LANES if f"({name})" in op), None)
            if not kind:
                raise ValueError(f"unsupported load dimension {op}")
            coords = self._source(address)
            inputs = tuple(coords[LANES.index(lane)] for lane in _LOAD_LANES[kind])
        else:
            widths = next((v for k, v in _SAMPLE_WIDTHS.items() if f"({k})" in op), None)
            if not widths:
                raise ValueError(f"unsupported sampling dimension {op}")
            width, derivative_width = widths
            if op.startswith("gather4_po_"):
                # The programmable XY offset precedes the texture. A
                # comparison reference, when present, follows the sampler.
                # https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/gather4-po--sm5---asm-
                coord, offset, resource, sampler, *extra = args
                inputs = (*self._source(coord, width), *self._source(offset, 2), self.node(sampler))
            else:
                coord, resource, sampler, *extra = args
                inputs = (*self._source(coord, width), self.node(sampler))
            for operand in extra:
                size = derivative_width if op.startswith("sample_d_") else 1
                inputs += self._source(operand, size)
        texture, swizzle = resource.split(".")
        operation, _, kind = op.partition("_indexable")
        sample = self.node(f"{operation}:{texture}{kind}", *inputs)
        return tuple(self.node("." + lane, sample) for lane in swizzle)

    def _declare_memory(self, line: str) -> None:
        # A structured address is (element, byte offset). A typed UAV
        # consumes just the coordinate lanes required by its dimension.
        # https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/store-structured--sm5---asm-
        # https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/store-uav-typed--sm5---asm-
        op, _, args = line.partition(" ")
        if op in ("dcl_uav_structured", "dcl_tgsm_structured"):
            slot = args.partition(",")[0]
            width = 2
        elif op.startswith("dcl_uav_typed_"):
            slot = args.split()[-1]
            kind = op.removeprefix("dcl_uav_typed_")
            if kind not in _LOAD_LANES:
                raise ValueError(f"unsupported UAV dimension {line}")
            width = len(_LOAD_LANES[kind].removesuffix("w"))
        else:
            raise ValueError(f"unsupported memory declaration {line}")
        self.memory[slot] = width
        self.registers[slot] = self.node(line)

    def _version(self, slot: str) -> int:
        if slot not in self.memory:
            raise ValueError(f"undeclared writable resource {slot}")
        return self.registers[slot]

    def _write_memory(self, op: str, operands: str) -> None:
        # Treat effects like register writes. Branch merges, early returns
        # and the second iteration then include the appropriate prior state.
        dest, *args = _ARGUMENTS.split(operands)
        slot, _, mask = dest.partition(".")
        previous = self._version(slot)
        if op == "store_structured":
            address, offset, data = args
            coords = (*self._source(address, 1), *self._source(offset, 1))
            if mask not in ("x", "xy", "xyz", "xyzw"):
                raise ValueError(f"invalid structured write mask {mask}")
        else:
            address, data = args
            coords = self._source(address, self.memory[slot])
            if op in ("atomic_iadd", "atomic_umax"):
                mask = "x"
            elif op != "store_uav_typed" or mask != "xyzw":
                raise ValueError(f"unsupported memory operation {op} {dest}")
        payload = self._source(data, len(mask))
        self.registers[slot] = self.node(f"{op}:{slot}.{mask}", previous, *coords, *payload)

    def _barrier(self, op: str) -> None:
        if op != "sync_g_t":
            raise ValueError(f"unsupported barrier {op}")
        self.registers["sync"] = self.node(op, self.registers.get("sync", self.graph.undefined))
        for slot in self.memory:
            if slot.startswith("g"):
                self.registers[slot] = self.node(op, self._version(slot))

    def _instruction(self, line: str) -> None:
        op, _, operands = line.partition(" ")
        if op.startswith(("store_", "atomic_")):
            self._write_memory(op, operands)
            return
        if op.startswith("ld_structured_"):
            op, operands = line.replace(", stride=", ",stride=").split(" ", 1)
        precise = ""
        if operands.startswith("[precise"):
            precise, _, operands = operands.partition("]")
            precise = precise.removeprefix("[precise").strip("()") or LANES
            if operands.startswith("("):
                # Resource instructions put the qualifier before the shape.
                dimension, _, operands = operands.partition(" ")
                op += dimension
            operands = operands.lstrip()
        saturate = op.endswith("_sat")
        op = op.removesuffix("_sat")
        args = _ARGUMENTS.split(operands)
        dest = args.pop(0)
        if op in _DUAL:
            targets = [(dest, _DUAL[op][0]), (args.pop(0), _DUAL[op][1])]
        else:
            targets = [(dest, op)]
        # Resolve all sources before changing any destination, even for swaps.
        if op.startswith(("sample_", "gather4_", "ld_structured", "ld_indexable", "ld_aoffimmi")):
            values = self._sample(op, args)
        elif op in ("dp2", "dp3", "dp4"):
            size = int(op[-1])
            inputs = sorted(self._source(a, size) for a in args)
            values = (self.node(op, *inputs[0], *inputs[1]),) * 4
        elif op in _COMPONENTWISE or op in _DUAL:
            sources = [self._source(a) for a in args]
            values = None
        else:
            raise ValueError(f"unsupported instruction {line}")
        writes: dict[str, int] = {}
        for destination, (target, operation) in enumerate(targets):
            if target == "null":
                continue
            target, precision = _precision(target)
            if target in _DEPTH_OUTPUTS:
                base, array, mask = target, None, "x"
                self.outputs[base + ".x"] = _DEPTH_OUTPUTS[target]
            else:
                match = _DESTINATION.fullmatch(target)
                if not match:
                    raise ValueError(f"unsupported destination {target}")
                base, array, address, displacement, mask = match.groups()
            if array:
                # Scalar replacement of the small indexable temporary. A
                # scatter changes only its addressed row, and a later scatter
                # to the same row must see the previous version of each lane.
                if array not in self.tables:
                    raise ValueError(f"undeclared indexable destination {target}")
                offset = self._source(address, 1)[0]
                selectors = []
                for row in range(self.tables[array]):
                    index = (row - int(displacement)) & 0xffffffff
                    test = self.node("ieq", offset, self.node(f"0x{index:08x}"))
                    selectors.append((f"{array}[{row}]", test))
            for lane in mask:
                i = LANES.index(lane)
                if op == "swapc":
                    # The true arm exchanges sources for each lane independently.
                    # https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/swapc--sm5---asm-
                    test, left, right = (s[i] for s in sources)
                    yes, no = (left, right) if destination else (right, left)
                    value = self.node("movc", test, yes, no)
                else:
                    value = values[i] if values else self.node(operation, *(s[i] for s in sources))
                if saturate:
                    value = self.node("sat", value)
                if lane in precise:
                    value = self.node("precise", value)
                if precision:
                    value = self.node(precision, value)
                if array:
                    for row_name, test in selectors:
                        key = f"{row_name}.{lane}"
                        previous = self.registers.get(key, self.graph.undefined)
                        writes[key] = self.node("movc", test, value, previous)
                else:
                    writes[f"{base}.{lane}"] = value
        self.registers.update(writes)

    def _results(self) -> dict[str, int]:
        return {
            self.outputs.get(key, key): value
            for key, value in self.registers.items()
            if key.startswith(("o", "discard")) or key in self.memory or key in ("sync", "threads")
        }

    def _merge(
        self, predicate: int, yes: dict[str, int], no: dict[str, int], operation: str = "movc"
    ) -> dict[str, int]:
        result = {}
        for key in yes.keys() | no.keys():
            a = yes.get(key, self.graph.undefined)
            b = no.get(key, self.graph.undefined)
            result[key] = a if a == b else self.node(operation, predicate, a, b)
        return result

    def run(self, assembly: str, equations: LoopEquations | None = None) -> Slice:
        section = ""
        stack: list[_Scope] = []
        exits: list[tuple[list[tuple[int, bool]], dict[str, int]]] = []
        returned = False
        discarded = 0
        lines = [line.strip() for line in assembly.strip("\0").splitlines()]
        loops = lines.count("loop")
        if equations is not None:
            equations.start(lines, self.registers)
        if loops:
            lines = _prepare_loops(lines, replay=equations is None)
        for line in lines:
            if not line:
                continue
            if line.startswith("//"):
                if line == "// Input signature:":
                    section = "v"
                elif line == "// Output signature:":
                    section = "o"
                elif section:
                    self._signature(line, section)
                continue
            if returned and line not in ("else", "endif", "ret"):
                raise ValueError("unexpected instruction after return")
            if line.startswith(("dcl_immediateConstantBuffer", "{")):
                row = self.tables.get("icb", 0)
                for lane, literal in zip(LANES, re.findall(r"0x[0-9a-fA-F]+", line), strict=True):
                    self.registers[f"icb[{row}].{lane}"] = self.node(literal)
                self.tables["icb"] = row + 1
            elif line.startswith("dcl_indexableTemp"):
                name, rows = line.split()[1].rstrip("],").split("[")
                self.tables[name] = int(rows)
            elif line.startswith(("dcl_uav_", "dcl_tgsm_")):
                self._declare_memory(line)
            elif line.startswith("dcl_thread_group "):
                self.registers["threads"] = self.node(line)
            elif line.startswith("sync_"):
                self._barrier(line)
            elif line.startswith(("dcl_", "vs_5_", "ps_5_", "cs_5_")):
                section = ""
                continue
            elif line == "ret":
                # FXC can lower the same source to an if/else or to an early
                # return followed by a write to the same output. A terminated
                # arm never supplies registers to the following instructions.
                if stack and not returned:
                    path = []
                    for scope in stack:
                        if scope.kind != "if" or scope.predicate is None:
                            raise ValueError("return inside a loop")
                        path.append((scope.predicate, scope.taken is None))
                    exits.append((path, self._results()))
                returned = True
            elif line == "loop":
                stack.append(_Scope("loop", None, {}))
                if equations is not None:
                    equations.enter(self.registers, self.tables)
            elif line == "continue_endif":
                if (len(stack) < 2 or stack[-2].kind != "loop"
                        or stack[-1].kind != "if" or stack[-1].taken is not None):
                    raise ValueError("continue must end an if at loop scope")
                branch = stack.pop()
                if branch.predicate is None:
                    raise ValueError("missing continue predicate")
                stack[-1].continues.append((branch.predicate, self.registers))
                self.registers = branch.before
            elif line in ("join_loop", "join_break"):
                if not stack or stack[-1].kind != "loop":
                    raise ValueError("invalid loop join")
                scope = stack[-1]
                if line == "join_break":
                    if not scope.continues:
                        raise ValueError("terminal break without a guarded continue")
                    repeat = scope.continues[0][0]
                    for predicate, _ in scope.continues[1:]:
                        repeat = self.node("or", repeat, predicate)
                    scope.breaks.append((repeat, self.registers))
                for predicate, values in reversed(scope.continues):
                    self.registers = self._merge(predicate, values, self.registers)
            elif line.startswith(("breakc_", "if_", "discard_")):
                op, condition = line.split(maxsplit=1)
                predicate = self._source(condition, 1)[0]
                if op in ("if_z", "discard_z", "breakc_nz"):
                    predicate = self.node("zero", predicate)
                if op.startswith("discard"):
                    if equations is not None and equations.in_loop:
                        # A discard in an earlier iteration remains observable.
                        previous = self.registers[f"discard{discarded}"]
                        predicate = self.node("discard_if", previous, predicate)
                    self.registers[f"discard{discarded}"] = predicate
                    discarded += 1
                elif op.startswith("breakc"):
                    if not stack or stack[-1].kind != "loop":
                        raise ValueError("conditional break must be at loop scope")
                    if stack[-1].continues:
                        raise ValueError("conditional break following a continue")
                    # The condition can itself update registers. A break at
                    # this point sees all writes up to and including the test.
                    stack[-1].breaks.append((predicate, self.registers.copy()))
                else:
                    stack.append(_Scope("if", predicate, self.registers.copy()))
            elif line == "else":
                if not stack or stack[-1].kind != "if" or stack[-1].taken is not None:
                    raise ValueError("unmatched else")
                scope = stack[-1]
                scope.taken = self.registers
                scope.then_returned = returned
                self.registers = scope.before.copy()
                returned = False
            elif line in ("endloop", "endif"):
                if not stack or "end" + stack[-1].kind != line:
                    raise ValueError(f"unmatched {line}")
                scope = stack.pop()
                if scope.kind == "loop":
                    if not scope.breaks:
                        raise ValueError("missing loop test")
                    if equations is not None:
                        self.registers = equations.leave(self.registers, scope.breaks)
                        continue
                    for predicate, stopped in reversed(scope.breaks):
                        self.registers = self._merge(predicate, self.registers, stopped, "iteration")
                    continue
                if scope.predicate is None:
                    raise ValueError("missing branch condition")
                if scope.taken is None:
                    yes, no = self.registers, scope.before
                    yes_done, no_done = returned, False
                else:
                    yes, no = scope.taken, self.registers
                    yes_done, no_done = scope.then_returned, returned
                returned = yes_done and no_done
                if yes_done or no_done:
                    self.registers = no if yes_done else yes
                else:
                    self.registers = self._merge(scope.predicate, yes, no)
            else:
                self._instruction(line)
        if stack:
            raise ValueError("unclosed control flow")
        outputs = self._results()
        # Earlier exits take precedence. An inner return only wins if every
        # enclosing condition led to it. Otherwise retain the continuation.
        for path, values in reversed(exits):
            for predicate, taken in reversed(path):
                yes, no = (values, outputs) if taken else (outputs, values)
                values = self._merge(predicate, yes, no)
            outputs = values
        tests = tuple(equations.tests) if equations is not None else ()
        return Slice(outputs, loops, tests)
