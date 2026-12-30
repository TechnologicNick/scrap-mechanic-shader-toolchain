"""Decode the SM5 subset handled by the translation validator.

Numbers and bitfields are from d3d11TokenizedProgramFormat.hpp. The proof
domain is valid FXC bytecode. Unknown instructions, extra operands and modes
outside the modeled subset stop validation, including in dead code.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from ..dxbc import Container, Instruction


class Unsupported(ValueError):
    """The validator cannot establish equivalence for this program."""


# Opcode -> (name, number of operands including destinations).
_OPS = {
    0: ("add", 3), 1: ("and", 3), 2: ("break", 0), 3: ("breakc", 1),
    7: ("continue", 0), 8: ("continuec", 1), 11: ("deriv_rtx", 2),
    12: ("deriv_rty", 2), 13: ("discard", 1), 14: ("div", 3),
    15: ("dp2", 3), 16: ("dp3", 3), 17: ("dp4", 3), 18: ("else", 0),
    21: ("endif", 0), 22: ("endloop", 0), 24: ("eq", 3), 25: ("exp", 2),
    26: ("frc", 2), 27: ("ftoi", 2), 28: ("ftou", 2), 29: ("ge", 3),
    30: ("iadd", 3), 31: ("if", 1), 32: ("ieq", 3), 33: ("ige", 3),
    34: ("ilt", 3), 35: ("imad", 4), 36: ("imax", 3), 37: ("imin", 3),
    38: ("imul", 4), 39: ("ine", 3), 40: ("ineg", 2), 41: ("ishl", 3),
    42: ("ishr", 3), 43: ("itof", 2), 45: ("ld", 3), 47: ("log", 2),
    48: ("loop", 0), 49: ("lt", 3), 50: ("mad", 4), 51: ("min", 3),
    52: ("max", 3), 54: ("mov", 2), 55: ("movc", 4), 56: ("mul", 3),
    57: ("ne", 3), 58: ("nop", 0), 59: ("not", 2), 60: ("or", 3),
    62: ("ret", 0), 63: ("retc", 1), 64: ("round_ne", 2), 65: ("round_ni", 2),
    66: ("round_pi", 2), 67: ("round_z", 2), 68: ("rsq", 2), 69: ("sample", 4),
    70: ("sample_c", 5), 71: ("sample_c_lz", 5), 72: ("sample_l", 5),
    73: ("sample_d", 6), 74: ("sample_b", 5), 75: ("sqrt", 2),
    77: ("sincos", 3), 78: ("udiv", 4), 79: ("ult", 3), 80: ("uge", 3),
    81: ("umul", 4), 82: ("umad", 4), 83: ("umax", 3), 84: ("umin", 3),
    85: ("ushr", 3), 86: ("utof", 2), 87: ("xor", 3), 109: ("gather4", 4),
    122: ("deriv_rtx_coarse", 2), 123: ("deriv_rtx_fine", 2),
    124: ("deriv_rty_coarse", 2), 125: ("deriv_rty_fine", 2),
    126: ("gather4_c", 5), 127: ("gather4_po", 5), 128: ("gather4_po_c", 6),
    129: ("rcp", 2), 130: ("f32tof16", 2), 131: ("f16tof32", 2),
    134: ("countbits", 2), 135: ("firstbit_hi", 2), 136: ("firstbit_lo", 2),
    138: ("ubfe", 4), 139: ("ibfe", 4), 140: ("bfi", 5), 141: ("bfrev", 2),
    142: ("swapc", 5), 164: ("store_uav_typed", 3), 167: ("ld_structured", 4),
    168: ("store_structured", 4), 173: ("atomic_iadd", 3), 176: ("atomic_umax", 3),
    190: ("sync", 0),
}

# Operand type -> (file, number of index dimensions)
_FILES = {
    0: ("r", 1), 1: ("v", 1), 2: ("o", 1), 3: ("x", 2), 4: ("literal", 0),
    6: ("s", 1), 7: ("t", 1), 8: ("cb", 2), 9: ("icb", 1), 12: ("depth", 0),
    13: ("null", 0), 30: ("u", 1), 31: ("g", 1), 32: ("thread", 0),
    33: ("group", 0), 34: ("local", 0), 36: ("flat", 0),
    38: ("depthGE", 0), 39: ("depthLE", 0),
}
# Keep external declarations verbatim, including unused lanes and global flags.
_EXTERNAL = {88, 89, 90, *range(95, 104), 106, 155, 156, 158, 160, 162}
_FLOW = {"break", "continue", "else", "endif", "loop", "endloop", "ret", "nop"}
_TEST = {"if", "breakc", "continuec", "retc", "discard"}
_EXTENDED = 1 << 31


@dataclass(frozen=True, slots=True)
class Operand:
    bank: str
    indices: tuple[int, ...]
    relative: Operand | None  # optional offset on the final index
    lanes: tuple[int, ...]
    mask: bool
    modifier: int
    precision: int
    bits: tuple[int, ...] = ()

    @property
    def slot(self) -> str:
        return self.bank + (str(self.indices[0]) if self.indices else "")


@dataclass(frozen=True, slots=True)
class Op:
    offset: int
    name: str
    args: tuple[Operand, ...]
    controls: int
    extensions: tuple[int, ...]


@dataclass(slots=True)
class Program:
    declarations: list[tuple[int, ...]] = field(default_factory=list)
    dimensions: dict[str, int] = field(default_factory=dict)
    arrays: dict[str, tuple[int, int]] = field(default_factory=dict)
    constants: tuple[int, ...] = ()
    body: list[Op] = field(default_factory=list)


class _Reader:
    def __init__(self, words: tuple[int, ...]):
        self.words = words
        self.i = 1

    def take(self) -> int:
        value = self.words[self.i]
        self.i += 1
        return value

    def operand(self, *, nested: bool = False) -> Operand:
        token = self.take()
        kind = (token >> 12) & 255
        if kind not in _FILES:
            raise Unsupported(f"operand type {kind}")
        bank, rank = _FILES[kind]
        if (token >> 20) & 3 != rank:
            raise Unsupported(f"index rank for {bank}")
        size, mode = token & 3, (token >> 2) & 3
        mask = False
        if size == 0:
            lanes = ()
        elif size == 1:
            lanes = (0,)
        elif size == 2 and bank == "literal":
            lanes = (0, 1, 2, 3)
        elif size == 2 and mode == 0:
            mask = True
            lanes = tuple(i for i in range(4) if token & (16 << i))
        elif size == 2 and mode == 1:
            lanes = tuple((token >> (4 + 2 * i)) & 3 for i in range(4))
        elif size == 2 and mode == 2:
            lanes = ((token >> 4) & 3,)
        else:
            raise Unsupported(f"component selection {size}/{mode}")

        modifier = precision = 0
        if token & _EXTENDED:
            extra = self.take()
            if extra & ~0x1C0C0 != 1:
                raise Unsupported(f"operand extension {extra:#x}")
            modifier, precision = (extra >> 6) & 3, (extra >> 14) & 7
            if precision not in (0, 1, 2, 4, 5):
                raise Unsupported(f"minimum precision {precision}")
        relative = None
        indices = []
        for i in range(rank):
            mode = (token >> (22 + 3 * i)) & 7
            if mode not in (0, 2, 3):
                raise Unsupported(f"index representation {mode}")
            indices.append(self.take() if mode != 2 else 0)
            if mode:
                if nested or i != rank - 1 or bank not in ("cb", "icb", "x"):
                    raise Unsupported(f"relative {bank} index")
                relative = self.operand(nested=True)
        bits = tuple(self.take() for _ in lanes) if bank == "literal" else ()
        return Operand(bank, tuple(indices), relative, lanes, mask, modifier, precision, bits)


def _operation(inst: Instruction) -> Op:
    if inst.opcode not in _OPS:
        raise Unsupported(f"opcode {inst.opcode}")
    name, count = _OPS[inst.opcode]
    head = inst.words[0]
    controls = head & 0x00FFF800
    if name in _TEST:
        allowed = 1 << 18
    elif name == "sync":
        allowed = 0x7800
    elif name in _FLOW or name.startswith(("store_", "atomic_")):
        allowed = 0
    else:
        allowed = 0x00782000  # precise component mask and saturate
    if controls & ~allowed:
        raise Unsupported(f"{name} controls {controls:#x}")
    reader = _Reader(inst.words)
    extensions = []
    while head & _EXTENDED:
        head = reader.take()
        if head & 63 not in (1, 2, 3) or not name.startswith(("ld", "sample", "gather")):
            raise Unsupported(f"{name} extension {head:#x}")
        extensions.append(head)
    args = tuple(reader.operand() for _ in range(count))
    if reader.i != len(inst.words):
        raise Unsupported(f"extra tokens in {name}")
    return Op(inst.offset, name, args, controls, tuple(extensions))


def _decode(program: Program, inst: Instruction) -> None:
    code, words = inst.opcode, inst.words
    if code not in _EXTERNAL and code not in (53, 104, 105):
        program.body.append(_operation(inst))
        return
    if program.body:
        raise Unsupported("declaration after executable code")
    if code == 53:
        if words[0] >> 11 != 3 or len(words) % 4 != 2 or program.constants:
            raise Unsupported("unexpected custom data")
        program.constants = words[2:]
    elif code == 104:
        if len(words) != 2:
            raise Unsupported("temporary count")
    elif code == 105:
        _, index, rows, width = words
        if not (0 < rows <= 4096 and 1 <= width <= 4):
            raise Unsupported("indexable temporary shape")
        program.arrays[f"x{index}"] = rows, width
    else:
        program.declarations.append(words)
        if code in (88, 156):
            slot = _Reader(words).operand().slot
            program.dimensions[slot] = (words[0] >> 11) & 31
        if code in (158, 160, 162):
            program.dimensions[_Reader(words).operand().slot] = 12


def decode(container: Container) -> Program:
    version = struct.unpack_from("<I", container.program)[0]
    if version not in (0x50, 0x10050, 0x50050):
        raise Unsupported(f"shader version {version:#x}")
    program = Program()
    for inst in container.instructions():
        try:
            _decode(program, inst)
        except (ValueError, IndexError) as error:
            detail = str(error) if isinstance(error, ValueError) else "truncated operand"
            raise Unsupported(f"DWORD {inst.offset}: {detail}") from error
    program.declarations.sort()
    return program
