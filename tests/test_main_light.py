from pathlib import Path

import pytest

from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.features import specialize_features
from shader_toolchain.hlsl import resolve_local_includes
from shader_toolchain.proof.solver import verify_bytecodes
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.main_light import _execution, light_source
from shader_toolchain.recipes.material import CLUSTER_HELPERS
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
        assert "float angle = SunAngle(facing);" in directional
        assert "DirectionalColor(angle," in directional
    assert "FilterSpot" in medium and "FilterSpot" not in low
    assert "CascadeVisibility(" in high and "CascadeVisibility(" not in medium
    assert "tSSS.Load" in medium and "taCookiesFlow.SampleGrad" in medium
    assert "tSSS.Load" not in low and "taCookiesFlow.SampleGrad" not in low


def test_cluster_word_iterator_preserves_sparse_word_and_light_indices() -> None:
    declarations = """
struct ClusterInfo {
    float fRcpClusterRange, fClusterNearBias;
    float3 vVoxelDims;
    uint uClusterWidth, uClusterSliceSize;
};
ClusterInfo cb_cluster;
StructuredBuffer<uint> sbVoxelLightIds : register(t21);
"""
    header = """
uint main(nointerpolation uint2 voxel : TEXCOORD) : SV_Target {
    uint sum = 0;
    uint words = voxel.x;
"""
    entry = """
    MaterialCluster cluster;
    cluster.header = words;
    cluster.firstWord = voxel.y;
    while (words) {
        uint firstId;
        uint bits = TakeClusterWord(cluster, words, firstId);
        while (bits)
            sum = sum * 3u + TakeClusterId(firstId, bits);
    }
    return sum;
}
"""
    # Reference the two-level layout directly. A rolling sum makes iteration
    # order visible even if different words cover the same set of bit numbers.
    reference = """
    while (words) {
        uint word = firstbitlow(words);
        words ^= 1u << word;
        uint bits = sbVoxelLightIds[voxel.y + word];
        while (bits) {
            uint bit = firstbitlow(bits);
            bits ^= 1u << bit;
            sum = sum * 3u + (word * 32u + bit);
        }
    }
    return sum;
}
"""
    helpers = "\n".join(asset(name + ".hlsl") for name in CLUSTER_HELPERS)
    cluster = specialize_features(helpers, {"test": ["SHADOW_FEEDBACK"]})["test"]
    compiler = D3DCompiler()
    before = compiler.compile(declarations + header + reference, "main", "ps_5_0")
    after = compiler.compile(declarations + cluster + header + entry, "main", "ps_5_0")
    record = verify_bytecodes(before, after, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}


def test_seven_tap_filter_reduces_the_four_comparison_quads_in_rows() -> None:
    declarations = """
Texture2DArray<float4> cascades : register(t5);
SamplerComparisonState shadows : register(s12);
"""
    entry = """
float main(float4 at : TEXCOORD0, float2 f : TEXCOORD1) : SV_Target {
    return FilterShadowSeven(cascades, shadows, at.xyz, at.w, f);
}
"""
    # A scalar reference for the outer and inner row pairs.
    # GatherCmp returns the upper pair in wz and the lower pair in xy.
    reference = """
float main(float4 at : TEXCOORD0, float2 f : TEXCOORD1) : SV_Target {
    float4 a = cascades.GatherCmp(shadows, at.xyz, at.w, int2(-1, -1));
    float4 b = cascades.GatherCmp(shadows, at.xyz, at.w, int2( 1, -1));
    float4 c = cascades.GatherCmp(shadows, at.xyz, at.w, int2(-1,  1));
    float4 d = cascades.GatherCmp(shadows, at.xyz, at.w, int2( 1,  1));
    float x = f.x, y = f.y, u = 1 - x, v = 1 - y;
    float l = 0.5 - x * 0.5, m = x * -0.5 + 1, r = 0.5 + x * 0.5;
    float4 sums;
    sums.x = v * (a.w * l + a.z * m) + v * (b.w * r + b.z * x * 0.5);
    sums.y = y * (a.x * l + a.y * m) + y * (b.x * r + b.y * x * 0.5);
    sums.x += v * (c.w * l + m * c.z);
    sums.y += y * (c.x * l + m * c.y);
    sums.x += v * (d.w * r + d.z * x * 0.5);
    sums.y += y * (d.x * r + d.y * x * 0.5);
    sums.z = v * (a.x * u + a.y) + v * (b.y * x + b.x);
    sums.w = y * (c.w * u + c.z) + y * (d.z * x + d.w);
    return dot(sums, 1.0);
}
"""
    body = specialize_features(asset("shadow_filter.hlsl"), {"test": []})["test"]
    compiler = D3DCompiler()
    before = compiler.compile(declarations + reference, "main", "ps_5_0")
    after = compiler.compile(declarations + body + entry, "main", "ps_5_0")
    record = verify_bytecodes(before, after, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}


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
