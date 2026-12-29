from pathlib import Path

import pytest

from shader_toolchain.hlsl import load_semantic_variants
from shader_toolchain.recipes.common import asset, ensure_asset_include
from shader_toolchain.recipes.post_smaa import _key, _stage_library, apply_post_smaa_recipe
from shader_toolchain.sbc import D3DCompiler


def test_smaa_pairing_depends_on_the_search_radius_only_for_weights() -> None:
    low = "SMAA_PRESET_LOW=1"
    high = "SMAA_PRESET_HIGH=1"
    for phase in ("EDGE_DETECTION", "NEIGHBORHOOD_BLENDING"):
        assert _key([phase, low]) == _key([phase, high]) == (phase, "")
    assert _key(["BLENDING_WEIGHTS", low]) != _key(["BLENDING_WEIGHTS", high])
    assert _key([low, "EDGE_DETECTION", "BLENDING_WEIGHTS"]) is None
    assert _key(["BLENDING_WEIGHTS", low, high]) is None


@pytest.mark.parametrize("phase", ["EDGE_DETECTION", "BLENDING_WEIGHTS", "NEIGHBORHOOD_BLENDING"])
def test_smaa_export_has_one_entry_and_the_active_textures(tmp_path: Path, phase: str) -> None:
    for helper in ("fullscreen_triangle.hlsl", "projection_abi.hlsl"):
        ensure_asset_include(tmp_path, helper)
    _stage_library(tmp_path)
    root = tmp_path / "semantic"
    compiler = D3DCompiler()
    records = []
    original = []
    for i, stage in enumerate(("vertex", "pixel")):
        entry = "mainVS" if stage == "vertex" else "mainPS"
        selector = f"SM_SHADER_{i:016X}"
        flags = [stage.upper() + "_SHADER", phase, "SMAA_PRESET_HIGH=1"]
        records.append({
            "source_name": "post_smaa", "stage": stage, "entry_point": entry,
            "selector": selector, "defines": flags, "bundle_index": i,
        })
        module = root / "example.hlsl"
        module.write_text(
            "// SM_SHARED_MODULE 1\n" + asset("post_smaa_bindings.hlsl")
            + asset(f"post_smaa_{stage}.hlsl")
        )
        source = load_semantic_variants(module, root, {selector: flags})[selector]
        original.append(compiler.compile_variant(source, records[-1]))
    assert apply_post_smaa_recipe(tmp_path, records, original, compiler)
    vs, ps = load_semantic_variants(
        root / "post_smaa.hlsl", root, {s["selector"]: s["defines"] for s in records},
    ).values()
    assert "mainPS(" not in vs and "SM_LIBRARY_BEGIN" not in vs
    assert "mainVS(" not in ps and ps.count("float4 mainPS(") + ps.count("float2 mainPS(") == 1
    assert ("tArea : register(t1)" in ps) == (phase == "BLENDING_WEIGHTS")
    execution = records[1]["semantic_execution"]
    assert execution["vertex_selector"] == records[0]["selector"]
    assert [b["slot"] for b in execution["constant_buffers"]] == [0, 5]
    if phase == "BLENDING_WEIGHTS":
        assert execution["texture_sizes"][1:] == [[160, 560], [64, 16]]
