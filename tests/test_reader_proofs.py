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
from shader_toolchain.proof.smt import Encoding, _bitfield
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


def test_bitfields_replay_from_symbolic_operands_and_fold_only_safe_masks():
    operators = ["ubfe", "ibfe", "bfi"]
    inputs = ("$x", "$y", "$z", "#x2468ace0")
    definitions = query([(_bitfield(op, inputs), "$z") for op in operators])
    node([str(CHECKER.with_name("words.js")), operators, definitions], r"""
const [file, ops, text] = data;
const w = require(file)(true);
const args = [w.node("$x"), w.node("$y"), w.node("$z"), w.literal(0x2468ace0)];
checkShaderQuery(text, new Set(), goals => {
  for (const [i, [, expression]] of goals.entries()) {
    const values = args.slice(0, ops[i] === "bfi" ? 4 : 3);
    assert.equal(w.importTerm(expression), w.compute(ops[i], values));
    assert.notEqual(w.importTerm(expression), w.compute(ops[i], [values[1], values[0], ...values.slice(2)]));
  }
});
""")
    shift = "(bvlshr $x #x00000018)"
    good = [
        (f"(bvand {shift} #x000000ff)", shift),
        (f"(bvand #x800000ff {shift})", shift),
        ("(bvshl #xffffffff #x00000020)", "#x00000000"),
        ("(bvlshr #x80000000 #xffffffff)", "#x00000000"),
        ("(bvashr #x80000000 #x00000020)", "#xffffffff"),
        ("(bvashr #x7fffffff #xffffffff)", "#x00000000"),
        ("(bvneg #x80000000)", "#x80000000"),
        ("(bvnot #x0000000f)", "#xfffffff0"),
    ]
    bad = [
        (f"(bvand {shift} #x0000007f)", shift),
        ("(bvand (bvashr $x #x00000018) #x000000ff)", "(bvashr $x #x00000018)"),
        ("(bvand (bvlshr $x $y) #x000000ff)", "(bvlshr $x $y)"),
        ("(bvshl #x00000001 #x00000020)", "#x00000001"),
    ]
    for pair in good + bad:
        solver = z3.Solver()
        solver.from_string(query([pair]))
        assert solver.check() == (z3.unsat if pair in good else z3.sat)
    node([query(good), query(bad)], """
assert.ok(checkShaderQuery(data[0]).goals.every(g => g.proved));
assert.ok(checkShaderQuery(data[1]).goals.every(g => !g.proved));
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


def test_modular_sums_preserve_multiplicity_and_only_reorder_integer_operations():
    good = [
        ("(bvadd (bvadd $x #xffffff00) $y)", "(bvadd #xffffff00 (bvadd $y $x))"),
        ("(bvadd (bvadd $x #xffffffff) #x00000001)", "$x"),
        ("(bvadd #x80000000 #x80000000)", "#x00000000"),
        ("(bvadd (bvmul $x $y) (bvadd $z $z))", "(bvadd $z (bvadd (bvmul $y $x) $z))"),
    ]
    bad = [
        ("(bvadd (bvadd $x #xffffff00) $y)", "(bvadd $x $y)"),
        ("(bvadd $x (bvadd $y $x))", "(bvadd $y (bvadd $y $x))"),
        ("(bvadd $x (bvmul $x $y))", "(bvadd $x (bvmul $x $x))"),
    ]
    for pair in good + bad:
        solver = z3.Solver()
        solver.from_string(query([pair]))
        assert solver.check() == (z3.unsat if pair in good else z3.sat)
    # Each new definition doubles the previous sum. The checker should
    # neither flatten 2**64 terms nor truncate a nonzero trailing offset.
    chain = "(define-fun v0 () W $x)\n"
    for n in range(64):
        chain += f"(define-fun v{n + 1} () W (bvadd v{n} v{n}))\n"
    chain += "(define-fun v65 () W (bvadd v64 #x00000001))\n"
    large = HEADER + chain + "(assert (or\n  (distinct v64 v65) ; offset\n" + END
    node([query(good), query(bad), large], """
const result = checkShaderQuery(data[0]);
assert.ok(result.rules.has("Modular word sum"));
assert.ok(result.goals.every(g => g.proved));
assert.ok(checkShaderQuery(data[1]).goals.every(g => !g.proved));
assert.ok(!checkShaderQuery(data[2]).goals[0].proved);
""")


def test_grouped_guards_preserve_priority_even_when_both_hold():
    # Keep the three result words independent of both predicates. This
    # covers the two components of SlantUv without assuming a face range.
    def cases(pairs):
        declarations = "".join(f"(declare-const ${name} W)\n" for name in "abc")
        return query(pairs).replace(HEADER, HEADER + declarations)

    def choose(first, second, a, b):
        return f"(ite {first} {a} (ite {second} {b} $c))"

    good, bad = [], []
    for p, q in (("p1", "p2"), ("p2", "p1")):
        separate = choose(p, q, "$a", "$b")
        grouped = f"(ite (or p1 p2) (ite {p} $a $b) $c)"
        shared = "(ite (or p1 p2) $a $c)"
        good.extend([(grouped, separate), (shared, choose(p, q, "$a", "$a"))])
        bad.extend([
            (grouped, choose(q, p, "$b", "$a")),
            (grouped, shared),
            (grouped.replace("or ", "and "), separate),
            (grouped.replace("$c", "$a"), separate),
        ])
    for pair in good + bad:
        solver = z3.Solver()
        solver.from_string(cases([pair]))
        assert solver.check() == (z3.unsat if pair in good else z3.sat)
    node([cases(good), cases(bad)], """
const result = checkShaderQuery(data[0]);
assert.equal(result.rules.get("Guarded cases"), 2);
assert.equal(result.rules.get("Shared case result"), 2);
assert.ok(result.goals.every(g => g.proved));
assert.ok(checkShaderQuery(data[1]).goals.every(g => !g.proved));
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


def test_disable_one_swap_without_dropping_another_of_the_same_kind():
    t = Terms()
    a, b, c = [t.app(f"$input_v0.{lane}") for lane in "xyz"]
    first, second = t.app("mul", a, b), t.app("mul", a, c)
    t.begin_side()
    x, y = t.app("mul", b, a), t.app("mul", c, a)
    goals = [Goal("output A", first, x), Goal("output B", second, y)]
    enc = Encoding(Problem(t, goals, {}, 0, 0, 0, 0, 2))
    both = enc.query(symmetry=True).standalone()
    one = enc.query(symmetry=True, skip_sites=frozenset({x})).standalone()
    neither = enc.query().standalone()
    for text, expected in ((both, z3.unsat), (one, z3.sat), (neither, z3.sat)):
        solver = z3.Solver()
        solver.from_string(text)
        assert solver.check() == expected

    node([both, one, neither, f"v{x}", f"v{y}"], """
const [both, one, neither, x, y] = data;
const result = checkShaderQuery(both, new Set([x]));
assert.deepEqual(result.goals.map(g => g.proved), [false, true]);
assert.equal(result.selection, one);
assert.deepEqual(checkShaderQuery(one).goals, result.goals);
assert.equal(checkShaderQuery(both, new Set([x, y])).selection, neither);
assert.equal(checkShaderQuery(both, new Set(["mul"])).selection, neither);
assert.equal(checkShaderQuery(both, new Set(["mul", y])).selection, neither);
assert.equal(checkShaderQuery(both).selection, undefined);
assert.ok(checkShaderQuery(both).goals.every(g => g.proved));
""")


def test_snapshot_bound_to_program_bytes_input_and_query():
    import struct

    def binary(nops, statistic=0):
        body = [0x100003A] * nops + [0x100003E]  # nop* ret
        program = struct.pack(f"<{2 + len(body)}I", 0x50050, 2 + len(body), *body)
        end = 48 + len(program)
        header = b"DXBC" + bytes(16) + struct.pack("<5I", 1, end + 12, 2, 40, end)
        return (header + b"SHEX" + struct.pack("<I", len(program)) + program
                + b"STAT" + struct.pack("<II", 4, statistic))

    def snapshot(before, after, status, changed):
        x, y = hashlib.sha256(before).hexdigest(), hashlib.sha256(after).hexdigest()
        source = b"[numthreads(1,1,1)] void mainCS() {}"
        record = {
            "assumptions": [], "status": status, "dxbc_exact": before == after,
            "program_exact": "SHEX" not in changed, "chunks_exact": not changed, "changed_chunks": changed,
            "source_sha256": hashlib.sha256(source).hexdigest(), "original_sha256": x, "rebuilt_sha256": y,
            "profile": "cs_5_0", "invariants": 0, "quad_calls": 0, "memory_events": 0,
            "output_lanes": 0, "loops": 0,
        }
        text = ""
        if status == "proved":
            text = f"; Original DXBC SHA256 {x}\n; Rebuilt DXBC SHA256 {y}\n" + HEADER
            text += "(assert (or\n  (distinct #xffffffff #xffffffff) ; output return\n" + END
            record.update(obligations=1, query_sha256=hashlib.sha256(text.encode()).hexdigest())
        return {
            "original": {"binary": base64.b64encode(before).decode()},
            "rebuilt": {"binary": base64.b64encode(after).decode()},
            "input": source.decode(), "record": record, "query": text,
        }

    node([
        snapshot(binary(0), binary(0), "dxbc-exact", []),
        snapshot(binary(0), binary(0, 1), "program-exact", ["STAT"]),
        snapshot(binary(0), binary(1), "proved", ["SHEX"]),
    ], r"""
(async () => {
  const [a, b, c] = data;
  assert.equal((await checkShaderSnapshot(a)).checkedBytes, 72);
  assert.equal((await checkShaderSnapshot(b)).checkedBytes, 12);
  assert.ok((await checkShaderSnapshot(c)).goals[0].proved);
  assert.equal((await checkShaderSnapshot(c)).translation.rebuilt, 2);
  for (const bad of [
    {...a, rebuilt: c.rebuilt}, {...c, input: c.input + " "}, {...c, query: c.query + "\n"},
    {...c, original: b.rebuilt}, {...b, original: {binary: "RFhCQw=="}},
    {...c, record: {...c.record, status: "conditional"}},
    {...c, record: {...c.record, obligations: 2}},
    {...c, record: {...c.record, assumptions: ["symmetric-mul"]}},
  ]) await assert.rejects(() => checkShaderSnapshot(bad));
})().catch(err => {console.error(err); process.exitCode = 1});
""")


def test_reader_rederives_ordered_goals_and_rejects_rebound_proofs():
    """A valid theorem and matching SHA-256 values do not bind the theorem to a program."""
    from shader_toolchain.dxbc import binary_comparison
    from shader_toolchain.proof.solver import verify_bytecodes
    from shader_toolchain.sbc import D3DCompiler

    def snapshot(template, left, right, changed, profile="ps_5_0", *, optimize=False):
        compiler = D3DCompiler()

        def binary(body):
            return compiler.compile(template.replace("BODY", body), "main", profile, skip_optimization=not optimize)

        def digest(data):
            return hashlib.sha256(data).hexdigest()

        a, b = binary(left), binary(right)
        proof = verify_bytecodes(a, b)
        assert proof.record["status"] in ("conditional", "proved")

        def bind(body):
            source = template.replace("BODY", body)
            code = binary(body)
            text = proof.smt2.replace(digest(b), digest(code))
            record = {
                **proof.record, **binary_comparison(a, code), "profile": profile,
                "source_sha256": digest(source.encode()), "rebuilt_sha256": digest(code),
                "query_sha256": digest(text.encode()),
            }
            return {
                "record": record, "input": source, "query": text,
                "original": {"binary": base64.b64encode(a).decode()},
                "rebuilt": {"binary": base64.b64encode(code).decode()},
            }

        return [bind(right), *(bind(body) for body in changed)]

    floating = snapshot(
        "float main(float4 v:TEXCOORD0): SV_Target { return BODY; }",
        "v.x * v.y", "v.y * v.x", ["v.y + v.x", "v.y * -v.x"],
    )
    loop = snapshot(
        """uint main(nointerpolation uint4 v:TEXCOORD0):SV_Target {
            uint x=1; [loop] for(uint i=0;i<v.x;i++) x=BODY; return x;
        }""",
        "x+i", "i+x", ["i-x"],
    )
    compute = snapshot(
        """groupshared uint mem[8]; RWStructuredBuffer<uint> dst : register(u0);
        [numthreads(8,1,1)] void main(uint i:SV_GroupIndex) {
            mem[i]=i; GroupMemoryBarrierWithGroupSync();
            if(i<5) {uint x=mem[7-i]; InterlockedAdd(dst[i], BODY);}
        }""",
        "x+i", "i+x", ["i-x"], "cs_5_0",
    )
    quad = snapshot(
        """Texture2D<float> t:register(t0); SamplerState s : register(s1);
        float main(float4 v:TEXCOORD):SV_Target {
            float a=t.Sample(s,v.xy,int2(-1,1)); if(v.w<0)discard; BODY
        }""",
        "float n=v.z; return a+n;", "return a+v.z;", ["return a-v.z;"],
    )
    offset = snapshot(
        """uint main(nointerpolation uint4 v:TEXCOORD0):SV_Target {
            uint x = v.y; [loop] for (uint i=0; i<v.x; ++i) x=BODY; return x;
        }""",
        "(x + 256u) + i", "x + (i + 256u)", ["x + (i + 255u)"],
    )
    fields = snapshot(
        "uint3 main(nointerpolation uint v:TEXCOORD0): SV_Target { return BODY; }",
        "(v >> uint3(8,16,24)) & 255", "uint3((v >> 8) & 255, (v >> 16) & 255, v >> 24)",
        ["uint3((v >> 8) & 255, (v >> 16) & 255, v >> 23)"], optimize=True,
    )
    assert fields[0]["record"]["exact_bitfields"]
    assert "f_ubfe" not in fields[0]["query"]
    node([floating, loop, compute, quad, offset, fields], r"""
(async () => {
  for (const [actual, ...rebound] of data) {
    const proof = await checkShaderSnapshot(actual);
    assert.ok(proof.goals.every(g => g.proved));
    assert.ok(proof.translation.original > 0 && proof.translation.rebuilt > 0);
    for (const fake of rebound) {
      // The formula alone still proves every obligation.
      assert.ok(checkShaderQuery(fake.query).goals.every(g => g.proved));
      await assert.rejects(() => checkShaderSnapshot(fake), /DXBC translation/);
    }
  }
  async function forged(i, change, error) {
    const item = structuredClone(data[i][0]);
    const old = item.query;
    item.query = change(old);
    assert.notEqual(old, item.query);
    item.record.query_sha256 = require("node:crypto").createHash("sha256").update(item.query).digest("hex");
    assert.ok(checkShaderQuery(item.query).goals.every(g => g.proved));
    await assert.rejects(() => checkShaderSnapshot(item), error);
  }
  // An unrelated tautology, a forged invariant and a mismatched quad reply.
  await forged(0, q => q.replace(/  \(distinct .*?\) ; output SV/, "  (distinct #xffffffff #xffffffff) ; output SV"),
    /original expression for output/);
  await forged(1, q => q.replace(/^(; invariant )(\S+) = \S+$/m, "$1$2 = $2"),
    /invalid invariant representative/);
  await forged(1, q => q.replace(/  \(distinct .*?\) ; (loop .+ step)/, "  (distinct #xffffffff #xffffffff) ; $1"),
    /expression for loop/);
  await forged(2, q => q.replace("sync_1800 guard", "sync_0800 guard"), /missing event/);
  await forged(3, q => q.replace(/^(; matched response .+ = .+)_site1_/m, "$1_site2_"), /quad match/);
})().catch(err => {console.error(err); process.exitCode = 1});
""")


def test_portable_translation_word_normalizations_are_bit_exact():
    """Check all collisions in a graph of arbitrary words and predicates against Z3."""
    script = r"""
const factory = require(process.argv[1]);
const w = factory(), nodes = [];
for (const [op, ...rest] of JSON.parse(require("node:fs").readFileSync(0, "utf8"))) {
  if (op === "input") nodes.push(w.node("$" + rest[0]));
  else if (op === "literal") nodes.push(w.literal(rest[0]));
  else nodes.push(w[op](...rest.map(i => nodes[i])));
}
console.log(JSON.stringify(nodes.map(n => n.id)));
"""
    if not shutil.which("node"):
        pytest.skip("requires Node for the offline checker")
    data = [["literal", 0], ["literal", 0xFFFFFFFF], ["input", "a"], ["input", "b"]]
    zero, ones = z3.BitVecVal(0, 32), z3.BitVecVal(-1, 32)
    values = [zero, ones, *z3.BitVecs("a b", 32)]
    for op, fn in [
        ("live", lambda x: z3.If(x != zero, ones, zero)), ("invert", lambda x: ~x),
    ]:
        for i in range(len(values)):
            data.append([op, i])
            values.append(fn(values[i]))
    width = len(values)
    for i, x in enumerate(values[:width]):
        for j, y in enumerate(values[:width]):
            data.extend([["eq", i, j], ["and", i, j], ["or", i, j]])
            values.extend([z3.If(x == y, ones, zero), x & y, x | y])
            for k, z in enumerate(values[:width]):
                data.append(["select", i, j, k])
                values.append(z3.If(x != zero, y, z))
    keys = json.loads(subprocess.check_output(
        ["node", "-e", script, str(CHECKER.with_name("words.js"))], input=json.dumps(data), encoding="utf-8"
    ))
    classes = {}
    solver = z3.Solver()
    solver.add(z3.Or(*[expr != classes.setdefault(key, expr)
                       for key, expr in zip(keys, values, strict=True)]))
    assert 20 < len(classes) < len(values) // 2
    assert solver.check() == z3.unsat
