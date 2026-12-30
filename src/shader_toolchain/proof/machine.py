"""Scalar register transfer and observable resource operations for SM5."""

from __future__ import annotations

from collections import Counter

from .terms import Event, Execution, Terms
from .tokens import Op, Operand, Program, Unsupported

_DUAL = {
    "sincos": ("sin", "cos"), "imul": ("imul_hi", "imul"), "umul": ("umul_hi", "imul"),
    "udiv": ("udiv", "urem"), "swapc": ("swapc", "swapc"),
}
# Texture dimension -> (number of address components, gradient components).
_TEXTURE = {2: (1, 1), 3: (2, 2), 5: (3, 3), 6: (3, 3), 7: (2, 1), 8: (3, 2), 10: (4, 3)}
_IMPLICIT_LOD = {"sample", "sample_b", "sample_c"}
_SIGNED = {"iadd", "imad", "imul", "ineg", "ilt", "ige", "imax", "imin", "itof"}


def destinations(op: Op) -> tuple[Operand, ...]:
    if not op.args or op.name in ("if", "breakc", "continuec", "retc", "discard"):
        return ()
    if op.name.startswith(("store_", "atomic_")):
        return ()
    return op.args[:2 if op.name in _DUAL else 1]


def _lane(operand: Operand, lane: int) -> int:
    if operand.mask or len(operand.lanes) not in (1, 4):
        raise Unsupported(f"missing source swizzle on {operand.slot}")
    return operand.lanes[0 if len(operand.lanes) == 1 else lane]


def _resource(operand: Operand) -> str:
    if operand.modifier or operand.precision or operand.bank not in ("t", "s", "g", "u"):
        raise Unsupported(f"resource operand {operand.slot}")
    return operand.slot


class Machine:
    def __init__(self, arena: Terms, program: Program, side: str):
        self.t = arena
        self.t.begin_side()
        self.program = program
        self.side = side
        self.values: dict[str, int] = {}
        self.guard = arena.ones
        self.scope: tuple[int, ...] = ()
        self.trace = Execution()
        self._sites: Counter[str] = Counter()

    def previous(self, values: dict[str, int], lane: str) -> int:
        if lane in values:
            return values[lane]
        return self.t.app(f"$undefined_{self.side}_{lane}")

    def _index(self, a: Operand) -> int:
        offset = self.t.word(a.indices[-1])
        if a.relative is None:
            return offset
        relative = self.read(a.relative, 0)
        return self.t.app("iadd", relative, offset) if a.indices[-1] else relative

    def _array(self, a: Operand, lane: int) -> tuple[str, ...]:
        if a.slot not in self.program.arrays:
            raise Unsupported(f"undeclared {a.slot}")
        size, width = self.program.arrays[a.slot]
        if lane >= width or (not a.relative and a.indices[1] >= size):
            raise Unsupported(f"index outside {a.slot}")
        rows = range(size) if a.relative else [a.indices[1]]
        return tuple(f"{a.slot}_{i}.{'xyzw'[lane]}" for i in rows)

    def targets(self, a: Operand, lane: int) -> tuple[str, ...]:
        if a.modifier or (not a.mask and not a.bank.startswith("depth")):
            raise Unsupported(f"destination {a.slot}")
        if a.bank == "x":
            return self._array(a, lane)
        if a.bank not in ("r", "o", "depth", "depthLE", "depthGE"):
            raise Unsupported(f"destination file {a.bank}")
        return (f"{a.slot}.{'xyzw'[lane]}",)

    def _raw(self, a: Operand, lane: int) -> int:
        name = f"{a.slot}.{'xyzw'[lane]}"
        if a.bank == "literal":
            return self.t.word(a.bits[lane])
        if a.bank in ("v", "thread", "group", "local", "flat"):
            return self.t.app(f"$input_{name}")
        if a.bank in ("r", "o"):
            return self.previous(self.values, name)
        if a.bank == "cb":
            return self.t.app(name, self._index(a))
        if a.bank == "icb":
            rows = self.program.constants[lane::4]
            if not rows or (not a.relative and a.indices[0] >= len(rows)):
                raise Unsupported("immediate constant index out of bounds")
            if not a.relative:
                return self.t.word(rows[a.indices[0]])
            elements = tuple(self.t.word(bits) for bits in rows)
        elif a.bank == "x":
            elements = tuple(self.previous(self.values, key) for key in self._array(a, lane))
            if not a.relative:
                return elements[0]
        else:
            raise Unsupported(f"source file {a.bank}")
        return self.t.app(f"lookup_{len(elements)}", self._index(a), *elements)

    def read(self, a: Operand, lane: int, *, signed: bool = False) -> int:
        value = self._raw(a, _lane(a, lane))
        if a.precision:
            value = self.t.app(f"precision{a.precision}", value)
        if a.modifier & 2:
            if signed:
                raise Unsupported("signed absolute source modifier")
            value = self.t.app("fabs", value)
        if a.modifier & 1:
            value = self.t.app("ineg" if signed else "fneg", value)
        return value

    def vector(self, a: Operand, size: int) -> tuple[int, ...]:
        return tuple(self.read(a, i) for i in range(size))

    def event(
        self, kind: str, *args: int, slot: str = "", response: tuple[int, ...] = (),
    ) -> None:
        self.trace.events.append(Event(self.scope, kind, self.guard, args, slot, response))

    def memory(self, op: Op) -> None:
        if op.name == "sync":
            self.event(f"sync_{op.controls:x}")
            return
        dest, addr, *rest = op.args
        slot = _resource(dest)
        dim = self.program.dimensions.get(slot)
        if dest.bank not in ("u", "g") or not dim:
            raise Unsupported(f"memory destination {slot}")
        if op.name.startswith("atomic_"):
            if dim != 12 or dest.lanes:
                raise Unsupported("only unmasked structured atomics")
            self.event(op.name, *self.vector(addr, 2), self.read(rest[0], 0), slot=slot)
            return
        if not dest.mask or not dest.lanes:
            raise Unsupported("store without write mask")
        if op.name == "store_structured" and dim == 12:
            args = (self.read(addr, 0), self.read(rest[0], 0))
        elif op.name == "store_uav_typed" and dim in _TEXTURE:
            args = self.vector(addr, _TEXTURE[dim][0])
        else:
            raise Unsupported(f"store shape {dim}")
        mask = "".join("xyzw"[i] for i in dest.lanes)
        values = tuple(self.read(rest[-1], lane) for lane in dest.lanes)
        self.event(f"{op.name}_{mask}", *args, *values, slot=slot)

    def _site(self, kind: str) -> str:
        # Distinguish dynamic responses at different static instructions. Each
        # invocation of the induction step quantifies fresh responses again.
        key = "_".join([kind, *map(str, self.scope)])
        self._sites[key] += 1
        return f"{key}_site{self._sites[key]}"

    def _quad(self, kind: str, args: tuple[int, ...], components: dict[int, int]) -> dict[int, int]:
        key = self._site(kind)
        self.trace.quads[key] = Event(self.scope, kind, self.guard, args)
        words = {
            c: self.t.app(f"$quad_{self.side}_{key}_{c}") for c in sorted(set(components.values()))
        }
        self.trace.replies[key] = words
        return {lane: words[c] for lane, c in components.items()}

    def texture(self, op: Op) -> dict[int, int]:
        dest, coord, *rest = op.args
        mode = op.name + "".join(f"_{ext:08x}" for ext in op.extensions)
        if op.name == "ld_structured":
            offset, resource = rest
            args = (self.read(coord, 0), self.read(offset, 0))
        elif op.name == "ld":
            resource, = rest
            dim = self.program.dimensions.get(resource.slot)
            if dim == 1:
                args = self.vector(coord, 1)
            elif dim in (2, 3, 5, 7, 8):
                # The mip component is always W, including for Texture2D.
                args = (*self.vector(coord, _TEXTURE[dim][0]), self.read(coord, 3))
            else:
                raise Unsupported(f"ld dimension {dim}")
        else:
            offset = rest.pop(0) if "_po" in op.name else None
            resource, sampler, *extra = rest
            dim = self.program.dimensions.get(resource.slot)
            if dim not in _TEXTURE or sampler.bank != "s":
                raise Unsupported(f"sample dimension {dim}")
            width, gradient = _TEXTURE[dim]
            mode += "_" + _resource(sampler) + "_" + "".join(str(i) for i in sampler.lanes)
            args = self.vector(coord, width)
            if offset:
                args += self.vector(offset, 2)
            for arg in extra:
                args += self.vector(arg, gradient if op.name == "sample_d" else 1)

        slot = _resource(resource)
        components = {lane: _lane(resource, lane) for lane in dest.lanes}
        if resource.bank in ("u", "g") and op.name == "ld_structured":
            stem = f"$response_{self.side}_" + self._site(slot)
            words = {c: self.t.app(f"{stem}_{c}") for c in sorted(set(components.values()))}
            mask = "".join("xyzw"[c] for c in words)
            self.event(f"{mode}_{mask}", *args, slot=slot, response=tuple(words.values()))
            return {lane: words[c] for lane, c in components.items()}
        elif resource.bank == "t":
            function = f"{mode}_{slot}"
            if op.name in _IMPLICIT_LOD:
                return self._quad(function, args, components)
        else:
            raise Unsupported(f"texture source {slot}")
        return {lane: self.t.app(f"{function}_{c}", *args) for lane, c in components.items()}

    def _alu(self, op: Op, which: int, lane: int, src: tuple[Operand, ...]) -> int:
        name = _DUAL[op.name][which] if op.name in _DUAL else op.name
        if name.startswith("dp"):
            width = int(name[-1])
            args = (*self.vector(src[0], width), *self.vector(src[1], width))
        else:
            args = tuple(self.read(a, lane, signed=op.name in _SIGNED) for a in src)
        if name == "mov":
            return args[0]
        if name in ("movc", "swapc"):
            test, yes, no = args
            if name == "swapc" and not which:
                yes, no = no, yes
            return self.t.app("select", test, yes, no)
        if name.startswith("deriv_"):
            return self._quad(name, args, {0: 0})[0]
        if any(a.precision for a in op.args):
            # The implementation can perform minimum-precision arithmetic at
            # different widths. Preserve the precision contract on the operator.
            name += "_mp" + "".join(str(a.precision) for a in op.args)
        return self.t.app(name, *args)

    def data(self, op: Op) -> None:
        if op.name.startswith(("store_", "atomic_")) or op.name == "sync":
            self.memory(op)
            return
        dests = destinations(op)
        if not dests:
            raise Unsupported(op.name)
        sources = op.args[len(dests):]
        sample = self.texture(op) if op.name.startswith(("sample", "gather", "ld")) else None
        # Both results, all swizzles and all relative indices see the old state.
        writes = {}
        for which, dest in enumerate(dests):
            if dest.bank == "null":
                continue
            if not dest.lanes:
                raise Unsupported("empty destination mask")
            for lane in dest.lanes:
                value = sample[lane] if sample else self._alu(op, which, lane, sources)
                if op.controls & 0x2000:
                    value = self.t.app("sat", value)
                if op.controls & (1 << (lane + 19)):
                    value = self.t.app("precise", value)
                if dest.precision:
                    value = self.t.app(f"precision{dest.precision}", value)
                for row, key in enumerate(self.targets(dest, lane)):
                    if key in writes:
                        raise Unsupported(f"overlapping write to {key}")
                    if dest.relative:
                        test = self.t.app("ieq", self._index(dest), self.t.word(row))
                        writes[key] = self.t.choose(test, value, self.previous(self.values, key))
                    else:
                        writes[key] = value
        self.values.update(writes)
