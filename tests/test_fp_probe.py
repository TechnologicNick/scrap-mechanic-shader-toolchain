"""Synthetic D3D11 measurements must stay distinct from game validation."""

import hashlib
import json
import struct
import zipfile
from pathlib import Path

import pytest

from shader_toolchain.fp_probe import OPERATIONS, WORDS, _measure, _orientation, _source, probe_fp32
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.viewer import _device_tests


@pytest.mark.parametrize("op", OPERATIONS)
def test_probe_orders_the_pair_by_actual_dxbc_operands(op):
    compiler = D3DCompiler()
    sides = {
        _orientation(op, compiler.compile(_source(op, swap), "main", "cs_5_0", release=True))
        for swap in (True, False)
    }
    assert sides == {True, False}


def test_wrong_operation_and_nonidentical_input_are_rejected():
    compiler = D3DCompiler()
    for change in ("a + b", "a * a", "b * c"):
        code = _source("mul", False).replace("a * b", change)
        with pytest.raises(ToolchainError):
            _orientation("mul", compiler.compile(code, "main", "cs_5_0", release=True))


def test_measure_requires_each_echoed_input_and_classifies_bits():
    def capture(values):
        return b"".join(
            struct.pack("<4I", x, y, 0, values.get(i, 0))
            for i, (x, y) in enumerate((x, y) for y in WORDS for x in WORDS)
        )

    a = capture({2: 0x7FC00000})
    b = capture({0: 0x80000000, 1: 1, 2: 0xFFC00001, 3: 0x3F800000})
    result = _measure("min", a, b)
    assert result["by_kind"] == {"zero sign": 1, "subnormal or zero": 1, "NaN bits": 1, "other": 1}
    with pytest.raises(ToolchainError, match="echoed input"):
        _measure("min", a, b"\x01" + b[1:])
    with pytest.raises(ToolchainError, match="incomplete"):
        _measure("min", a[:-16], b[:-16])


@pytest.mark.skipif(not Path("build/gpu_diff/sm-gpu-diff.exe").is_file(), reason="build the GPU harness")
def test_warp_probe_captures_the_exact_pair_and_all_input_words(tmp_path):
    target = tmp_path / "device"
    report = probe_fp32(evidence=target, device="warp")
    assert report == json.loads((target / "devices.json").read_bytes())
    warp = report["devices"]["warp"]
    assert warp["cases"] == len(WORDS) ** 2 * (4 + len(WORDS))
    for op, row in warp["operations"].items():
        folder = target / op
        proof = report["probes"][op]
        assert proof["status"] == "conditional" and proof["symmetry_instances"] == {op: 1}
        for name, key in [("xy.dxbc", "original"), ("yx.dxbc", "rebuilt"), ("query.smt2", "query")]:
            assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == proof[key + "_sha256"]
        pair = [(folder / "warp" / f"{side}.bin").read_bytes() for side in ("baseline", "candidate")]
        assert row == _measure(op, *pair)
    with pytest.raises(ToolchainError, match="already exists"):
        probe_fp32(evidence=target, device="warp")


@pytest.mark.skipif(not Path("build/gpu_diff/sm-gpu-diff.exe").is_file(), reason="build the GPU harness")
def test_viewer_presents_the_measured_words_for_every_index(tmp_path):
    (tmp_path / "_reader").mkdir()
    _device_tests(tmp_path, "warp", False)
    script = (tmp_path / "_reader/devices.js").read_text()
    data = json.loads(script.strip().removeprefix("loadDeviceProbes(").removesuffix(");"))
    with zipfile.ZipFile(tmp_path / "fp32-probes.zip") as archive:
        for op, row in data["devices"]["warp"]["operations"].items():
            for name, words in zip(("baseline", "candidate"), row["words"], strict=True):
                capture = archive.read(f"{op}/warp/{name}.bin")
                assert words == list(struct.unpack(f"<{row['cases'] * 4}I", capture))[3::4]
