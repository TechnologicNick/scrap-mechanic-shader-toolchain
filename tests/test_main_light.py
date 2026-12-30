from pathlib import Path

import pytest

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.features import specialize_features
from shader_toolchain.hlsl import resolve_local_includes
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.main_light import _execution, light_source
from shader_toolchain.sbc import D3DCompiler


def test_feature_program_replaces_mechanical_main_light_snippets(tmp_path: Path) -> None:
    raw = tmp_path / "hlsl"
    raw.mkdir()
    flags = {
        "SM_SHADER_0000000000000001": [
            "PIXEL_SHADER", "PS_SHADER_QUALITY_LOW", "PS_SHADOW_QUALITY_OFF",
        ],
        "SM_SHADER_0000000000000002": [
            "PIXEL_SHADER", "PS_SHADER_QUALITY_HIGH", "PS_DIRECTIONAL_LIGHT", "ORTHO",
        ],
        "SM_SHADER_0000000000000003": [
            "PIXEL_SHADER", "PS_SHADER_QUALITY_MEDIUM", "PS_DIRECTIONAL_LIGHT",
            "PS_TEMPORAL_AO_CASCADE", "PS_SSS", "PS_FLOW_COOKIE",
        ],
    }
    source = "#if " + "#elif ".join(
        f"defined({selector})\n"
        "Texture2D<float4> tDif : register(t0);\n"
        "// 3Dmigoto declarations\nvoid mainPS() { discard; }\n"
        for selector in flags
    ) + "#endif\n"
    (raw / "main_light.hlsl").write_text(source)
    program = light_source(tmp_path, flags)
    assert "SM_SHADER_" not in program
    assert "mainPS(" in program and "SpotLights(" in program
    root = tmp_path / "semantic"
    flattened = resolve_local_includes(program, root / "main_light.hlsl", root)
    assert flattened.count("Texture2D<float4> tDif") == 1
    assert "3Dmigoto" not in flattened and "discard" not in flattened
    low, high, medium = specialize_features(flattened, flags).values()
    assert "cb_xViewToProjection._m23" in low and "cb_vViewTranslate" not in low
    assert "cb_vViewTranslate" in high and "cb_xViewToProjection._m23" not in high
    assert "ShadeProfileLight" in high and "ShadeProfileLight" not in medium
    assert "SunResponse(" not in low
    for directional in (high, medium):
        assert directional.count("float SunResponse(") == 1
        assert "DirectionalColor(facing," in directional
    assert "FilterSpot" in medium and "FilterSpot" not in low
    assert "CascadeVisibility(" in high and "CascadeVisibility(" not in medium
    assert "tSSS.Load" in medium and "taCookiesFlow.SampleGrad" in medium
    assert "tSSS.Load" not in low and "taCookiesFlow.SampleGrad" not in low


@pytest.mark.parametrize(("quality", "limit"), [("MEDIUM", 12), ("HIGH", 24)])
def test_spot_shadow_selects_between_nine_quads_and_a_single_compare(quality, limit):
    source = """
struct Cluster { float2 vShadowAtlasDims, vShadowAtlasPixelSize; };
Cluster cb_cluster;
Texture2D<float> tShadowAtlas : register(t6);
SamplerComparisonState sShadowSamplerLinear : register(s12);
"""
    flags = ["SM_DEFERRED_LIGHT", "PS_SHADER_QUALITY_" + quality]
    source += specialize_features(
        asset("shadow_filter.hlsl") + asset("material_shadows.hlsl"), {"test": flags}
    )["test"]
    source += """
float main(float4 uv : UV0) : SV_Target {
    return FilterSpot(uv.xy, uv.z, uv.w);
}
"""
    compiler = D3DCompiler()
    code = compiler.compile(source, "main", "ps_5_0")
    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    assert len([v for v in graph.values if v.operation.startswith("gather4_c")]) == 9
    assert any(v.operation.startswith("sample_c_lz:t6") for v in graph.values)
    root = graph.format(trace.outputs["SV_TARGET0.x"], 3)
    assert ("0x41400000" if limit == 12 else "0x41c00000") in root


def test_main_light_fuzz_fixture_activates_clustered_lights(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "shader_toolchain.recipes.main_light.ShaderReflector.abi",
        lambda self, blob: {
            "resources": [
                {"type": 2, "bind_point": 5, "dimension": 5},
                {"type": 2, "bind_point": 6, "dimension": 4},
                {"type": 2, "bind_point": 8, "dimension": 5},
                {"type": 5, "bind_point": 13, "dimension": 1},
            ],
            "constant_buffers": [
                {"bind_point": slot} for slot in (0, 1, 5, 12)
            ],
        },
    )

    execution = _execution(b"fixture")

    assert execution["fixture"] == "deferred-light"
    assert _execution(b"fixture", orthographic=True)["fixture"] == "deferred-light-ortho"
    assert execution["texture_slices"] == [4, 1, 15]
    assert execution["texture_mips"] == [1, 1, 4]
    assert execution["structured_inputs"][0]["elements"] == 16 * 33
    assert execution["structured_inputs"][0]["profile"] == "main-light"
    assert {
        binding["slot"]: binding["profile"]
        for binding in execution["constant_buffers"]
    } == {
        0: "main-light-cluster",
        1: "main-light-lights",
        5: "projection",
        12: "material",
    }
