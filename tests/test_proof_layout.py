"""Small token programs that isolate register allocation and MOV scheduling."""

import base64
import json
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from shader_toolchain.dxbc import Container
from shader_toolchain.proof.layout import classify_layout
from shader_toolchain.proof.tokens import decode


def op(code, *words):
    return [code | ((1 + len(words)) << 24), *words]


def program(*instructions):
    body = op(104, 2) + sum(instructions, []) + op(62)
    return struct.pack(f"<{len(body) + 2}I", 0x50, len(body) + 2, *body)


def stream(code):
    base = Container({"SHEX": code}, "SHEX", {})
    stats = [0] * 37
    stats[0] = len(list(base.instructions())) - 1
    stats[19] = sum(inst.opcode == 54 for inst in base.instructions())
    return Container({"SHEX": code, "STAT": struct.pack("<37I", *stats)}, "SHEX", {})


def classify(a, b):
    left, right = stream(a), stream(b)
    return classify_layout(left, right, decode(left), decode(right))


def dest(lane):
    return 0x100002 | (0x10 << lane)


def src(lane):
    return 0x10000A | (lane << 4)


INPUT, OUTPUT = 0x10100A, 0x102012


def branch(lane, *, other=None, read=None):
    return program(
        op(31 | 0x40000, INPUT, 0),  # if_nz v0.x
        op(54, dest(lane), 0, INPUT | 0x10, 0),
        op(18),  # else
        op(54, dest(lane if other is None else other), 0, INPUT | 0x20, 0),
        op(21),  # endif
        op(54, OUTPUT, 0, src(lane if read is None else read), 0),
    )


def loop(lane, *, update=None, value=1, condition=0):
    return program(
        op(54, dest(lane), 0, INPUT, 0),
        op(48),  # loop
        op(3 | 0x40000, INPUT | (condition << 4), 0),  # breakc_nz
        op(30, dest(lane if update is None else update), 0, src(lane), 0, 0x4001, value),
        op(22),  # endloop
        op(54, OUTPUT, 0, src(lane), 0),
    )


def sample(swizzle, *, read=2, resource=1, modifier=0):
    # The return-channel selection lives on t1. Both programs write r0.xyzw.
    return program(
        op(74, 0x1000F2, 0, INPUT, 0, 0x107006 | (swizzle << 4), resource,
           0x106000, 3, 0x4001, 0),
        op(54 | modifier, OUTPUT, 0, src(read), 0),
    )


def early_return(lane, *, dead=True):
    clobber = op(54, dest(0), 0, INPUT | 0x10, 0)
    return program(
        op(54, dest(lane), 0, INPUT, 0),
        op(31 | 0x40000, INPUT, 0),
        op(62) if dead else op(58),  # ret or nop
        clobber,
        op(21),
        op(54, OUTPUT, 0, src(lane), 0),
    )


def slide(first, *, overwrite=False, consume=False, touch_output=False):
    # Move o0.x = r0.z across a scalar multiply in a different component.
    write = op(54, OUTPUT, 0, src(2), 0)
    target = OUTPUT if touch_output else dest(2 if overwrite else 1)
    mul = op(56, target, 0, 0x10200A if consume else INPUT, 0, 0x4001, 0x40000000)
    return program(op(54, dest(2), 0, INPUT, 0), *([write, mul] if first else [mul, write]))


LANES = {"kind": "temporary-lanes", "registers": ["r0"]}
MOV = {"kind": "move", "original": 9, "rebuilt": 16, "crossed": 1}
COPY = {"kind": "self-copy", "rebuilt": 9, "component": "r0.w"}


def copy_pair(*, source=3, slot=0, flags=0, defined=3, output=3):
    init = op(54, dest(defined), 0, INPUT, 0)
    final = op(54, OUTPUT, 0, src(3), 0)
    extra = op(54 | flags, dest(3), 0, src(source), slot)
    return program(init, final), program(init, extra, op(54, OUTPUT, 0, src(output), 0))


def cases():
    yield branch(0), branch(1), {**LANES, "instructions": 3}
    yield branch(0), branch(1, other=0), None
    yield branch(0), branch(1, read=2), None
    yield early_return(0), early_return(1), {**LANES, "instructions": 2}
    yield early_return(0, dead=False), early_return(1, dead=False), None
    yield loop(0), loop(3), {**LANES, "instructions": 3}
    # The first visit works. Only propagation along the backedge exposes the bug.
    yield loop(0), loop(3, update=1), None
    yield loop(0), loop(3, value=2), None
    yield loop(0), loop(3, condition=1), None
    yield sample(0xe4), sample(0xb4, read=3), {**LANES, "instructions": 2}
    yield sample(0xe4), sample(0xb4), None
    yield sample(0xe4), sample(0xb4, read=3, resource=2), None
    yield sample(0xe4), sample(0xb4, read=3, modifier=0x2000), None
    yield slide(True), slide(False), MOV
    for hazard in ("overwrite", "consume", "touch_output"):
        yield slide(True, **{hazard: True}), slide(False, **{hazard: True}), None
    yield slide(False), slide(True), {**MOV, "original": 16, "rebuilt": 9}
    yield *copy_pair(), COPY
    for edit in ({"source": 2}, {"slot": 1}, {"flags": 0x2000}, {"defined": 2}, {"output": 1}):
        yield *copy_pair(**edit), None


@pytest.mark.parametrize(("a", "b", "expected"), list(cases()), ids=lambda x: "" if isinstance(x, bytes) else None)
def test_layout(a, b, expected):
    assert classify(a, b) == expected


def test_extra_mov_needs_the_expected_statistics():
    left, right = map(stream, copy_pair())
    x, y = decode(left), decode(right)
    assert classify_layout(left, right, x, y) == COPY
    right.chunks["STAT"] = left.chunks["STAT"]
    assert classify_layout(left, right, x, y) is None
    del right.chunks["STAT"]
    assert classify_layout(left, right, x, y) is None


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline checker")
def test_offline_checker_traces_temporary_uses_backwards_through_the_binary():
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader"
    script = r"""
const assert = require("node:assert/strict");
const read = require("./binary.js"), explain = require("./layout.js");
function stream(raw) {
  const chunks = new Map([["OSGN", Uint8Array.of(0,0,0,0,8,0,0,0)]]);
  chunks.set("STAT", Buffer.from(raw[1], "base64"));
  return {chunks, program: "SHEX", code: Buffer.from(raw[0], "base64")};
}
for (const [a, b, expected, guess] of JSON.parse(require("node:fs").readFileSync(0, "utf8"))) {
  const left = stream(a), right = stream(b);
  const pair = read(left, right, {profile: "ps_5_0", changed_chunks:["SHEX"]}, true);
  const check = claim => explain(left, right, pair, claim);
  if (!expected) {
    assert.throws(() => check(guess), /DXBC layout/);
    continue;
  }
  const result = check(expected);
  assert.deepEqual(result.summary, expected);
  assert.equal(result.edits.length, expected.instructions || 1);
  const key = expected.kind === "move" ? "crossed" : expected.kind === "self-copy" ? "rebuilt" : "instructions";
  assert.throws(() => check({...expected, [key]: expected[key] + 1}), /different layout summary/);
  if (expected.kind === "self-copy") {
    assert.equal(result.edits[0].producer, 4);
    right.chunks.get("STAT")[4] ^= 1;
    assert.throws(() => check(expected), /STAT/);
  }
}
"""
    trials = []
    previous = None
    for a, b, expected in cases():
        # Try the last valid claim on each neighboring damaged program.
        if expected:
            previous = expected
        binaries = [[base64.b64encode(part).decode() for part in stream(code).chunks.values()] for code in (a, b)]
        trials.append(binaries + [expected, previous])
    subprocess.run(["node", "-e", script], input=json.dumps(trials), cwd=reader, text=True, check=True)
