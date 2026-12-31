"""Positive and adversarial examples run through real FXC and the SMT checker."""

import hashlib
import re

import pytest
import z3

from shader_toolchain.proof.diagnostic import difference_hint
from shader_toolchain.proof.smt import _bitfield
from shader_toolchain.proof.solver import SUCCESS, verify_bytecodes
from shader_toolchain import dxbc
from shader_toolchain.proof.tokens import decode
from shader_toolchain.sbc import D3DCompiler


def pixel(body, kind="uint", *, prefix=""):
    return D3DCompiler().compile(
        f"{prefix}\n{kind} main(nointerpolation {kind}4 v:TEXCOORD0): SV_Target {{{body}}}",
        "main", "ps_5_0", skip_optimization=True,
    )


def pair(a, b, kind="uint", **kwargs):
    return verify_bytecodes(pixel(a, kind), pixel(b, kind), **kwargs)


def test_distinguish_full_dxbc_from_identical_program_and_different_interface():
    c = D3DCompiler()
    src = "cbuffer P {float4 a;};float4 main(float x:TEXCOORD):SV_Target {return a*x;}"
    first, second, renamed_input = [
        c.compile(source, "main", "ps_5_0")
        for source in (src, src.replace(" P ", " Q "), src.replace("TEXCOORD", "COLOR"))
    ]
    assert verify_bytecodes(first, first).record["status"] == "dxbc-exact"
    assert verify_bytecodes(first, second).record["status"] == "program-exact"
    changed = verify_bytecodes(first, renamed_input).record
    assert changed["program_exact"]
    assert changed["status"] == "interface-changed"


def test_replay_an_integer_identity_with_all_32_bits_free():
    a, b = pixel("return v.x+v.x;"), pixel("return v.x<<1;")
    evidence = verify_bytecodes(a, b, keep_proof=True)
    record = evidence.record
    assert record["status"] == "proved" and not record["program_exact"]
    assert record["solver_result"] == "unsat" and record["assumptions"] == []
    assert evidence.proof and record["proof_rule"]
    assert record["query_sha256"] == hashlib.sha256(evidence.smt2.encode()).hexdigest()
    assert all(hashlib.sha256(code).hexdigest() in evidence.smt2 for code in (a, b))
    replay = z3.Solver()
    replay.from_string(evidence.smt2)
    assert replay.check() == z3.unsat


def test_bitfield_refinement_matches_sm5_for_every_width_offset_and_word():
    # Independent reference following the cases in D3D11.3 section 22.11.
    # In particular the field ends at bit 31 even if width + offset > 32.
    w, o, src, dest = z3.BitVecs("w o src dest", 32)
    bits, start = w & 31, o & 31
    aligned = src << (32 - (bits + start))
    unsigned = z3.If(bits == 0, 0, z3.If(
        bits + start < 32, z3.LShR(aligned, 32 - bits), z3.LShR(src, start),
    ))
    signed = z3.If(bits == 0, 0, z3.If(
        bits + start < 32, aligned >> (32 - bits), src >> start,
    ))
    # Replace exactly the requested bits via XOR of the old and new bits.
    diff = z3.LShR(dest, start) ^ src
    inserted = dest ^ ((diff & ((1 << bits) - 1)) << start)
    inputs = {str(v): v for v in (w, o, src, dest)}
    for op, reference in (("ibfe", signed), ("ubfe", unsigned), ("bfi", inserted)):
        word = _bitfield(op, tuple(inputs))
        value = z3.parse_smt2_string(f"(assert (= src {word}))", decls=inputs)[0].arg(1)
        solver = z3.Solver()
        solver.add(reference != value)
        assert solver.check() == z3.unsat, op


def test_one_bit_in_a_literal_is_observable_and_a_model_is_available():
    a, b = "return asfloat(0x3f800000u);", "return asfloat(0x3f800001u);"
    result = pair(a, b, "float").record
    assert result["status"] == "inconclusive" and result["solver_result"] == "sat"
    assert result["countermodel"]["mismatches"] == [{
        "goal": "output SV_TARGET0.x", "original": "0x3f800000", "rebuilt": "0x3f800001",
    }]
    difference, = result["countermodel"]["differences"]
    assert difference["kind"] == "leaf"
    assert (difference["left"]["name"], difference["right"]["name"]) == ("#x3f800000", "#x3f800001")


@pytest.mark.parametrize(("a", "b", "kind", "ops"), [
    ("min(v.x,v.y) + v.w", "min(v.y,v.x) + v.w", "order", ("min", "min")),
    ("mad(-v.x,v.y,v.w)", "mad(-v.y,v.x,v.w)", "factor-signs", ("mad", "mad")),
    ("v.y * v.z", "mad(v.y,v.z,0.0)", "operation", ("mul", "mad")),
    ("v.x * 1.1 + v.w", "v.x * 1.3 + v.w", "operand", ("mul", "mul")),
])
def test_ordered_countermodel_points_to_real_definitions_and_operand_words(a, b, kind, ops):
    left, right = (pixel(f"return {s};", "float") for s in (a, b))
    evidence = verify_bytecodes(left, right, ordered_only=True)
    record = evidence.record
    assert record["status"] == "inconclusive"
    difference, = record["countermodel"]["differences"]
    assert difference["goal"] == "output SV_TARGET0.x" and difference["index"] == 0
    assert difference["kind"] == kind
    assert "original DWORD" in difference_hint(record) and "rebuilt DWORD" in difference_hint(record)
    for node, op, side, binary in zip(
        (difference["left"], difference["right"]), ops, ("original", "rebuilt"), (left, right), strict=True,
    ):
        assert node["op"] == op and node["side"] == side
        assert node["offset"] in {i.offset for i in dxbc.parse(binary).instructions()}
        assert f"; {side} DWORD {node['offset']}" in evidence.smt2
        assert f"(define-fun {node['name']} " in evidence.smt2
        assert all(re.fullmatch("0x[0-9a-f]{8}", a["word"]) for a in node["operands"])
    assert difference["left"]["word"] != difference["right"]["word"]
    if kind == "order":
        assert difference["steps"] == 1
        x, y = ([a["word"] for a in difference[s]["operands"]] for s in ("left", "right"))
        assert x == y[::-1] and x != y
        accepted = verify_bytecodes(left, right).record
        assert accepted["status"] == "conditional" and not difference_hint(accepted)


def test_diagnostic_follows_the_selected_arm_across_multiple_word_batches():
    common = "if (v.x > 0) return v.w; float t = v.y;"
    tail = "t = t * v.z + v.w;" * 90 + "return t;"
    record = pair(common + "t += v.z;" + tail, common + "t *= v.z;" + tail, "float",
                  ordered_only=True).record
    assert record["ssa_values"] > 256
    difference, = record["countermodel"]["differences"]
    assert difference["steps"] >= 90
    assert (difference["left"]["op"], difference["right"]["op"]) == ("add", "mul")


def test_model_witness_closes_nested_calls_and_preserves_every_assertion():
    from shader_toolchain.proof.witness import from_model

    # Keep one application shared, two distinguished by the second argument,
    # and a symmetry equation with a separately declared SSA definition.
    query = """(set-logic QF_UFBV)
(define-sort W () (_ BitVec 32))
(declare-fun f_mul (W W) W)
(declare-fun f_sample (W W W) W)
(declare-fun f_unused (W) W)
(declare-const $input_a W)
(declare-const $input_b W)
(declare-const v2 W)
(assert (= v2 (f_mul $input_a $input_b))) ; symmetry of mul at v2, oriented by v1
(assert (= v2 (f_mul $input_b $input_a))) ; definition
(assert (= $input_a #x80000000))
(assert (= $input_b #x00000000))
(assert (= (f_sample v2 $input_a v2) #x00000003))
(assert (= (f_sample v2 $input_b v2) #x00000004))
(assert (= (f_sample v2 #xffffffff v2) #x00000005))
(assert (distinct (f_sample v2 $input_a v2) (f_sample v2 $input_b v2)))
(check-sat)
"""
    solver = z3.Solver()
    solver.from_string(query)
    assert solver.check() == z3.sat
    witness = from_model(query, solver)
    assert "(declare-" not in witness
    assert "(define-fun v2 () W (f_mul $input_b $input_a))" in witness
    assert witness.split("(assert", 1)[1] == query.split("(assert", 1)[1]
    assert z3.is_true(z3.simplify(z3.And(*z3.parse_smt2_string(witness))))
    with pytest.raises(RuntimeError, match="does not satisfy"):
        from_model(query.replace("#x00000003", "#x00000004"), solver)


@pytest.mark.parametrize("a, b, kind", [
    ("return 9;", "return 10;", "uint"),
    ("return v.x + v.z;", "return v.x ^ v.z;", "uint"),
    ("return v.y*v.x;", "return v.x*v.y;", "float"),
])
def test_saved_countermodel_reproduces_the_displayed_words(a, b, kind):
    failure = pair(a, b, kind, ordered_only=True, keep_proof=True)
    assert failure.record["status"] == "inconclusive" and not failure.proof
    assert failure.record["witness_sha256"] == hashlib.sha256(failure.witness.encode()).hexdigest()
    assert "(declare-" not in failure.witness
    mismatch, = failure.record["countermodel"]["mismatches"]
    goals = z3.parse_smt2_string(failure.witness)[-1].children()
    goal, = [g for g in goals if z3.is_true(z3.simplify(g))]
    for expr, side in zip(goal.children(), ("original", "rebuilt"), strict=True):
        assert z3.simplify(expr).as_long() == int(mismatch[side], 16)
    plain = pair(a, b, kind, ordered_only=True)
    assert not plain.witness and "witness_sha256" not in plain.record
    assert failure.smt2 == plain.smt2


def test_changed_input_mask_has_no_counterexample_query():
    different = pair("return v.x;", "return v.z;", keep_proof=True)
    assert different.record["status"] == "interface-changed"
    assert not different.smt2 and not different.witness


def test_closed_countermodel_after_timeout_replays_every_assertion(monkeypatch):
    from shader_toolchain.proof import solver

    class Timeout:
        def check(self):
            return z3.unknown

        def reason_unknown(self):
            return "timeout"

    monkeypatch.setattr(solver, "_solver", lambda *args: Timeout())
    changed = pair("return v.x * v.y;", "return v.x + v.y;", "float", ordered_only=True)
    assert changed.record["status"] == "inconclusive"
    assert changed.record["solver_result"] == "sat"
    assert changed.record["general_check"] == "timeout"
    assert "(declare-" not in changed.witness
    assert changed.record["witness_sha256"] == hashlib.sha256(changed.witness.encode()).hexdigest()
    assert changed.witness.split("; Is any output")[1] == changed.smt2.split("; Is any output")[1]
    assert changed.record["countermodel"]["mismatches"][0]["goal"] == "output SV_TARGET0.x"
    difference, = changed.record["countermodel"]["differences"]
    assert difference["left"]["op"] == "mul" and difference["right"]["op"] == "add"
    assert difference["left"]["word"] == changed.record["countermodel"]["mismatches"][0]["original"]
    replay = z3.Solver()
    replay.from_string(changed.witness)
    assert replay.check() == z3.sat
    # A finite set of equal results must never be treated as a proof.
    identical = pair("return v.x+v.x;", "return v.x<<1;", ordered_only=True)
    assert identical.record["status"] == "unknown"
    assert not identical.witness and not identical.proof


def test_timeout_refines_bitfields_before_accepting_a_witness(monkeypatch):
    from shader_toolchain.proof import solver

    compiler = D3DCompiler()

    def fields(expr):
        return compiler.compile(
            "uint3 main(nointerpolation uint v:TEXCOORD0): SV_Target { return " + expr + "; }",
            "main", "ps_5_0",
        )

    original = fields("(v >> uint3(8,16,24)) & 255")
    identical = fields("uint3((v >> 8) & 255, (v >> 16) & 255, v >> 24)")
    changed = fields("uint3((v >> 8) & 255, (v >> 16) & 255, v >> 23)")
    baseline = verify_bytecodes(original, changed)
    assert baseline.record["status"] == "inconclusive" and baseline.record["exact_bitfields"]

    class Timeout:
        def check(self):
            return z3.unknown

        def reason_unknown(self):
            return "timeout"

    real = solver._solver
    queries = []

    def timeout_first(query, timeout_ms):
        queries.append(query)
        return Timeout() if "ubfe" in query.functions else real(query, timeout_ms)

    monkeypatch.setattr(solver, "_solver", timeout_first)
    result = verify_bytecodes(original, identical)
    assert len(queries) == 2 and result.record["status"] == "proved"
    assert result.record["exact_bitfields"] and not result.witness

    monkeypatch.setattr(solver, "_solver", lambda *args: Timeout())
    failure = verify_bytecodes(original, changed)
    assert failure.record["status"] == "inconclusive" and failure.record["exact_bitfields"]
    assert failure.smt2 == baseline.smt2
    assert failure.witness and "f_ubfe" not in failure.witness


def test_closed_witness_must_respect_all_symmetry_premises():
    from shader_toolchain.proof.witness import find_witness
    from shader_toolchain.proof.relation import Goal

    query = """(set-logic QF_UFBV)
(define-sort W () (_ BitVec 32))
(declare-fun f_mul (W W) W)
(declare-const a W)
(declare-const b W)
(assert (= (f_mul a b) (f_mul b a)))
(assert (or (distinct (f_mul a b) (f_mul b a)) (distinct a b)))
(check-sat)
"""
    goals = [Goal("order", 0, 0), Goal("inputs", 0, 0)]
    instance = find_witness(query, goals, 1000)
    assert instance and [d["goal"] for d in instance.details["mismatches"]] == ["inputs"]
    assert not find_witness(query.replace("(assert (=", "(assert (distinct"), goals, 1000)


def test_closed_witness_can_reach_late_cases_within_its_deadline(monkeypatch):
    from types import SimpleNamespace

    from shader_toolchain.proof import witness
    from shader_toolchain.proof.relation import Goal

    # Only the 18th assignment reaches the differing output, as in the
    # cascade upscaler depth-range mutation.
    word = witness._parameter("$input_a", 17)
    query = f"""(set-logic QF_UFBV)
(define-sort W () (_ BitVec 32))
(declare-const $input_a W)
(assert (or (distinct (ite (= $input_a {word}) #x00000001 #x00000000) #x00000000)
            (distinct $input_a $input_a)))
(check-sat)
"""
    goals = [Goal("range", 0, 0), Goal("unchanged", 0, 0)]
    clock = iter(i / 1000 for i in range(100))
    monkeypatch.setattr(witness, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    assert witness.find_witness(query, goals, 15) is None
    result = witness.find_witness(query, goals, 25)
    assert result and result.details["inputs"] == {"a": "0x" + word[2:]}
    assert [row["goal"] for row in result.details["mismatches"]] == ["range"]


def test_closed_witness_assigns_an_ordered_definition_instead_of_a_free_word():
    from shader_toolchain.proof.witness import find_witness
    from shader_toolchain.proof.relation import Goal

    query = """(set-logic QF_UFBV)
(define-sort W () (_ BitVec 32))
(declare-fun f_mul (W W) W)
(declare-const a W)
(declare-const b W)
(declare-const v2 W)
(assert (= v2 (f_mul b a))) ; symmetry of mul at v2, oriented by v1
(assert (= v2 (f_mul a b))) ; definition
(assert (or (distinct v2 (f_mul b a)) (distinct a b)))
(check-sat)
"""
    result = find_witness(query, [Goal("order", 0, 0), Goal("inputs", 0, 0)], 1000)
    assert result and "(define-fun v2 () W (f_mul a b))" in result.smt2
    assert result.smt2.split("(assert", 1)[1] == query.split("(assert", 1)[1]
    assert [r["goal"] for r in result.details["mismatches"]] == ["inputs"]


@pytest.mark.parametrize("op", ["min", "max", "mul", "add", "mad", "dp2"])
def test_swapping_float_operands_requires_the_corresponding_law(op):
    expr = {
        "mul": "v.x * v.y", "add": "v.x + v.y", "mad": "mad(v.x, v.y, v.z)",
        "dp2": "dot(v.xy, v.zw)",
    }.get(op, f"{op}(v.x, v.y)")
    flip = expr.translate(str.maketrans("xy", "yx"))
    if op == "dp2":
        flip = "dot(v.zw, v.xy)"
    elif op == "max":
        flip = "max(v.y, v.x)"
    a, b = [pixel(f"return {s};", "float") for s in (expr, flip)]
    strict = verify_bytecodes(a, b, ordered_only=True).record
    assert strict["status"] not in SUCCESS
    evidence = verify_bytecodes(a, b)
    result = evidence.record
    assert result["status"] == "conditional" and result["assumptions"] == [f"symmetric-{op}"]
    assert result["symmetry_instances"] == {op: 1}
    # A premise must point to a real instruction in each program, even
    # when the register assignments and scalar value numbers differ.
    for label, blob in (("original", a), ("rebuilt", b)):
        offset, = [i.offset for i in decode(dxbc.parse(blob)).body if i.name == op]
        assert f"; {label} DWORD {offset}\n" in evidence.smt2
    assert re.search(rf"; symmetry of {op} at v\d+, oriented by v\d+", evidence.smt2)
    # Erase only the premise. The ordered definitions still have to be
    # present and the very same all-input query must admit a countermodel.
    ordered = "\n".join(line for line in evidence.smt2.splitlines() if "; symmetry of " not in line)
    assert "; definition" in ordered
    replay = z3.Solver()
    replay.from_string(ordered)
    assert replay.check() == z3.sat


@pytest.mark.parametrize("left,right", [
    ("(v.x+v.y)+v.z", "v.x+(v.y+v.z)"),
    ("v.x < v.y ? v.y : v.x", "v.x >= v.y ? v.x : v.y"),
    ("v.x/v.y", "v.y/v.x"),
    ("dot(v.xy, v.zw)", "dot(v.xy, v.wz)"),
    ("asfloat(asuint(v.x) & asuint(v.y))", "asuint(v.x) ? v.y : 0.0"),
])
def test_no_reassociation_nan_complements_or_truthy_word_shortcuts(left, right):
    assert pair(f"return {left};", f"return {right};", "float").record["status"] not in SUCCESS


def test_validate_a_recurrence_and_check_every_header_lane():
    a = "uint x=1; [loop] for(uint i=0;i<v.x;i++) x=x+i; return x;"
    result = pair(a, a.replace("x+i", "i+x"))
    assert result.record["status"] == "proved"
    assert result.record["loops"] == 1 and result.record["invariants"] >= 2
    assert " base\n" in result.smt2 and " step\n" in result.smt2
    for changed in (
        a.replace("x=1", "x=2"), a.replace("i<v.x", "i<=v.x"), a.replace("x+i", "i-x"),
    ):
        assert pair(a, changed).record["status"] not in SUCCESS


def test_recurrence_with_a_hoisted_word_offset_keeps_the_original_equations():
    template = """
        uint x = v.y;
        [loop] for (uint i = 0; i < v.x; ++i) x = BODY;
        return x;
    """
    a = template.replace("BODY", "(x + 0xffffff00u) + i")
    b = template.replace("BODY", "(x + i) + 0xffffff00u")
    result = pair(a, b, ordered_only=True)
    assert result.record["status"] == "proved"
    assert result.record["invariants"] >= 2
    assert result.record["assumptions"] == []
    assert result.smt2.count("#xffffff00") >= 2
    assert "bvadd" in result.smt2 and "sum32" not in result.smt2
    for changed in ("(x + i) + 0xffffff01u", "(x + i) + i", "x + i"):
        assert pair(a, template.replace("BODY", changed)).record["status"] not in SUCCESS


def test_word_sum_numbers_do_not_expand_repeated_doubling():
    from shader_toolchain.proof.relation import _numbers
    from shader_toolchain.proof.terms import Terms

    terms = Terms()
    x = terms.app("$x")
    doubled = x
    for _ in range(64):
        doubled = terms.app("iadd", doubled, doubled)
    shifted = terms.app("iadd", doubled, terms.app("#x00000001"))
    numbers = _numbers(terms, list(range(len(terms.nodes))), {}, {x: (0, 0)})
    assert numbers[doubled] != numbers[shifted]


def test_bad_proposal_cannot_become_a_proof(monkeypatch):
    from shader_toolchain.proof import relation

    monkeypatch.setattr(relation, "_numbers", lambda t, *args: [0] * len(t.nodes))
    a = "uint x=1; [loop] for(uint i=0;i<v.x;i++) x=x+i; return x;"
    result = pair(a, a.replace("x+i", "x-i")).record
    assert result["status"] not in SUCCESS
    assert result["solver_result"] == "sat"


def test_a_mismatch_delayed_until_the_fourth_iteration_is_rejected():
    src = "uint4 r=0; [loop] for(uint i=0;i<v.x;i++) r=uint4(r.yzw,v.y+1); return r.x;"
    result = pair(src, src.replace("v.y+1", "v.y+2")).record
    assert result["loops"] == 1 and result["status"] not in SUCCESS


@pytest.mark.parametrize("change", ["test", "break", "update", "continue"])
def test_nested_loop_with_early_control_flow(change):
    source = """
    uint x = v.z;
    [loop] for (uint i=0; i<v.x; ++i) {
        [loop] for (uint j=0; j<v.y; ++j) {
            if (j == 9) break;
            if (j == 4) continue;
            x += i+j;
        }
    }
    return x;
    """
    before, after = {
        "test": ("i<v.x", "i<=v.x"), "break": ("9", "8"),
        "continue": ("4", "3"), "update": ("i+j", "i-j"),
    }[change]
    assert pair(source, source.replace(before, after)).record["status"] not in SUCCESS


def test_discard_is_checked_even_if_color_is_the_same():
    a = "if (v.x == 0) discard; return v.y;"
    assert pair(a, a.replace("==", "!=")).record["status"] not in SUCCESS


def test_texture_mip_sample_offset_and_derivatives_are_observable():
    prefix = "Texture2D<float4> tex : register(t0); SamplerState s : register(s1);"
    for src, change in (
        ("return tex.Load(int3(v.xy,v.z)).x;", ("v.z", "1 + v.z")),
        ("return tex.Sample(s,v.xy,int2(-1,1)).x;", ("-1,1", "-1,2")),
        ("return ddx_coarse(v.x);", ("ddx", "ddy")),
        ("return tex.SampleBias(s,v.xy,v.z).x;", ("v.z", "v.z*2")),
    ):
        a, b = [pixel(s, "float", prefix=prefix) for s in (src, src.replace(*change))]
        assert verify_bytecodes(a, b).record["status"] not in SUCCESS


def test_memory_addresses_values_barriers_and_activation_are_observable():
    src = """
    groupshared uint mem[8]; RWStructuredBuffer<uint> dst : register(u0);
    [numthreads(8,1,1)] void main(uint i:SV_GroupIndex) {
        mem[i]=i; GroupMemoryBarrierWithGroupSync();
        if (i<5) InterlockedAdd(dst[i], mem[7-i]);
    }
    """
    c = D3DCompiler()
    a = c.compile(src, "main", "cs_5_0")
    for edit in [
        ("7-i", "6-i"), ("i<5", "i<6"), ("dst[i]", "dst[i+1]"),
        ("GroupMemoryBarrierWithGroupSync();", ""), ("mem[i]=i", "mem[i]=i+1"),
    ]:
        b = c.compile(src.replace(*edit), "main", "cs_5_0")
        assert verify_bytecodes(a, b).record["status"] not in SUCCESS


@pytest.mark.parametrize("first,second,tail,expected", [
    ("a[0]=1;", "b[0]=2;", "", "unsupported"),
    ("uint x=a[0];", "uint y=a[1];", "b[0]=x-y;", "inconclusive"),
])
def test_memory_order_is_required_even_between_slots_and_literal_addresses(first, second, tail, expected):
    preamble = """
    RWStructuredBuffer<uint> a : register(u0);
    RWStructuredBuffer<uint> b : register(u1);
    [numthreads(1,1,1)] void main() {
    """
    compiler = D3DCompiler()
    a, b = [
        compiler.compile(preamble + body + tail + "}", "main", "cs_5_0", skip_optimization=True)
        for body in (first + second, second + first)
    ]
    assert verify_bytecodes(a, b).record["status"] == expected


def test_crossed_dependencies_between_distinct_derivatives_are_rejected():
    a = "return ddy_coarse(ddx_coarse(v.x));"
    b = "return ddx_coarse(ddy_coarse(v.x));"
    result = pair(a, b, "float").record
    assert result["status"] == "unsupported" and "cyclic" in result["reason"]
