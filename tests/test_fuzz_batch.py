import json
import runpy
import sys
from pathlib import Path

import pytest

from shader_toolchain import gpu_fuzz
from shader_toolchain.reconstruct import ToolchainError

SCRIPT = Path(__file__).parents[1] / "scripts" / "fuzz-module-batch.py"


@pytest.mark.parametrize("failure", [None, "control", "hash", "short"])
def test_module_batch_checks_every_selector_and_reports_failures(
    tmp_path, monkeypatch, failure
) -> None:
    semantic = tmp_path / "semantic"
    semantic.mkdir()
    rows = []
    for name in ("parts", "lights"):
        (semantic / f"{name}.hlsl").write_text(f"// SM_SHARED_MODULE 1\n// {name}\n")
        for stage in ("pixel", "vertex"):
            rows.append({
                "stage": stage, "source_name": name, "selector": name + stage,
                "semantic_hlsl_path": f"semantic/{name}.hlsl", "defines": [],
                "dxbc_sha256": "original",
            })
    (tmp_path / "manifest.json").write_text(json.dumps({"shaders": rows}))

    def compare(corpus, *, expanded_sources, source_name, pixel_selector, cases, **kwargs):
        assert corpus == tmp_path
        assert kwargs["driver_defaults"] and not kwargs["warp"]
        assert source_name in expanded_sources[pixel_selector]
        problem = failure if pixel_selector == "partspixel" else None
        if problem == "control":
            raise ToolchainError("control failed")
        return {
            "baseline_dxbc_sha256": "other" if problem == "hash" else "original",
            "candidate_dxbc_sha256": "candidate",
            "comparison": {
                "passed": True, "tested_cases": cases - int(problem == "short"),
                "compared_values": cases * 4,
            },
        }

    monkeypatch.setattr(gpu_fuzz, "fuzz_semantic_shader", compare)
    report = tmp_path / "results.json"
    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT), str(tmp_path), "parts", "lights", "--all", "--jobs", "2",
        "--driver-defaults", "--report", str(report),
    ])
    assert runpy.run_path(str(SCRIPT))["main"]() == (2 if failure else 0)
    results = json.loads(report.read_text())
    assert [r["selector"] for r in results] == [r["selector"] for r in rows]
    assert [r["passed"] for r in results] == [not failure, True, True, True]


def test_empty_batch_cannot_report_success(tmp_path, monkeypatch) -> None:
    (tmp_path / "manifest.json").write_text('{"shaders": []}')
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(tmp_path), "absent"])
    with pytest.raises(SystemExit) as exit_code:
        runpy.run_path(str(SCRIPT))["main"]()
    assert exit_code.value.code != 0


@pytest.mark.parametrize("flag,status,ok", [
    ("--prove", "proved", True),
    ("--prove", "conditional", True),
    ("--prove", "inconclusive", False),
    ("--restore-order", "conditional", False),
    ("--restore-order", "proved", True),
    ("--restore-order", "stale", False),
    ("--restore-order", "zero-values", False),
])
def test_batch_requires_proof_for_the_actual_tested_bytes(tmp_path, monkeypatch, flag, status, ok):
    source = tmp_path / "semantic/demo.hlsl"
    source.parent.mkdir()
    source.write_text("// SM_SHARED_MODULE 1\n// demo\n")
    row = {
        "stage": "pixel", "source_name": "demo", "selector": "SM_SHADER_0000000000000001",
        "semantic_hlsl_path": "semantic/demo.hlsl", "dxbc_sha256": "original", "defines": [],
    }
    other = {**row, "selector": "SM_SHADER_0000000000000002", "defines": ["SECOND"]}
    (tmp_path / "manifest.json").write_text(json.dumps({"shaders": [row, other]}))

    def compare(*args, **kwargs):
        assert list(kwargs["expanded_sources"]) == [row["selector"]]
        assert "demo" in kwargs["expanded_sources"][row["selector"]]
        assert kwargs["prove"] == (flag == "--prove")
        assert kwargs["restore_order"] == (flag == "--restore-order")
        count = 0 if status == "zero-values" else 8
        proof = {
            "status": "proved" if status in {"stale", "zero-values"} else status,
            "assumptions": ["symmetric-min"] if status == "conditional" else [],
            "original_sha256": "original", "rebuilt_sha256": "stale" if status == "stale" else "new",
        }
        return {
            "baseline_dxbc_sha256": "original", "candidate_dxbc_sha256": "new",
            "comparison": {"passed": True, "bitwise": True, "tested_cases": kwargs["cases"],
                           "compared_values": count, "exact_values": count},
            "validation": proof,
        }

    monkeypatch.setattr(gpu_fuzz, "fuzz_semantic_shader", compare)
    target = tmp_path / "results.json"
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(tmp_path), "demo", flag, "--bitwise", "--count", "1",
                                      "--report", str(target)])
    assert runpy.run_path(str(SCRIPT))["main"]() == (0 if ok else 2)
    item, = json.loads(target.read_bytes())
    assert item["passed"] == ok
    if "error" not in item:
        assert item["validation"]["status"] == status
