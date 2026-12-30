"""Measure whether real SM5 instructions keep their bits when factors swap.

This is a falsification test, completely separate from the universal proofs.
Echo the input words in three uint lanes and store the result in the fourth.
Read operand order from the DXBC since FXC can commute even explicit min().
"""

from __future__ import annotations

import hashlib
import json
import struct
import tempfile
from collections import Counter
from dataclasses import replace
from pathlib import Path

from . import dxbc
from .gpu_fuzz import run_harness
from .proof.control import execute
from .proof.solver import verify_bytecodes
from .proof.terms import Terms
from .proof.tokens import decode
from .publish import publish_new
from .reconstruct import ToolchainError, repository_root
from .sbc import D3DCompiler


WORDS = (
    0, 0x80000000, 1, 0x80000001, 0x007FFFFF, 0x807FFFFF, 0x00800000, 0x80800000,
    0x3F800000, 0xBF800000, 0x7F7FFFFF, 0xFF7FFFFF, 0x7F800000, 0xFF800000,
    0x7FC00000, 0xFFC33333, 0x7FA11111, 0x7FC77777,
)
OPERATIONS = {
    "min": "min(a, b)", "max": "max(a, b)", "add": "a + b", "mul": "a * b",
    "mad": "mad(a, b, c)",
}
_WIDTH = len(WORDS) ** 2


def _source(op: str, swap: bool) -> str:
    values = ", ".join(f"0x{v:08x}u" for v in WORDS)
    return f"""RWStructuredBuffer<uint4> outputs : register(u0);
static const uint words[{len(WORDS)}] = {{ {values} }};

[numthreads(1, 1, 1)]
void main(uint3 id : SV_DispatchThreadID)
{{
    uint n = id.x + {_WIDTH} * id.y;
    float x = asfloat(words[n % {len(WORDS)}]);
    float y = asfloat(words[n / {len(WORDS)} % {len(WORDS)}]);
    float c = asfloat(words[n / {_WIDTH}]);
    float a = {'y' if swap else 'x'};
    float b = {'x' if swap else 'y'};
    outputs[n] = uint4(asuint(x), asuint(y), asuint(c), asuint({OPERATIONS[op]}));
}}
"""


def _orientation(op: str, blob: bytes) -> bool:
    """Return true for the binary with X as the first source operand."""
    program = decode(dxbc.parse(blob))
    terms = Terms()
    trace = execute(terms, program, "original", {})
    if len(trace.events) != 1 or trace.events[0].kind != "store_structured_xyzw":
        raise ToolchainError(f"{op}: expected a single four-word store")
    _, _, x, y, z, value = trace.events[0].args
    actual, args = terms.nodes[value]
    extra = (z,) if op == "mad" else ()
    if actual != op or x == y or args not in ((x, y, *extra), (y, x, *extra)):
        raise ToolchainError(f"{op}: FXC did not emit the requested operation on the echoed words")
    return args[0] == x


def _compile(compiler: D3DCompiler, op: str, output: Path, cross_check: bool) -> dict:
    sides = {}
    for swap in (False, True):
        source = _source(op, swap)
        code = compiler.compile(source, "main", "cs_5_0", release=True)
        side = "xy" if _orientation(op, code) else "yx"
        sides[side] = code
        (output / (side + ".dxbc")).write_bytes(code)
        (output / (side + ".hlsl")).write_bytes(source.encode())
    if len(sides) != 2:
        raise ToolchainError(f"{op}: FXC emitted the same operand order twice")
    a, b = sides["xy"], sides["yx"]
    # Reject any scheduling or register allocation differences. This test
    # isolates exactly one changed pair of input operands.
    left, right = (decode(dxbc.parse(blob)) for blob in (a, b))
    changed = [
        (x, y) for x, y in zip(left.body, right.body, strict=True) if x != y
    ]
    if len(changed) != 1 or changed[0][0].name != op:
        raise ToolchainError(f"{op}: the probe pair differs beyond one instruction")
    x, y = changed[0]
    dst, first, second, *rest = x.args
    if y != replace(x, args=(dst, second, first, *rest)) or replace(
        left, body=right.body,
    ) != right:
        raise ToolchainError(f"{op}: the probe differs beyond one operand swap")
    proof = verify_bytecodes(a, b, cross_check=cross_check)
    if proof.record["status"] != "conditional" or proof.record["symmetry_instances"] != {op: 1}:
        raise ToolchainError(f"{op}: expected exactly one swap in the synthetic proof")
    (output / "query.smt2").write_bytes(proof.smt2.encode())
    return proof.record


def _word(bits: int) -> str:
    return f"0x{bits:08x}"


def _difference(a: int, b: int) -> str:
    x, y = a & 0x7FFFFFFF, b & 0x7FFFFFFF
    if not (x or y):
        return "zero sign"
    if min(x, y) > 0x7F800000:
        return "NaN bits"
    if max(x, y) < 0x00800000:
        return "subnormal or zero"
    return "other"


def _measure(op: str, xy: bytes, yx: bytes) -> dict:
    size = _WIDTH * (len(WORDS) if op == "mad" else 1)
    if len(xy) != len(yx) or len(xy) != 16 * size:
        raise ToolchainError(f"{op}: incomplete device readback")
    counts = Counter()
    examples = {}
    for i, (a, b) in enumerate(zip(
        struct.iter_unpack("<4I", xy), struct.iter_unpack("<4I", yx), strict=True,
    )):
        inputs = (WORDS[i % len(WORDS)], WORDS[i // len(WORDS) % len(WORDS)], WORDS[i // _WIDTH])
        if a[:3] != inputs or b[:3] != inputs:
            raise ToolchainError(f"{op}: echoed input words changed at index {i}")
        if a[3] != b[3]:
            kind = _difference(a[3], b[3])
            counts[kind] += 1
            if kind not in examples:
                args = inputs if op == "mad" else inputs[:2]
                examples[kind] = {
                    "inputs": list(map(_word, args)), "xy": _word(a[3]), "yx": _word(b[3]),
                }
    return {
        "cases": size, "differing": sum(counts.values()), "by_kind": dict(counts),
        "examples": examples,
        "readback_sha256": [hashlib.sha256(buf).hexdigest() for buf in (xy, yx)],
    }


def _dispatch(op: str, root: Path, device: str, harness: Path) -> tuple[str, dict]:
    height = len(WORDS) if op == "mad" else 1
    capture = root / device
    command = [
        str(harness), "--stage", "compute", "--cases", "1",
        "--baseline", str(root / "xy.dxbc"), "--candidate", str(root / "yx.dxbc"),
        "--width", str(_WIDTH), "--height", str(height), "--thread-group", "1,1,1",
        "--output-components", "1", "--texture-outputs", "0",
        "--structured-outputs", f"0:{_WIDTH * height}:16",
        "--capture-dir", str(capture), "--bitwise",
    ]
    if device == "warp":
        command.append("--warp")
    report = run_harness(command)
    measurement = _check_readback(op, capture, device, report)
    (capture / "comparison.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report["adapter"], measurement


def _check_readback(op: str, capture: Path, device: str, report: dict) -> dict:
    result = _measure(
        op, (capture / "baseline.bin").read_bytes(), (capture / "candidate.bin").read_bytes(),
    )
    changed = result["differing"]
    if (
        report["driver"] != device or report["tested_cases"] != 1 or not report["bitwise"]
        or report["passed"] != (changed == 0) or report["stage"] != "compute"
        or report["compared_values"] != 4 * result["cases"]
        or report["exact_values"] != report["compared_values"] - changed
        or report.get("differing_values", 0) != changed
    ):
        raise ToolchainError(f"{op}: device report disagrees with captured words")
    if changed:
        replay = report["replay"]
        if (replay["baseline_changed_values"] or replay["candidate_changed_values"]
                or replay["pair_differing_values"] != changed):
            raise ToolchainError(f"{op}: unstable device replay")
    return result


def probe_fp32(
    *, device: str = "both", harness: Path | None = None, evidence: Path | None = None,
    cross_check: bool = False,
) -> dict:
    if device not in ("hardware", "warp", "both"):
        raise ValueError(f"unknown D3D11 device {device}")
    harness = harness or repository_root() / "build" / "gpu_diff" / "sm-gpu-diff.exe"
    if not harness.is_file():
        raise ToolchainError(r"Build the GPU harness with .\scripts\build-gpu-harness.ps1 first")
    if evidence:
        if evidence.exists() or evidence.is_symlink():
            raise ToolchainError(f"output path already exists: {evidence}")
        evidence.parent.mkdir(parents=True, exist_ok=True)
    compiler = D3DCompiler()
    requested = ("hardware", "warp") if device == "both" else (device,)
    devices = {d: {"operations": {}} for d in requested}
    result = {
        "format_version": 1, "input_words": list(map(_word, WORDS)),
        "devices": devices, "probes": {},
    }
    with tempfile.TemporaryDirectory(dir=evidence.parent if evidence else None) as temp:
        output = Path(temp) / "probes"
        for op in OPERATIONS:
            directory = output / op
            directory.mkdir(parents=True)
            result["probes"][op] = _compile(compiler, op, directory, cross_check)
            for name, row in devices.items():
                adapter, measurement = _dispatch(op, directory, name, harness)
                if row.setdefault("adapter", adapter) != adapter:
                    raise ToolchainError(f"{name} adapter changed during the probe")
                row["operations"][op] = measurement
        for row in devices.values():
            for field in ("cases", "differing"):
                row[field] = sum(m[field] for m in row["operations"].values())
        if evidence:
            (output / "devices.json").write_bytes((json.dumps(result, indent=2) + "\n").encode())
            publish_new(output, evidence)
    return result
