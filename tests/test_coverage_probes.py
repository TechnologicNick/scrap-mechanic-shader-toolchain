from collections import Counter
import hashlib
from pathlib import Path
import runpy

import pytest

from shader_toolchain import coverage_probes as coverage
from shader_toolchain.features import specialize_features
from shader_toolchain.recipes import REGISTRY
from shader_toolchain.recipes.common import asset
from shader_toolchain.reconstruct import ToolchainError


def test_every_recipe_has_a_coverage_command():
    script = Path(__file__).resolve().parents[1] / "scripts/check-shader-coverage.py"
    assert runpy.run_path(str(script))["PROBES"].keys() == REGISTRY.keys()


def test_asset_pose_probe_zeroes_the_third_weight_and_preserves_cutoff():
    script = Path(__file__).resolve().parents[1] / "scripts/check-shader-coverage.py"
    probes = runpy.run_path(str(script))["vertex_probes"]
    flags = ["VERTEX_SHADER", "TRANSFER_NORMAL", "VS_POSE_0_ANIM", "VS_POSE_1_ANIM", "VS_POSE_2_ANIM"]
    records = [{"selector": "animated", "stage": "vertex", "defines": flags}]
    (label, selector, original, edit), = probes("main_asset", records)
    assert (label, selector) == ("third pose weight", "animated")
    bodies = specialize_features(asset("main_asset_vertex.hlsl"), {
        "plain": flags, "cutoff": [*flags, "TRANSFER_CUTOFF"],
    })
    for name, body in bodies.items():
        assert body.count(original) == 1
        changed = body.replace(original, edit)
        poses = changed.split("uint3 poses = ", 1)[1].split(";", 1)[0]
        assert poses.rstrip().endswith("0u)") and "instance.z" not in poses
        assert ("result.cutoff = float(vertex.instance.z & 65535u) / 65535.0;" in changed) == (name == "cutoff")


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


@pytest.fixture
def demo():
    return {"shaders": [{"source_name": "demo", "selector": "a"}]}


def test_all_stale_edits_are_reported_before_running_a_device(monkeypatch, tmp_path, demo):
    def expand(root, records, *, selector):
        assert selector == {"a"}
        return {"a": "x y y z"}

    monkeypatch.setattr(coverage, "expand_semantic_records", expand)
    monkeypatch.setattr(coverage, "fuzz_semantic_shader", lambda *a, **k: pytest.fail("device"))
    with pytest.raises(ToolchainError) as error:
        coverage.check_probes(tmp_path, demo, 3, True, "demo", [
            ("valid", "a", "x", "z"), ("removed", "a", "q", "r"),
            ("ambiguous", "a", "y", "w"), ("noop", "a", "z", "z"),
            ("retired", "b", "w", "z"),
        ])
    assert "removed: found 0" in str(error.value)
    assert "ambiguous: found 2" in str(error.value)
    assert "noop: unchanged edit" in str(error.value)
    assert "retired: missing selector" in str(error.value)


def test_probe_requires_a_stable_difference_after_a_passing_baseline(monkeypatch, tmp_path, demo):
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

    monkeypatch.setattr(coverage, "expand_semantic_records", lambda *a, **kw: {"a": "x z"})
    monkeypatch.setattr(coverage, "fuzz_semantic_shader", run)
    args = (tmp_path, demo, 3, True, "demo",
            [("first", "a", "x", "y"), ("second", "a", "z", "w")])
    results = coverage.check_probes(*args)
    assert calls == [None, {"x": "y"}, {"z": "w"}]
    assert all(r["reached"] and r["first_case"] == 0 for r in results)
    assert results[1]["edit"] == {"original": "z", "replacement": "w"}
    assert results[1]["source_sha256"] == hashlib.sha256(b"x z").hexdigest()
    assert results[1]["edited_source_sha256"] == hashlib.sha256(b"x w").hexdigest()

    replay["pair_differing_values"] = 0
    with pytest.raises(ToolchainError, match="unstable"):
        coverage.check_probes(*args)
    baseline["passed"] = False
    with pytest.raises(ToolchainError, match="fails before"):
        coverage.check_probes(*args)


def test_mutation_campaign_checks_the_proof_against_the_device(monkeypatch, tmp_path, demo):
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

    monkeypatch.setattr(coverage, "expand_semantic_records", lambda *a, **kw: {"a": "x"})
    monkeypatch.setattr(coverage, "fuzz_semantic_shader", run)
    args = (tmp_path, demo, 3, True, "demo", [("position", "a", "x", "y")])
    row, = coverage.check_probes(*args, prove=True)
    assert row["baseline_validation"] == baseline
    assert row["validation"] == mutant
    mutant.update(status="conditional", assumptions=["symmetric-min"])
    with pytest.raises(ToolchainError, match="accepted a device-observable edit"):
        coverage.check_probes(*args, prove=True)
    baseline.update(status="unsupported")
    with pytest.raises(ToolchainError, match="lacks a proof"):
        coverage.check_probes(*args, prove=True)
