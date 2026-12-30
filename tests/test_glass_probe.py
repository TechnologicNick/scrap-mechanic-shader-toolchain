"""The directed glass example must bind a single FXC swap and exact word captures."""

import hashlib
import json
import re
import struct

import pytest

from shader_toolchain.dxbc import parse
from shader_toolchain.export import export_library
from shader_toolchain.glass_probe import _SEED, _check_capture, _glass_slot, _isolate, diagnose
from shader_toolchain.operand_order import apply
from shader_toolchain.proof.glass import alpha_premise, explain, frame_first_max
from shader_toolchain.proof.solver import verify_bytecodes
from shader_toolchain.proof.tokens import decode
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.viewer import _bind_glass
from test_proof_batch import demo, has_writer


def _glass_fixture(slot=15, second="p"):
    source = """
        Texture2D<float4> frame : register(t15);
        SamplerState state : register(s11);
        void main(float3 coord : TEXCOORD, out float4 p : SV_Target0, out float4 q : SV_Target1)
        {
            float a = frame.SampleLevel(state, coord.xy, 0).w;
            float b = saturate(coord.z);
            p = float4(coord.xyz, max(b, a));
            q = p;
        }
    """
    source = source.replace("t15", f"t{slot}").replace("q = p;", f"q = {second};")
    return D3DCompiler().compile(source, "main", "ps_5_0", release=True)


@pytest.mark.skipif(not has_writer, reason="optional vkd3d-shader library unavailable")
@pytest.mark.parametrize("both", [False, True])
def test_one_missing_max_law_only_opens_the_two_alpha_channels(tmp_path, both):
    if both:
        pytest.importorskip("cvc5")
    game = _glass_fixture()
    op = next(o for o in decode(parse(game)).body if o.name == "max")
    fxc = apply(game, ((op.offset, 8),)).bytecode
    proof = verify_bytecodes(game, fxc)
    site = re.search(r"; symmetry of max at (v\d+),", proof.smt2)[1]
    assert alpha_premise(proof) == site
    assert alpha_premise(verify_bytecodes(game, game)) is None
    result = explain(proof, site, cross_check=both, output=tmp_path)
    assert result["outputs"] == ["SV_TARGET0.w", "SV_TARGET1.w"]
    assert result["remaining_equations"] == 0
    assert result["other_obligations"] == proof.record["obligations"] - 2
    for name in ("other-goals", "signed-zero", "witness"):
        check = result["checks"][name]
        text = (tmp_path / (name + ".smt2")).read_bytes()
        assert check["query_sha256"] == hashlib.sha256(text).hexdigest()
        assert b"; symmetry of max" not in text and b"; Requires symmetric max" not in text
        if name == "witness":
            assert b"(declare-" not in text
            assert text.count(b"  (distinct ") == proof.record["obligations"]
        assert check["solver_result"] == ("sat" if name == "witness" else "unsat")
        if both:
            assert check["cross_check"]["checked"] == (name != "witness")
            assert check["cross_check"]["solver_result"] == check["solver_result"]
    with pytest.raises(ToolchainError, match="premise"):
        explain(proof, "v999")
    with pytest.raises(ToolchainError, match="expected a frame"):
        explain(verify_bytecodes(fxc, game), site)
    proof.smt2 = proof.smt2.replace("SV_TARGET1.w", "SV_TARGET1.x")
    assert alpha_premise(proof) is None
    with pytest.raises(ToolchainError, match="alpha goals"):
        explain(proof, site)


@pytest.mark.skipif(not has_writer, reason="optional vkd3d-shader library unavailable")
def test_exact_glass_proof_keeps_the_deliberate_swap_in_a_separate_query(tmp_path):
    raw = _glass_fixture()
    exact = verify_bytecodes(raw, raw)
    diagnostic = diagnose(raw, raw, exact, cross_check=False)
    assert exact.record["status"] == "dxbc-exact" and not exact.smt2
    assert diagnostic.offset == frame_first_max(raw)
    assert frame_first_max(diagnostic.bytecode) is None
    control = diagnostic.control
    assert control.record["symmetry_instances"] == {"max": 1}
    assert control.record["original_sha256"] == hashlib.sha256(raw).hexdigest()
    assert control.record["rebuilt_sha256"] == hashlib.sha256(diagnostic.bytecode).hexdigest()
    reasoning = explain(control, alpha_premise(control), output=tmp_path, control=True)
    assert reasoning["remaining_equations"] == 0
    assert "deliberately swapped copy" in (tmp_path / "signed-zero.smt2").read_text()

    key = "1234567890ABCDEF"
    folder = tmp_path / "proof" / key
    folder.mkdir(parents=True)
    row = {**exact.record, "selector": "SM_SHADER_" + key}
    (folder / "result.json").write_text(json.dumps(row))
    data = {
        **diagnostic.metadata(), "selector": row["selector"], "offset": diagnostic.offset,
        "programs": dict.fromkeys(("original", "fxc", "restored"), row["rebuilt_sha256"]),
    }
    query = tmp_path / "control.smt2"
    query.write_bytes(control.smt2.encode())
    assert _bind_glass(tmp_path, data, {"shaders": [row]}) is None
    with pytest.raises(ToolchainError, match="missing"):
        _bind_glass(tmp_path, {**data, "offset": diagnostic.offset + 1}, {"shaders": [row]})
    query.write_bytes(control.smt2.encode() + b"; changed")
    with pytest.raises(ToolchainError, match="control query"):
        _bind_glass(tmp_path, data, {"shaders": [row]})


def test_glass_regression_requires_the_frame_sample_on_both_alpha_outputs():
    for raw in [_glass_fixture(slot=14), _glass_fixture(second="float4(p.xyz, b)")]:
        assert frame_first_max(raw) is None
        with pytest.raises(ToolchainError, match="both glass alphas"):
            diagnose(raw, raw, verify_bytecodes(raw, raw), cross_check=False)


@pytest.mark.skipif(not has_writer, reason="optional vkd3d-shader library unavailable")
def test_only_the_requested_scalar_max_changes():
    fxc = D3DCompiler().compile("""
        float4 main(float4 c : TEXCOORD) : SV_Target {
            return float4(c.xyz, max(c.x, c.y));
        }
    """, "main", "ps_5_0", release=True)
    ops = decode(parse(fxc)).body
    op = next(o for o in ops if o.name == "max")
    changed, offset = _isolate(fxc, [[op.offset, 8]])
    assert offset == op.offset
    after = decode(parse(changed)).body
    assert [a for a, b in zip(ops, after, strict=True) if a != b] == [op]
    assert next(o for o in after if o.name == "max").args == (op.args[0], op.args[2], op.args[1])
    for plan in ([], [[op.offset, 1]], [[op.offset + 1, 8]]):
        with pytest.raises(ToolchainError):
            _isolate(fxc, plan)


@pytest.mark.parametrize("slot", [0, 1, 6])
def test_glass_slot_is_reflected_and_checks_the_initial_fields(slot):
    source = """
        cbuffer CB_GLASS : register(bN) {
            struct {float front; float back; float2 other; } info;
        };
        float4 main(float3 coord : TEXCOORD) : SV_Target {
            return float4(coord.xy,info.front,info.back);
        }
    """.replace("bN", f"b{slot}")

    def locate(text):
        return _glass_slot(D3DCompiler().compile(text, "main", "ps_5_0", release=True))

    assert locate(source) == slot
    with pytest.raises(ToolchainError, match="reflected CB_GLASS"):
        locate(source.replace("CB_GLASS", "CB_COLOR"))
    with pytest.raises(ToolchainError, match="opacity fields"):
        locate(source.replace("float front", "uint front"))


@pytest.mark.parametrize("slot", [0, 1])
def test_glass_probe_checks_inputs_outputs_and_repeated_difference(tmp_path, slot):
    alpha = 0x80000000
    (tmp_path / f"cb{slot}.bin").write_bytes(struct.pack("<ff", -1, -1) + bytes(65528))
    frame = struct.pack("<12xI", alpha) * 64
    (tmp_path / "t15.bin").write_bytes(frame)
    (tmp_path / "baseline.bin").write_bytes(bytes(2048))
    words = [0] * 512
    words[3] = alpha
    (tmp_path / "candidate.bin").write_bytes(struct.pack("<512I", *words))
    report = {
        "samplers": [{"slot": 11, "filter": "point"}], "bitwise": True, "driver": "warp",
        "stage": "pixel", "seed": _SEED, "tested_cases": 1, "compared_values": 512,
        "width": 8, "height": 8, "output_targets": 2,
        "exact_values": 511, "differing_values": 1, "passed": False,
        "constant_buffers": [{"slot": slot, "profile": "material"}],
        "replay": {"baseline_changed_values": 0, "candidate_changed_values": 0, "pair_differing_values": 1},
    }

    def check(**overrides):
        return _check_capture(tmp_path, {**report, **overrides}, "warp", "point", alpha, slot)

    hashes, left, right = check()
    assert left[3] == 0 and right[3] == alpha and hashes["candidate"] != hashes["baseline"]
    for change in ({"exact_values": 512}, {"passed": True}, {"bitwise": False}, {"samplers": []},
                   {"seed": _SEED + 1}, {"constant_buffers": []}, {"differing_values": 2},
                   {"replay": {**report["replay"], "baseline_changed_values": 1}}):
        with pytest.raises(ToolchainError):
            check(**change)
    (tmp_path / "t15.bin").write_bytes(frame[:-4] + bytes(4))
    with pytest.raises(ToolchainError, match="input"):
        check()
    (tmp_path / "t15.bin").write_bytes(frame)
    (tmp_path / "candidate.bin").write_bytes(bytes(2044))
    with pytest.raises(ToolchainError, match="incomplete"):
        check()


def test_glass_viewer_binds_the_programs_both_queries_and_one_specific_swap(tmp_path):
    key = "1234567890ABCDEF"
    selector = "SM_SHADER_" + key
    folder = tmp_path / "proof" / key
    folder.mkdir(parents=True)
    query = b"; rebuilt DWORD 3\n; symmetry of max at v1,\n; rebuilt DWORD 5\n; symmetry of max at v9,\n"
    (folder / "query.smt2").write_bytes(query)
    proof = {
        "selector": selector, "source_sha256": "shared", "original_sha256": "a", "rebuilt_sha256": "b",
        "query_sha256": hashlib.sha256(query).hexdigest(),
        "restored": {"rebuilt_sha256": "c", "query_sha256": "ordered"},
    }
    (folder / "result.json").write_text(json.dumps(proof))
    data = {"selector": selector, "offset": 5, "programs": {"original": "a", "fxc": "b", "restored": "c"}}
    report = {"shaders": [proof], "shared": {selector: {"source_sha256": "shared"}}}
    assert _bind_glass(tmp_path, data, report) == "v9"
    for side in data["programs"]:
        with pytest.raises(ToolchainError, match="differs"):
            _bind_glass(tmp_path, {**data, "programs": {**data["programs"], side: "wrong"}}, report)
    with pytest.raises(ToolchainError, match="missing"):
        _bind_glass(tmp_path, {**data, "offset": 7}, report)
    with pytest.raises(ToolchainError, match="differs"):
        _bind_glass(tmp_path, data, {**report, "shared": {selector: {"source_sha256": "other"}}})
    (folder / "query.smt2").write_bytes(query.replace(b"v9", b"v8"))
    with pytest.raises(ToolchainError, match="query differs"):
        _bind_glass(tmp_path, data, report)


def test_glass_viewer_rejects_missing_stages_and_shader(demo, tmp_path):
    target = tmp_path / "export"
    with pytest.raises(ToolchainError, match="requires --viewer"):
        export_library(demo, target, glass_device="warp")
    with pytest.raises(ToolchainError, match="needs a transparent glass shader"):
        export_library(demo, target, viewer=True, restore_order=True, glass_device="warp")
    assert not target.exists()
