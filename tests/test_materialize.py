import json
import sys

import pytest

from shader_toolchain.cli import main
from shader_toolchain.materialize import (
    filter_semantic_records,
    materialize_semantic_variant,
    select_semantic_record,
)
from shader_toolchain.reconstruct import ToolchainError


RECORDS = [
    {
        "selector": "SM_SHADER_0000000000000001",
        "source_name": "example",
        "stage": "pixel",
        "entry_point": "mainPS",
        "defines": ["PIXEL_SHADER", "FEATURE"],
        "semantic_hlsl_path": "semantic/example.hlsl",
    },
    {
        "selector": "SM_SHADER_0000000000000002",
        "source_name": "example",
        "stage": "pixel",
        "entry_point": "mainPS",
        "defines": ["PIXEL_SHADER"],
        "semantic_hlsl_path": "semantic/example.hlsl",
    },
]


def test_select_semantic_record_by_definition() -> None:
    assert select_semantic_record(RECORDS, required_defines=["FEATURE"])[
        "selector"
    ].endswith("1")


def test_list_and_export_use_identical_filters(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "manifest.json").write_text(json.dumps({"shaders": RECORDS}))
    options = [
        "sm-shaders", "materialize", str(tmp_path), "example", "--list",
        "--stage", "pixel", "--define", "PIXEL_SHADER", "--without", "FEATURE",
    ]
    monkeypatch.setattr(sys, "argv", options)
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert [row["selector"] for row in result] == [RECORDS[1]["selector"]]
    assert filter_semantic_records(RECORDS, stage="vertex") == []
    assert select_semantic_record(RECORDS, excluded_defines=["FEATURE"]) == RECORDS[1]


def test_export_shows_the_compile_policy_and_omits_template_metadata(tmp_path) -> None:
    from shader_toolchain.hlsl import FEATURE_MARKER, render_shared_module

    record = dict(RECORDS[0], stage="vertex", entry_point="mainVS",
                  defines=["VERTEX_SHADER", "VS_SKIP_OPTIMIZATION"])
    (tmp_path / "manifest.json").write_text(json.dumps({"shaders": [record]}))
    module = tmp_path / record["semantic_hlsl_path"]
    module.parent.mkdir()
    module.write_text(render_shared_module("example", FEATURE_MARKER + """
// SM_ENTRY_POINTS mainVS mainPS
// SM_BINDINGS_BEGIN
// SM_BINDINGS_END
float4 mainVS(float4 p : POSITION) : SV_Position { return p; }
"""))
    output = tmp_path / "readable.hlsl"
    materialize_semantic_variant(tmp_path, "example", output, split_bindings=True)
    text = output.read_text()
    assert 'fxc /T vs_5_0 /E mainVS /Ges /WX /Od "readable.hlsl"' in text
    assert "SM_ENTRY_POINTS" not in text and "SM_FEATURE_MODULE" not in text
    assert "#define VS_SKIP_OPTIMIZATION 1" in text


def test_ambiguous_semantic_selection_is_rejected() -> None:
    with pytest.raises(ToolchainError, match="matched 2 shaders"):
        select_semantic_record(RECORDS)


def test_split_libraries_remain_at_their_original_insertion_points(tmp_path) -> None:
    from shader_toolchain.hlsl import hlsl_tokens, render_shared_module, resolve_local_includes
    from shader_toolchain.materialize import expand_semantic_records

    (tmp_path / "manifest.json").write_text(json.dumps({"shaders": RECORDS}))
    module = tmp_path / RECORDS[0]["semantic_hlsl_path"]
    module.parent.mkdir()
    module.write_text(render_shared_module("example", """// SM_FEATURE_MODULE 1
// SM_ENTRY_POINTS mainPS
// SM_BINDINGS_BEGIN
// SM_LIBRARY_BEGIN types.h
#define Scalar float
// SM_LIBRARY_END
Texture2D<Scalar> depth : register(t0);
// SM_BINDINGS_END
#if FEATURE
// SM_LIBRARY_BEGIN effect.hlsl
/* library license */
#define FILTER(x) ((x) * 2.0)
// SM_LIBRARY_END
Scalar mainPS() : SV_Target { return FILTER(depth.Load(0)); }
#else
Scalar mainPS() : SV_Target { return depth.Load(0); }
#endif
"""))
    sources = expand_semantic_records(tmp_path, RECORDS)
    for i, record in enumerate(RECORDS):
        output = tmp_path / f"view{i}.hlsl"
        result = materialize_semantic_variant(
            tmp_path, "example", output, selector=record["selector"], split_bindings=True,
        )
        body = output.read_text()
        assert len(result["libraries"]) == 2 - i
        assert "library license" not in body
        assert "#if" not in body
        expanded = resolve_local_includes(body, output, tmp_path)
        assert hlsl_tokens(expanded) == hlsl_tokens(sources[record["selector"]])
    assert "library license" in (tmp_path / "view0.lib.effect.hlsl").read_text()


def test_materialize_shared_semantic_variant(tmp_path) -> None:
    corpus = tmp_path / "corpus"
    semantic = corpus / "semantic"
    semantic.mkdir(parents=True)
    (corpus / "manifest.json").write_text(
        json.dumps({"shaders": RECORDS}), encoding="utf-8"
    )
    (semantic / "example.hlsl").write_text(
        "// SM_SHARED_MODULE 1\nfloat4 mainPS() : SV_Target { return 1; }\n",
        encoding="utf-8",
    )
    output = tmp_path / "readable.hlsl"

    result = materialize_semantic_variant(
        corpus, "example", output, required_defines=["FEATURE"]
    )

    source = output.read_text(encoding="utf-8")
    assert result["selector"].endswith("1")
    assert "#define FEATURE 1" in source
    assert "SM_SELECT" not in source
