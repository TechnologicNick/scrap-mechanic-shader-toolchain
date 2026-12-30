from collections import Counter
from pathlib import Path
import runpy

import pytest

from shader_toolchain import coverage_probes as coverage
from shader_toolchain.recipes import REGISTRY
from shader_toolchain.reconstruct import ToolchainError


def test_every_recipe_has_a_coverage_command():
    script = Path(__file__).resolve().parents[1] / "scripts/check-shader-coverage.py"
    assert runpy.run_path(str(script))["PROBES"].keys() == REGISTRY.keys()


def test_markers_are_selected_by_pass_and_skip_vertices():
    records = [
        {"stage": "pixel", "selector": str(i), "defines": flags}
        for i, flags in enumerate([[], ["PS_FINAL"], ["PS_DOWN_RES"], ["PS_FIRST", "PS_DOWN_RES"]])
    ] + [{"stage": "vertex", "selector": "vs"}]
    cascade = list(coverage.marker_probes("ssgi_cascade", records))
    assert Counter(row[1] for row in cascade) == dict.fromkeys("0123", 8)
    assert [(row[1], row[0]) for row in cascade if row[0] not in coverage.CASCADE] == [
        ("0", "parent_upscale"), ("1", "final_resolve"), ("2", "downsample"), ("3", "downsample"),
    ]
    volumes = list(coverage.marker_probes("post_volumetric", records[:2]))
    assert Counter(row[1] for row in volumes) == {"0": 5, "1": 5}
    for label, _, original, edit in cascade + volumes:
        assert original == f"// SM_COVERAGE_CANARY: {label}"
        assert edit.startswith(original + "\n")
    with pytest.raises(ToolchainError, match="expected 4"):
        list(coverage.marker_probes("ssgi_cascade", records[:2]))


def test_probe_requires_a_stable_difference_after_a_passing_baseline(monkeypatch, tmp_path):
    calls = []
    baseline = {"passed": True, "tested_cases": 3}
    replay = {"baseline_changed_values": 0, "candidate_changed_values": 0, "pair_differing_values": 1}

    def run(corpus, *, source_replacements=None, **options):
        calls.append(source_replacements)
        if not source_replacements:
            return {"comparison": baseline}
        return {"comparison": {
            "passed": False, "differing_values": 1, "failed_case": 0,
            "max_absolute_error": 1.0, "replay": replay,
        }}

    monkeypatch.setattr(coverage, "expand_semantic_records", lambda root, records: {})
    monkeypatch.setattr(coverage, "fuzz_semantic_shader", run)
    args = (tmp_path, {"shaders": []}, 3, True, "demo",
            [("first", "a", "x", "y"), ("second", "a", "z", "w")])
    results = coverage.check_probes(*args)
    assert calls == [None, {"x": "y"}, {"z": "w"}]
    assert all(r["reached"] and r["first_case"] == 0 for r in results)

    replay["pair_differing_values"] = 0
    with pytest.raises(ToolchainError, match="unstable"):
        coverage.check_probes(*args)
    baseline["passed"] = False
    with pytest.raises(ToolchainError, match="fails before"):
        coverage.check_probes(*args)


def test_mutation_campaign_checks_the_proof_against_the_device(monkeypatch, tmp_path):
    baseline = {"status": "proved"}
    mutant = {"status": "inconclusive"}

    def run(corpus, *, source_replacements=None, prove=False, **options):
        assert prove
        return {
            "comparison": {
                "passed": not source_replacements, "tested_cases": 3,
                "max_absolute_error": 1 if source_replacements else 0,
                "differing_values": 1 if source_replacements else 0,
            },
            "validation": mutant if source_replacements else baseline,
        }

    monkeypatch.setattr(coverage, "expand_semantic_records", lambda root, records: {})
    monkeypatch.setattr(coverage, "fuzz_semantic_shader", run)
    args = (tmp_path, {"shaders": []}, 3, True, "demo", [("position", "a", "x", "y")])
    row, = coverage.check_probes(*args, prove=True)
    assert row["baseline_validation"] == baseline
    assert row["validation"] == mutant
    mutant.update(status="conditional", assumptions=["symmetric-min"])
    with pytest.raises(ToolchainError, match="accepted a device-observable edit"):
        coverage.check_probes(*args, prove=True)
    baseline.update(status="unsupported")
    with pytest.raises(ToolchainError, match="lacks a proof"):
        coverage.check_probes(*args, prove=True)
