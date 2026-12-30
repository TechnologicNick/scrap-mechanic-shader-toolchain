"""Read the chunk directory and token boundaries of a DXBC shader.

The layout and numeric constants follow the Windows SDK's
d3d11TokenizedProgramFormat.hpp. Offsets into the program are in DWORDs,
including the version and length. No decimal disassembly is involved.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass

_CUSTOMDATA = 53
_PS_INPUTS = (98, 99, 100)  # dcl_input_ps, dcl_input_ps_sgv, dcl_input_ps_siv


@dataclass(frozen=True, slots=True)
class Instruction:
    offset: int
    words: tuple[int, ...]

    @property
    def opcode(self) -> int:
        return self.words[0] & 0x7FF


@dataclass(frozen=True, slots=True)
class Container:
    chunks: dict[str, bytes]
    program_tag: str
    offsets: dict[str, int]

    @property
    def program(self) -> bytes:
        return self.chunks[self.program_tag]

    def instructions(self) -> Iterator[Instruction]:
        data = self.program
        words = struct.unpack(f"<{len(data) // 4}I", data)
        cursor = 2
        while cursor < len(words):
            token = words[cursor]
            if token & 0x7FF == _CUSTOMDATA:
                if cursor + 1 >= len(words) or words[cursor + 1] < 2:
                    raise ValueError(f"invalid custom data at DWORD {cursor}")
                size = words[cursor + 1]
            else:
                size = (token >> 24) & 0x7F
            if not size or cursor + size > len(words):
                raise ValueError(f"invalid instruction length at DWORD {cursor}")
            yield Instruction(cursor, words[cursor : cursor + size])
            cursor += size

    def pixel_inputs(self) -> list[tuple[int, ...]]:
        """Include interpolation mode, destination register, mask and system value."""
        if struct.unpack_from("<I", self.program)[0] >> 16 != 0:
            return []
        return sorted(i.words for i in self.instructions() if i.opcode in _PS_INPUTS)


def parse(bytecode: bytes) -> Container:
    if len(bytecode) < 32 or bytecode[:4] != b"DXBC":
        raise ValueError("missing DXBC header")
    version, length, count = struct.unpack_from("<III", bytecode, 20)
    end = 32 + 4 * count
    if version != 1 or length != len(bytecode) or end > length:
        raise ValueError("invalid DXBC header or length")
    chunks = {}
    offsets = {}
    for offset in sorted(struct.unpack_from(f"<{count}I", bytecode, 32)):
        if offset < end or offset + 8 > length:
            raise ValueError("overlapping or truncated DXBC chunk")
        tag = bytecode[offset : offset + 4].decode("ascii")
        size = struct.unpack_from("<I", bytecode, offset + 4)[0]
        end = offset + 8 + size
        if tag in chunks or end > length:
            raise ValueError(f"duplicate or truncated {tag} chunk")
        chunks[tag] = bytecode[offset + 8 : end]
        offsets[tag] = offset + 8
    programs = chunks.keys() & {"SHEX", "SHDR"}
    if len(programs) != 1:
        raise ValueError("expected one SHEX or SHDR program in DXBC")
    tag = programs.pop()
    data = chunks[tag]
    if len(data) < 8 or struct.unpack_from("<I", data, 4)[0] * 4 != len(data):
        raise ValueError(f"invalid {tag} program length")
    return Container(chunks, tag, offsets)


def binary_comparison(baseline: bytes, candidate: bytes) -> dict:
    left, right = parse(baseline), parse(candidate)
    different = sorted(
        name for name in left.chunks.keys() | right.chunks.keys()
        if left.chunks.get(name) != right.chunks.get(name)
    )
    return {
        "dxbc_exact": baseline == candidate,
        "chunks_exact": not different,
        "changed_chunks": different,
        "program_exact": left.program_tag == right.program_tag and left.program == right.program,
    }
