from unittest.mock import patch

import pytest

from shader_toolchain.recipes import validation
from shader_toolchain.sbc import D3DCompiler


SOURCE = "float4 main() : SV_Target { return float4(1, 2, 3, 4); }\n"


@pytest.fixture
def checked():
    records = [
        {"stage": "pixel", "entry_point": "main", "bundle_index": i, "selector": key, "defines": []}
        for i, key in enumerate(("paint", "glass"))
    ]
    code = D3DCompiler().compile(SOURCE, "main", "ps_5_0")
    sources = {"paint": SOURCE, "glass": SOURCE}
    blobs = [code, code]
    results = validation.validate_variants("example", records, sources, blobs, 2)
    for record, checks in zip(records, results, strict=True):
        record.update(checks)
    return records, sources, blobs, results


def test_reuse_matches_full_check_and_tracks_exact_compiler_text(checked):
    records, sources, blobs, results = checked
    with patch.object(validation, "compare_traces", wraps=validation.compare_traces) as trace:
        assert validation.validate_variants("example", records, sources, blobs, 2) == results
        trace.assert_not_called()
        sources["paint"] += "// comment\n"
        updated = validation.validate_variants("example", records, sources, blobs, 2)
        trace.assert_called_once()
    assert updated[1] == results[1]
    assert updated[0]["semantic_validation_sha256"] != results[0]["semantic_validation_sha256"]
    assert updated[0]["semantic_hlsl_token_sha256"] == results[0]["semantic_hlsl_token_sha256"]


@pytest.mark.parametrize("reason", ["source", "original", "entry"])
def test_changed_validation_input_cannot_hide_behind_previous_success(checked, reason):
    records, sources, blobs, _ = checked
    changed = SOURCE.replace("1, 2", "1, 7")
    if reason == "source":
        sources["glass"] = changed
    elif reason == "original":
        blobs[1] = D3DCompiler().compile(changed, "main", "ps_5_0")
    else:
        records[1]["entry_point"] = "missing"
    with pytest.raises(RuntimeError, match="example glass .*compile|example glass changed output"):
        validation.validate_variants("example", records, sources, blobs, 2)


def test_settings_and_validator_revision_invalidate_cached_checks(checked, monkeypatch):
    records, sources, blobs, results = checked
    vertex = dict(records[0], stage="vertex")
    first = validation._input_id(vertex, SOURCE, blobs[0])
    vertex["defines"] = ["VS_SKIP_OPTIMIZATION"]
    assert validation._input_id(vertex, SOURCE, blobs[0]) != first
    monkeypatch.setattr(validation, "_validator_id", lambda: b"another compiler or checker")
    with patch.object(validation, "compare_traces", wraps=validation.compare_traces) as trace:
        updated = validation.validate_variants("example", records, sources, blobs, 2)
        assert trace.call_count == len(records)
    assert updated != results


def test_incomplete_or_stale_result_requires_a_new_trace(checked):
    records, sources, blobs, results = checked
    records[0]["semantic_traced_outputs"] = 200
    del records[1]["semantic_validation_sha256"]
    with patch.object(validation, "compare_traces", wraps=validation.compare_traces) as trace:
        assert validation.validate_variants("example", records, sources, blobs, 2) == results
        assert trace.call_count == len(records)
