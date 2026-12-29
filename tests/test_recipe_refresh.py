import hashlib
import json
from pathlib import Path

import pytest

from shader_toolchain.hlsl import hlsl_token_sha256, load_semantic_variants
from shader_toolchain.recipes import refresh
from shader_toolchain.reconstruct import ToolchainError


def fixture(corpus, monkeypatch):
    (corpus / "hlsl").mkdir()
    (corpus / "original.dxbc").write_bytes(b"original")
    records = [
        dict(
            source_name=name, selector=f"SM_SHADER_{index:016X}", defines=["PIXEL_SHADER"],
            bundle_index=index, dxbc_path="original.dxbc",
            dxbc_sha256=hashlib.sha256(b"original").hexdigest(),
        )
        for index, name in enumerate(("a", "b", "c"))
    ]
    (corpus / "manifest.json").write_text(json.dumps({"summary": {}, "shaders": records}))
    value = [1]
    calls = []

    def make_recipe(name):
        def recipe(staging, records, blobs, compiler):
            calls.append(name)
            shader = next(s for s in records if s["source_name"] == name)
            assert blobs[shader["bundle_index"]] == b"original"
            root = staging / "semantic"
            inc = root / "include"
            inc.mkdir(parents=True, exist_ok=True)
            helper = inc / "value.hlsl"
            if not helper.exists():
                helper.write_text(f"float value = {value[0]};\n")
            (inc / "common.hlsl").write_text('#include "value.hlsl"\n')
            module = root / f"{name}.hlsl"
            module.write_text('// SM_SHARED_MODULE 1\n#include "include/common.hlsl"\n')
            body = load_semantic_variants(module, root, {shader["selector"]: shader["defines"]})
            shader["semantic_hlsl_path"] = f"semantic/{name}.hlsl"
            shader["semantic_hlsl_token_sha256"] = hlsl_token_sha256(body[shader["selector"]])
            return {"name": name, "shader_count": 1}

        return recipe

    monkeypatch.setattr(refresh, "REGISTRY", {
        "a": make_recipe("a"), "b": make_recipe("b"), "c": lambda *args: None,
    })
    return calls, value


def test_refresh_validates_all_consumers_of_changed_nested_includes(tmp_path, monkeypatch):
    calls, value = fixture(tmp_path, monkeypatch)
    refresh.refresh_recipes(tmp_path, ["a", "b"])
    assert calls == ["a", "b"]
    calls.clear()
    refresh.refresh_recipes(tmp_path, ["a"])
    assert calls == ["a"]
    calls.clear()
    value[0] = 2
    refresh.refresh_recipes(tmp_path, ["b"])
    assert calls == ["b", "a"]
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    a, b, _ = manifest["shaders"]
    assert a["semantic_hlsl_token_sha256"] == b["semantic_hlsl_token_sha256"]
    assert "value = 2;" in (tmp_path / "semantic/include/value.hlsl").read_text()


def test_no_publication_on_recipe_failure_or_edited_consumer(tmp_path, monkeypatch):
    _, value = fixture(tmp_path, monkeypatch)
    refresh.refresh_recipes(tmp_path, ["a", "b"])
    before = (tmp_path / "manifest.json").read_bytes()
    value[0] = 2
    with pytest.raises(ToolchainError, match="did not recognize"):
        refresh.refresh_recipes(tmp_path, ["a", "c"])
    assert "value = 1;" in (tmp_path / "semantic/include/value.hlsl").read_text()
    edited = tmp_path / "semantic/a.hlsl"
    edited.write_text(edited.read_text() + "float extra = 1;\n")
    with pytest.raises(ToolchainError, match="contains edits"):
        refresh.refresh_recipes(tmp_path, ["b"], replace_edits=True)
    assert "extra" in edited.read_text()
    assert before == (tmp_path / "manifest.json").read_bytes()
    refresh.refresh_recipes(tmp_path, ["a"], replace_edits=True)
    assert "extra" not in edited.read_text()


def test_publish_rolls_back_replaced_and_new_files(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "existing").write_text("new")
    (staging / "additional").write_text("created")
    (tmp_path / "existing").write_text("old")
    with pytest.raises(FileNotFoundError):
        refresh._publish(staging, tmp_path, [Path("existing"), Path("additional"), Path("missing")])
    assert (tmp_path / "existing").read_text() == "old"
    assert not (tmp_path / "additional").exists()


def test_header_changes_reach_modules_through_mixed_include_extensions(tmp_path):
    root = tmp_path / "semantic"
    lib = root / "include"
    lib.mkdir(parents=True)
    (root / "effect.hlsl").write_text('#include "include/filter.hlsli"')
    (lib / "filter.hlsli").write_text('#include "filter.h"')
    (lib / "filter.h").write_text("float f;")
    assert refresh._consumers(root, {lib / "filter.h"}) == {"effect"}


def test_late_editor_save_aborts_publication_and_keeps_local_text(tmp_path, monkeypatch):
    _, value = fixture(tmp_path, monkeypatch)
    refresh.refresh_recipes(tmp_path, ["a", "b"])
    original = refresh.REGISTRY["b"]
    module = tmp_path / "semantic/b.hlsl"
    edit = module.read_text() + "// work in progress\n"
    manifest = (tmp_path / "manifest.json").read_bytes()

    def save_during_validation(*args):
        result = original(*args)
        module.write_text(edit)
        return result

    monkeypatch.setitem(refresh.REGISTRY, "b", save_during_validation)
    value[0] = 2
    with pytest.raises(ToolchainError, match="changed during refresh"):
        refresh.refresh_recipes(tmp_path, ["b"])
    assert module.read_text() == edit
    assert (tmp_path / "manifest.json").read_bytes() == manifest
    assert "value = 1;" in (tmp_path / "semantic/include/value.hlsl").read_text()
