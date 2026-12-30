"""Lossless, lazy DXBC comparisons for the offline reader.

The display uses disassembly, but line identity comes from the actual words
in the two binaries. Keep the whole containers so even an unprinted change
in a token, signature, reflection record or directory can be inspected.
"""

from __future__ import annotations

import base64
import gzip
import json
import re
from collections import Counter
from pathlib import Path

from . import dxbc
from .compare import normalized_assembly
from .hlsl import resolve_local_includes
from .proof.batch import Comparison, Source
from .sbc import D3DCompiler


_SITE = re.compile(r"^; (?:(original|rebuilt) DWORD (\d+)|join)$")
_SWAP = re.compile(r"; symmetry of (\w+) at (v\d+), oriented by v\d+$")


def swap_sites(item: Comparison, lines: dict[str, int]) -> list[tuple[str, int, int, str]]:
    """Count audited scalar premises by operator and attributed source text.

    Intern the text once across the library. Keep an example SSA value for
    each group in each variant. Never transfer an original-side location
    through the instruction alignment, which is only a display heuristic.
    """
    record = item.evidence.record
    if record["status"] != "conditional":
        return []
    files = [source.splitlines() for source in (item.source.files or {}).values()]
    locations = {
        offset: files[file][line - 1].strip()
        for offset, file, line, *_ in (item.locations or {}).get("points", [])
    }
    counts: Counter[tuple[str, int]] = Counter()
    examples = {}
    totals: Counter[str] = Counter()
    site = -3
    text = None
    for row in item.evidence.smt2.splitlines():
        if row.startswith("; ") and (match := _SITE.fullmatch(row)):
            side = match[1]
            site = -1 if side == "original" else -2 if side == "rebuilt" else -3
            text = locations.get(int(match[2])) if side == "rebuilt" else None
        elif "; symmetry of " in row and (match := _SWAP.search(row)):
            op, value = match.groups()
            if site == -2 and text:
                site = lines.setdefault(text, len(lines))
            key = op, site
            counts[key] += 1
            totals[op] += 1
            examples.setdefault(key, value)
    if totals != record["symmetry_instances"]:
        raise ValueError("solver and viewer operand swap counts differ")
    return [(op, index, n, examples[op, index]) for (op, index), n in counts.items()]


def exported_source(corpus: Path, root: Path, shader: dict, row: dict) -> Source:
    file = root / row["source"]
    paths = [row["source"], row["bindings"], *row["libraries"]]
    files = {p: (root / p).read_text(encoding="utf-8") for p in paths}
    hlsl = resolve_local_includes(files[row["source"]], file, root)
    source = Source.read(corpus, shader, hlsl)
    source.files = files
    return source


def _instructions(assembly: str) -> list[str]:
    """Group each multiline immediate constant buffer with its declaration."""
    rows = []
    depth = 0
    for line in assembly.splitlines():
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        if depth:
            rows[-1] += "\n" + line.rstrip()
        else:
            rows.append(line.rstrip())
        depth += line.count("{") - line.count("}")
    return rows


def _side(code: bytes, compiler: D3DCompiler, assembly: str | None = None) -> dict:
    container = dxbc.parse(code)
    decimal = assembly if assembly is not None else normalized_assembly(code, compiler)
    human = _instructions(decimal)
    exact = _instructions(normalized_assembly(code, compiler, hex_literals=True))
    offsets = [0, *(i.offset for i in container.instructions())]
    # The first row contains the profile and both program header DWORDs.
    # An unexpected disassembly format must never shift the token mapping.
    listing = []
    if len(human) == len(exact) == len(offsets):
        listing = [
            [line] if line == full else [line, full]
            for line, full in zip(human, exact, strict=True)
        ]
    comments = []
    for line in decimal.splitlines():
        if line.strip() and not line.startswith("//"):
            break
        comments.append(line.rstrip())
    return {
        "binary": base64.b64encode(code).decode("ascii"),
        "chunks": {
            tag: [container.offsets[tag], len(data)] for tag, data in container.chunks.items()
        },
        "program": container.program_tag,
        "offsets": offsets,
        "listing": listing,
        "reflection": comments,
    }


def diff_payload(
    item: Comparison, compiler: D3DCompiler, original_assembly: str, *, packing: dict | None = None,
) -> dict:
    data = {
        "record": item.evidence.record,
        "input": item.source.hlsl,
        "query": item.evidence.smt2,
        "original": _side(item.source.original, compiler, original_assembly),
        "rebuilt": _side(item.rebuilt, compiler) if item.rebuilt is not None else None,
    }
    if item.locations:
        data["sourceMap"] = item.locations
    if packing:
        data["packing"] = packing
    if item.restored:
        ordered = item.restored
        data["restored"] = {
            "rebuilt": _side(ordered.bytecode, compiler),
            "query": ordered.evidence.smt2,
            "sourceMap": ordered.locations,
        }
    if item.evidence.witness:
        data["witness"] = item.evidence.witness
    # Keep index.html fast even for a 4,500-instruction program. Load and
    # expand just the selected comparison, with no network or server.
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    return {
        "id": item.source.shader["selector"][10:],
        "gzip": base64.b64encode(gzip.compress(raw, compresslevel=3, mtime=0)).decode("ascii"),
    }
