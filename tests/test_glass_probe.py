"""The directed glass example must bind a single FXC swap and exact word captures."""

import hashlib
import json
import struct

import pytest

from shader_toolchain.dxbc import parse
from shader_toolchain.export import export_library
from shader_toolchain.glass_probe import _SEED, _check_capture, _isolate
from shader_toolchain.proof.tokens import decode
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.viewer import _bind_glass
from test_proof_batch import demo, has_writer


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


def test_glass_probe_checks_inputs_outputs_and_repeated_difference(tmp_path):
    alpha = 0x80000000
    (tmp_path / "cb0.bin").write_bytes(struct.pack("<ff", -1, -1) + bytes(65528))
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
        "exact_values": 511, "passed": False,
        "replay": {"baseline_changed_values": 0, "candidate_changed_values": 0, "pair_differing_values": 1},
    }

    def check(**overrides):
        return _check_capture(tmp_path, {**report, **overrides}, "warp", "point", alpha)

    hashes, left, right = check()
    assert left[3] == 0 and right[3] == alpha and hashes["candidate"] != hashes["baseline"]
    for change in ({"exact_values": 512}, {"passed": True}, {"bitwise": False}, {"samplers": []},
                   {"seed": _SEED + 1}, {"replay": {**report["replay"], "baseline_changed_values": 1}}):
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
    with pytest.raises(ToolchainError, match="needs main_part"):
        export_library(demo, target, viewer=True, restore_order=True, glass_device="warp")
    assert not target.exists()
