"""Independent checks for the reader's small congruence and word rewriter."""

import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import pytest
import z3

from shader_toolchain.proof.relation import Goal, Problem
from shader_toolchain.proof.smt import Encoding
from shader_toolchain.proof.terms import Terms


CHECKER = Path(__file__).parents[1] / "src/shader_toolchain/reader/check.js"
HEADER = """(set-logic QF_UFBV)
(define-sort W () (_ BitVec 32))
(declare-const $x W)
(declare-const $y W)
(declare-const $z W)
(define-fun p1 () Bool (= $x #x00000000))
(define-fun p2 () Bool (= $y #x00000001))
"""
END = "))\n(check-sat)\n"


def node(data, script):
    if not shutil.which("node"):
        pytest.skip("requires Node for the offline checker")
    code = (
        'const assert = require("node:assert/strict");\n'
        'globalThis.crypto ??= require("node:crypto").webcrypto;\n'
        f"const {{checkShaderQuery, checkShaderSnapshot}} = require({json.dumps(str(CHECKER))});\n"
        "const data = JSON.parse(require('node:fs').readFileSync(0,'utf8'));\n"
    )
    subprocess.run(["node", "-e", code + script], input=json.dumps(data), check=True, encoding="utf-8")


def query(pairs):
    definitions = [HEADER]
    goals = []
    for i, (x, y) in enumerate(pairs):
        definitions.append(f"(define-fun v{i*2} () W {x})\n(define-fun v{i*2+1} () W {y})\n")
        goals.append(f"  (distinct v{i*2} v{i*2+1}) ; test {i}\n")
    return "".join(definitions) + "(assert (or\n" + "".join(goals) + END


def test_each_local_rewrite_proves_a_universal_bitvector_identity():
    def mask(test):
        return f"(ite {test} #xffffffff #x00000000)"

    pairs = [
        (mask("(not (not p1))"), mask("p1")),
        ("(ite (not p1) $x $y)", "(ite p1 $y $x)"),
        ("(ite p1 (ite p1 $x $z) $y)", "(ite p1 $x $y)"),
        ("(ite p1 $x (ite p1 $z $y))", "(ite p1 $x $y)"),
        ("(ite p1 $y $y)", "$y"),
        (f"(ite p1 {mask('p2')} #x00000000)", mask("(and p2 p1)")),
        (f"(ite p1 #x00000000 {mask('p2')})", mask("(and (not p1) p2)")),
        (mask("(and (not p1) (= #x00000001 $x))"), mask("(= $x #x00000001)")),
        (mask("(and (not p1) (not p2))"), mask("(not (or p2 p1))")),
        (mask("(bvuge $x $y)"), mask("(not (bvult $x $y))")),
        ("(bvxor (bvxor $x $y) $y)", "$x"),
        (f"(bvand $z {mask('p1')})", "(ite p1 $z #x00000000)"),
        ("(bvor #x00000000 $x)", "$x"),
        ("(bvor $y #x00000000)", "$y"),
        ("(bvor (ite p1 $x #xffffffff) (ite p1 #xffffffff $z))", "#xffffffff"),
        ("(bvor (ite p1 #xffffffff $y) (ite p1 $z #xffffffff))", "#xffffffff"),
    ]
    text = query(pairs)
    solver = z3.Solver()
    solver.from_string(text)
    assert solver.check() == z3.unsat
    node(text, """
const result = checkShaderQuery(data);
assert.equal(result.goals.length, 16);
assert.deepEqual(result.goals.filter(x => !x.proved), []);
assert.equal(result.rules.size, 13);
""")


def test_open_obligations_and_unsupported_or_corrupt_formulas():
    def high(ext):
        return f"((_ extract 63 32) (bvmul ((_ {ext}_extend 32) $x) ((_ {ext}_extend 32) $y)))"

    pairs = [
        ("$x", "$y"), ("#x00000000", "#x80000000"),
        ("(bvxor (bvxor $x $y) $z)", "$x"),
        ("(bvor (ite p1 $x #xffffffff) (ite p2 #xffffffff $z))", "#xffffffff"),
        ("(ite p1 (ite p2 $x $z) $y)", "(ite p1 $x $y)"),
        ("(bvand $x $y)", "(ite (= $y #x00000000) #x00000000 $x)"),
        ("(ite (and (not p1) p1) $y $z)", "(ite p1 $y $z)"),
        ("(ite (and (not p1) p2) $y $z)", "(ite p2 $y $z)"),
        (high("zero"), high("sign")),
    ]
    for pair in pairs:
        solver = z3.Solver()
        solver.from_string(query([pair]))
        assert solver.check() == z3.sat
    node(query(pairs), """
assert.equal(checkShaderQuery(data).goals.filter(x => x.proved).length, 0);
for (const bad of [
  data + "(assert false)\\n", data.replace("(assert (or", "(assert false)\\n(assert (or"),
  data.replace("() W $x", "() W $x $y"), data.replace("v1 () W", "v0 () W"),
  data.replace("$x W", "v0 W"), data.replace("() W $x", "() W v0"),
  data.replace("(and (not p1) p1)", "(and (not p1) $x)"),
  data.replace("distinct v0 v1", "distinct v0 p1"),
  data.replace("distinct v0 v1", "distinct v0 v1) (distinct v1 v0"),
  data.replace("BitVec 32", "BitVec 16"), data.replace("bvand", "mystery"),
  data.replace("_ sign_extend", "_ zero_extend"), data.replace("(check-sat)", ""),
]) assert.throws(() => checkShaderQuery(bad));
""")


def test_all_permutations_require_the_explicit_assumption():
    queries = {}
    for op in ("add", "mul", "max", "min", "mad", "mad_mp1111", "dp2", "dp3", "dp4"):
        t = Terms()
        n = int(op[-1]) if op.startswith("dp") else 1
        args = [t.app(f"$x{i}") for i in range(2 * n)]
        extra = [t.app("$addend")] if op.startswith("mad") else []
        x = t.app(op, *args, *extra)
        y = t.app(op, *args[n:], *args[:n], *extra)
        enc = Encoding(Problem(t, [Goal("result", x, y)], {}, 0, 0, 0, 0, 1))
        queries[op] = enc.query(symmetry=True).standalone()
    node(queries, r"""
for (const [op, text] of Object.entries(data)) {
  const result = checkShaderQuery(text);
  assert.deepEqual([...result.laws], [[op, 1]]);
  assert.ok(result.goals[0].proved);
  assert.ok(!checkShaderQuery(text, new Set([op])).goals[0].proved);
  const tampered = text.replace(/^\(assert .* ; definition$/m, line => line.replace("$x1", "$x0"));
  assert.throws(() => checkShaderQuery(tampered), /invalid swap/);
}
assert.throws(() => checkShaderQuery(data.mul.replaceAll("mul", "div")), /invalid swap/);
assert.throws(() => checkShaderQuery(data.mad.replace("$x1 $x0 $addend", "$x1 $addend $x0")));
const reversed = data.dp3.replace("$x3 $x4 $x5 $x0 $x1 $x2", "$x3 $x5 $x4 $x0 $x1 $x2");
assert.throws(() => checkShaderQuery(reversed), /invalid swap/);
const different = data.dp3.replace("$x0 $x1 $x2", "$x0 $x2 $x1");
assert.ok(!checkShaderQuery(different).goals[0].proved);
""")


def test_snapshot_bound_to_program_bytes_input_and_query():
    import struct

    def binary(word, tag=b"XTRA"):
        program = struct.pack("<3I", 0x50, 3, word)
        header = b"DXBC" + bytes(16) + struct.pack("<5I", 1, 68, 2, 40, 60)
        return header + b"SHEX" + struct.pack("<I", len(program)) + program + tag + bytes(4)

    def snapshot(before, after, status, changed):
        x, y = hashlib.sha256(before).hexdigest(), hashlib.sha256(after).hexdigest()
        source = b"float4 mainPS() : SV_Target { return 1; }"
        record = {
            "assumptions": [], "status": status, "dxbc_exact": before == after,
            "program_exact": "SHEX" not in changed, "chunks_exact": not changed, "changed_chunks": changed,
            "source_sha256": hashlib.sha256(source).hexdigest(), "original_sha256": x, "rebuilt_sha256": y,
        }
        text = ""
        if status == "proved":
            text = f"; Original DXBC SHA256 {x}\n; Rebuilt DXBC SHA256 {y}\n" + query([("$y", "$y")])
            record.update(obligations=1, query_sha256=hashlib.sha256(text.encode()).hexdigest())
        return {
            "original": {"binary": base64.b64encode(before).decode()},
            "rebuilt": {"binary": base64.b64encode(after).decode()},
            "input": source.decode(), "record": record, "query": text,
        }

    node([
        snapshot(binary(1), binary(1), "dxbc-exact", []),
        snapshot(binary(1), binary(1, b"META"), "program-exact", ["META", "XTRA"]),
        snapshot(binary(1), binary(2), "proved", ["SHEX"]),
    ], r"""
(async () => {
  const [a, b, c] = data;
  assert.equal((await checkShaderSnapshot(a)).checkedBytes, 68);
  assert.equal((await checkShaderSnapshot(b)).checkedBytes, 12);
  assert.ok((await checkShaderSnapshot(c)).goals[0].proved);
  for (const bad of [
    {...a, rebuilt: c.rebuilt}, {...c, input: c.input + " "}, {...c, query: c.query + "\n"},
    {...c, original: b.rebuilt}, {...b, original: {binary: "RFhCQw=="}},
    {...c, record: {...c.record, status: "conditional"}},
    {...c, record: {...c.record, obligations: 2}},
    {...c, record: {...c.record, assumptions: ["symmetric-mul"]}},
  ]) await assert.rejects(() => checkShaderSnapshot(bad));
})().catch(err => {console.error(err); process.exitCode = 1});
""")
