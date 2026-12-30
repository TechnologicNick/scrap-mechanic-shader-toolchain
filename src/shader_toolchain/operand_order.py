"""Apply a small, auditable set of permutations to FXC's own token stream.

A plan contains only (instruction DWORD offset, XYZW lane mask) pairs. The
emitter never sees the reference shader. Acceptance requires a separate
ordered equivalence proof over the serialized result.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from . import dxbc, dxbc_writer
from .proof.tokens import Operand, Unsupported, _operation, _Reader

Plan = tuple[tuple[int, int], ...]
_ALLOWED = {"add", "mul", "mad", "min", "max", "dp2", "dp3", "dp4"}
_MASK = 0xF0  # destination components in the operand token


@dataclass
class Emission:
    bytecode: bytes
    # A split maps two instructions back to the same release FXC source line.
    offsets: dict[int, tuple[int, ...]]
    splits: int

    def locations(self, original: dict | None) -> dict | None:
        if not original:
            return None
        points = []
        for offset, *rest in original["points"]:
            targets = self.offsets[offset]
            # An assignment note can refer to lanes written by the other half.
            for target in targets:
                points.append([target, *(rest if len(targets) == 1 else rest[:2])])
        return {**original, "points": points}


def _overwrites(dest: Operand, first: int, second: int, sources: tuple[Operand, ...]) -> bool:
    """Would issuing 'first' change a register lane read by 'second'?"""
    for arg in sources:
        if arg.slot != dest.slot:
            continue
        if arg.mask or len(arg.lanes) not in (1, 4):
            raise Unsupported("unexpected swizzle in split ALU operation")
        for lane in dest.lanes:
            read = arg.lanes[lane if len(arg.lanes) == 4 else 0]
            if second & (1 << lane) and first & (1 << read):
                return True
    return False


def _permute(inst: dxbc.Instruction, mask: int) -> tuple[tuple[int, ...], ...]:
    op = _operation(inst)
    if op.name not in _ALLOWED or op.extensions or any(a.precision for a in op.args):
        raise Unsupported(f"cannot permute {op.name} at DWORD {inst.offset}")
    dest, a, b, *_ = op.args
    words = inst.words
    full = (words[1] & _MASK) >> 4
    if not dest.mask or dest.bank not in {"r", "o"} or not mask or mask & ~full:
        raise Unsupported(f"invalid destination mask at DWORD {inst.offset}")

    # The complete operand spans include literals, modifiers and addressing.
    # Preserve the third source of MAD, any saturation and every other bit.
    reader = _Reader(words)
    reader.operand()
    p = reader.i
    reader.operand()
    q = reader.i
    reader.operand()
    end = reader.i
    flipped = words[:p] + words[q:end] + words[p:q] + words[end:]
    if mask == full:
        return (flipped,)
    if op.name.startswith("dp") or op.controls & ~0x2000:
        raise Unsupported(f"cannot split {op.name} at DWORD {inst.offset}")

    # Two swizzles of one register can be interleaved in a single instruction.
    if (
        a.bank == b.bank and a.bank in {"r", "v"} and a.indices == b.indices and a.modifier == b.modifier
        and not a.mask and not b.mask and len(a.lanes) == len(b.lanes) == 4
    ):
        result = list(words)
        for lane in dest.lanes:
            if mask & (1 << lane):
                diff = (words[p] ^ words[q]) & (3 << (4 + 2 * lane))
                result[p] ^= diff
                result[q] ^= diff
        return (tuple(result),)

    # Otherwise use two disjoint writes. Reject cyclic data dependencies,
    # including via a dynamic address or the unswapped MAD addend.
    if any(arg.relative for arg in op.args):
        raise Unsupported("cannot split indirect addressing")
    keep = full ^ mask
    left = (words[0], words[1] & ~(mask << 4), *words[2:])
    right = (flipped[0], flipped[1] & ~(keep << 4), *flipped[2:])
    if not _overwrites(dest, keep, mask, op.args[1:]):
        return left, right
    if not _overwrites(dest, mask, keep, op.args[1:]):
        return right, left
    raise Unsupported(f"cyclic lane dependency at DWORD {inst.offset}")


def _statistics(data: bytes, added: int) -> bytes:
    # SM5 STAT DWORDs 0 and 4 are InstructionCount and FloatInstructionCount.
    if len(data) != 37 * 4:
        raise Unsupported("unknown SM5 STAT layout")
    stats = list(struct.unpack("<37I", data))
    stats[0] += added
    stats[4] += added
    return struct.pack("<37I", *stats)


def apply(fxc: bytes, plan: Plan) -> Emission:
    """Emit only checked source permutations on a valid SM5 FXC release blob."""
    by_offset = {}
    last = 1
    for offset, mask in plan:
        if type(offset) is not int or type(mask) is not int or offset <= last or not 1 <= mask <= 15:
            raise Unsupported("expected increasing instruction offsets and nonempty XYZW masks")
        by_offset[offset] = mask
        last = offset

    blob = dxbc.parse(fxc)
    words = list(struct.unpack_from("<II", blob.program))
    if words[0] not in {0x50, 0x10050, 0x50050}:
        raise Unsupported("operand order restoration requires SM5.0")
    offsets = {}
    splits = 0
    for inst in blob.instructions():
        mask = by_offset.pop(inst.offset, 0)
        pieces = _permute(inst, mask) if mask else (inst.words,)
        targets = []
        for piece in pieces:
            targets.append(len(words))
            words.extend(piece)
        offsets[inst.offset] = tuple(targets)
        splits += len(pieces) - 1
    if by_offset:
        raise Unsupported(f"no instruction starts at DWORD {min(by_offset)}")
    if not plan:
        return Emission(fxc, offsets, 0)
    words[1] = len(words)
    chunks = blob.chunks.copy()
    chunks[blob.program_tag] = struct.pack(f"<{len(words)}I", *words)
    if splits:
        chunks["STAT"] = _statistics(chunks.get("STAT", b""), splits)
    return Emission(dxbc_writer.serialize(chunks), offsets, splits)
