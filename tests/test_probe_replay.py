"""Replay the proof and reader payload independently of the D3D11 renderer."""

import json
import struct
import zipfile
from pathlib import Path

import pytest

from shader_toolchain import fp_probe, glass_probe
from shader_toolchain.cli import main
from shader_toolchain.probe_replay import check_probes
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.viewer import _device_tests


def _dispatch(command):
    """Supply deterministic zero output and the exact echoed word grid."""
    capture = Path(command[command.index("--capture-dir") + 1])
    capture.mkdir()
    words = fp_probe.WORDS
    height = int(command[command.index("--height") + 1])
    data = b"".join(struct.pack("<4I", x, y, z, 0) for z in words[:height] for y in words for x in words)
    for side in ("baseline", "candidate"):
        (capture / (side + ".bin")).write_bytes(data)
    return {
        "stage": "compute", "bitwise": True, "driver": "warp", "adapter": "fixture",
        "tested_cases": 1, "compared_values": len(data) // 4, "exact_values": len(data) // 4, "passed": True,
    }


def test_probe_zip_and_displayed_words_are_checked_separately(tmp_path, monkeypatch):
    viewer = tmp_path / "viewer"
    (viewer / "_reader").mkdir(parents=True)
    (viewer / "proofs.json").write_text("{}")
    monkeypatch.setattr(fp_probe, "run_harness", _dispatch)
    _device_tests(viewer, "warp", False, Path(__file__))

    def fail(_):
        pytest.fail("checking a saved probe must not run the D3D11 harness")

    monkeypatch.setattr(fp_probe, "run_harness", fail)
    evidence = tmp_path / "proof"
    summary = check_probes(viewer, evidence=evidence)
    assert summary["fp32"]["warp"] == {"cases": 7128, "differing": 0}
    assert summary == json.loads((evidence / "checks.json").read_bytes())
    with pytest.raises(ToolchainError, match="new output"):
        check_probes(viewer, evidence=evidence)
    archive = viewer / "fp32-probes.zip"
    assert check_probes(archive) == summary
    script = viewer / "_reader/devices.js"
    displayed = json.loads(script.read_text().strip()[len("loadDeviceProbes("):-2])
    displayed["devices"]["warp"]["operations"]["max"]["words"][0][0] = 1
    script.write_text("loadDeviceProbes(" + json.dumps(displayed) + ");")
    with pytest.raises(ToolchainError, match="devices.js"):
        check_probes(viewer, evidence=tmp_path / "bad")
    assert not (tmp_path / "bad").exists()
    with zipfile.ZipFile(archive) as original, zipfile.ZipFile(tmp_path / "edited.zip", "w") as edited:
        for name in original.namelist():
            data = original.read(name)
            if name == "max/warp/candidate.bin":
                data = b"\x01" + data[1:]
            edited.writestr(name, data)
    with pytest.raises(ToolchainError, match="echoed input"):
        check_probes(tmp_path / "edited.zip")


def test_all_glass_captures_contribute_to_the_summary(tmp_path):
    for sampling in ("linear", "point"):
        for word in glass_probe._WORDS:
            for side in glass_probe._SIDES:
                target = tmp_path / "warp" / f"{sampling}-{word:08x}" / side
                target.mkdir(parents=True)
                (target / "cb0.bin").write_bytes(struct.pack("<ff", -1, -1) + bytes(65528))
                (target / "t15.bin").write_bytes(struct.pack("<12xI", word) * 64)
                (target / "baseline.bin").write_bytes(bytes(2048))
                diff = int(sampling == "point" and side == "fxc" and word == 0x80000000)
                (target / "candidate.bin").write_bytes(bytes(2047) + bytes([diff << 7]))
                report = {
                    "samplers": [{"slot": 11, "filter": sampling}], "bitwise": True, "driver": "warp",
                    "adapter": "fixture", "device_flags": 0, "feature_level": "11_0", "stage": "pixel",
                    "seed": glass_probe._SEED, "tested_cases": 1, "width": 8, "height": 8,
                    "constant_buffers": [{"slot": 0, "profile": "material"}], "differing_values": diff,
                    "output_targets": 2, "compared_values": 512, "exact_values": 512 - diff,
                    "passed": not diff, "replay": {
                        "baseline_changed_values": 0, "candidate_changed_values": 0, "pair_differing_values": diff,
                    },
                }
                (target / "report.json").write_text(json.dumps(report))
    result = glass_probe._summarize(tmp_path, "warp")
    assert result["differences"] == {"fxc": 1, "isolated": 0, "restored": 0}
    assert result["cases"][5]["alpha"]["fxc"][-1] == 0x80000000
    assert len(result["cases"]) == 10
    (target / "cb0.bin").write_bytes(struct.pack("<ff", -1, -1) + bytes(65527) + b"\x01")
    with pytest.raises(ToolchainError, match="cb0 changed"):
        glass_probe._summarize(tmp_path, "warp")


def test_missing_or_malformed_archives_cannot_pass(tmp_path, capsys, monkeypatch):
    with pytest.raises(ToolchainError, match="outside"):
        check_probes(tmp_path, evidence=tmp_path / "inside")
    (tmp_path / "glass.json").write_text('{"selector": "../wrong"}')
    monkeypatch.setattr("sys.argv", ["sm-shaders", "check-probes", str(tmp_path)])
    assert main() == 1
    assert "invalid glass selector" in capsys.readouterr().err
    invalid = tmp_path / "bad.zip"
    invalid.write_bytes(b"not a zip")
    with pytest.raises(ToolchainError, match="invalid device evidence"):
        check_probes(invalid)
    with zipfile.ZipFile(invalid, "w") as archive:
        archive.writestr("devices.json", "{}")
        with pytest.warns(UserWarning):
            archive.writestr("devices.json", "{}")
    with pytest.raises(ToolchainError, match="duplicate probe archive entries"):
        check_probes(invalid)


def test_glass_viewer_requires_a_one_to_one_capture_index(tmp_path):
    reader = tmp_path / "_reader"
    reader.mkdir()
    (tmp_path / "proofs.json").write_text("{}")
    key = "SM_SHADER_11CD0E4DA8818F6E"
    script = reader / "glass-data.js"
    script.write_text('loadGlassProbe([{"selector": "' + key + '"}]);')
    with pytest.raises(ToolchainError, match="missing glass capture glass-probe-11CD0E4DA8818F6E"):
        check_probes(tmp_path)
    script.write_text('loadGlassProbe([{"selector": "../other"}]);')
    with pytest.raises(ToolchainError, match="invalid or duplicate"):
        check_probes(tmp_path)
    script.write_text("loadGlassProbe(null);")
    (tmp_path / "glass-probe.zip").touch()
    with pytest.raises(ToolchainError, match="undisplayed"):
        check_probes(tmp_path)
