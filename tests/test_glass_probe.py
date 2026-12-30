"""The directed glass example must bind a single FXC swap and exact word captures."""

import struct

import pytest

from shader_toolchain.dxbc import parse
from shader_toolchain.glass_probe import _SEED, _check_capture, _isolate
from shader_toolchain.proof.tokens import decode
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler
from test_proof_batch import has_writer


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
