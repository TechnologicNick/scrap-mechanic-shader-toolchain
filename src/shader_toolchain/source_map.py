"""FXC instruction locations for the offline viewer.

Only the ordinary, uninstrumented compile is a proof input. Recover line
information with a second compile and require matching instruction tokens
before transferring any locations. Never ship the debug blob or its paths.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import PurePosixPath

from . import dxbc
from .hlsl import LOCAL_INCLUDE
from .sbc import D3DCompiler


_LINE = re.compile(r'^#line\s+(\d+)(?:\s+"([^"]*)")?$')
_OFFSET = re.compile(r"^0x([0-9A-Fa-f]+):\s*(.*)$")
_NOP = (0x0100003A,)


def _line_index(source: str, files: dict[str, str]) -> dict[int, tuple[int, int]]:
    """Match expanded lines to the exact standalone files shown by the reader.

    Include expansion can trim trailing whitespace and adjacent empty lines.
    Match the complete sequence of nonempty lines, including repetitions, in
    inclusion order. Never guess a location by searching for a snippet.
    """
    if not files or re.search(r"^\s*#\s*line\b", source, re.MULTILINE):
        return {}
    numbers = {name: index for index, name in enumerate(files)}

    def lines(name: str, parents: tuple[str, ...]) -> Iterator[tuple[int, int, str]]:
        if name in parents or name not in files:
            raise ValueError("unmapped include")
        for number, line in enumerate(files[name].splitlines(), 1):
            if match := LOCAL_INCLUDE.fullmatch(line):
                target = PurePosixPath(name).parent / match[1].replace("\\", "/")
                yield from lines(str(target), (*parents, name))
            elif line.strip():
                yield numbers[name], number, line.rstrip()

    result = {}
    locations = lines(next(iter(files)), ())
    for index, text in enumerate(source.splitlines(), 1):
        if not text.strip():
            continue
        location = next(locations, None)
        if not location or location[2] != text.rstrip():
            return {}
        result[index] = location[:2]
    return result if next(locations, None) is None else {}


def _offsets(release: dxbc.Container, debug: dxbc.Container) -> dict[int, int]:
    """Debug byte offsets to release DWORD offsets, in instruction order."""
    if release.program_tag != debug.program_tag or release.program[:4] != debug.program[:4]:
        return {}
    if release.program == debug.program:
        return {4 * op.offset: op.offset for op in release.instructions()}
    # /Od + /Zi can insert one-word NOPs for breakpoints. Skip only
    # these additional tokens. Any changed release instruction rejects the map.
    release_ops = iter(release.instructions())
    target = next(release_ops, None)
    matched = {}
    for op in debug.instructions():
        if op.words == _NOP:
            continue
        if not target or target.words != op.words:
            return {}
        matched[4 * op.offset] = target.offset
        target = next(release_ops, None)
    return matched if target is None else {}


def _locations(
    assembly: str, offsets: dict[int, int], lines: dict[int, tuple[int, int]],
) -> list[list]:
    """Read only FXC's offset-prefixed instruction rows and location directives."""
    result = []
    position = None
    seen = set()
    for line in assembly.splitlines():
        line = line.strip()
        if line.startswith("#line"):
            match = _LINE.fullmatch(line)
            if not match:
                return []
            filename = match[2]
            if filename and filename.replace("\\", "/").split("/")[-1] != "reconstructed.hlsl":
                return []
            position = lines.get(int(match[1]))
        elif match := _OFFSET.fullmatch(line):
            address = int(match[1], 16)
            if address == 0 and not seen and match[2] in ("cs_5_0", "vs_5_0", "ps_5_0"):
                continue  # The version and program length precede the first opcode.
            if address not in offsets:
                if match[2].strip() == "nop":
                    continue
                return []
            if address in seen:
                return []
            seen.add(address)
            if position:
                point = [offsets[address], *position]
                comment = match[2].partition("//")[2].strip()
                # FXC also prints "Prior locations" at joins. These are
                # historical values, not assignments by this instruction.
                if " <- " in comment and not any(c in comment for c in ":/\\"):
                    point.append(comment)
                result.append(point)
    return result if seen == offsets.keys() else []


def source_map(
    compiler: D3DCompiler, shader: dict, source: str, release: bytes, files: dict[str, str],
) -> dict | None:
    """Map a release instruction to its file index, line and optional register names."""
    try:
        index = _line_index(source, files)
        if not index:
            return None
        probe = compiler.compile_variant(source, shader, debug=True)
        a, b = dxbc.parse(release), dxbc.parse(probe)
        offsets = _offsets(a, b)
        if not offsets:
            return None
        assembly = compiler.to_assembly(probe, offsets=True).decode("utf-8", errors="replace")
        points = _locations(assembly, offsets, index)
    except (RuntimeError, ValueError):
        # Debug support is optional. A failed debug compile or unfamiliar
        # disassembler format must never change a validation result.
        return None
    if not points:
        return None
    return {"points": points, "extraNops": (len(b.program) - len(a.program)) // 4}
