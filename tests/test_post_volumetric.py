from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.gpu_fuzz import VERTEX_HARNESSES
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.post_volumetric import VOLUMETRIC
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


def test_volumetric_asset_is_structural_shared_hlsl() -> None:
    source = asset("post_volumetric_pixel.hlsl")
    assert "#if defined(PS_SHADER_QUALITY_HIGH)" in source
    assert "IntegrateClusteredVolumes" in source
    assert "IntersectConeVolume" in source
    assert "float4 pixelAndClusterState" not in source
    assert "SM_SELECT" not in source
    assert set(VOLUMETRIC.constants) == {0, 1, 5, 9, 12}
    assert VOLUMETRIC.mips == {"tHzb": 3, "taCookies": 6, "tTemporalHzb": 3}
    assert VOLUMETRIC.structured == {1: (4 * 17, "volumetric")}
    assert "uint2(cb_cluster.vVoxelDims.xy * screenUv)" in source
    assert "uint2(float2(cb_vuViewportSize) * screenUv)" in source
    assert source.count("MarchBounds(ray, ") == 2
    for branch in (
        "cone_mask",
        "cone_intersection",
        "cone_march",
        "cone_cookie",
        "cone_shadow",
    ):
        assert source.count(f"// SM_COVERAGE_CANARY: {branch}") == 1


def test_packed_uv_harness_populates_consumed_components() -> None:
    compiler = D3DCompiler()
    code = compiler.compile(VERTEX_HARNESSES["fullscreen_packed_uv"], "harnessVS", "vs_5_0")
    outputs = ShaderReflector().abi(code, include_bindings=True)["outputs"]
    uv = next(row for row in outputs if row["semantic"] == "UNSCALED_UV")
    assert (uv["register"], uv["mask"]) == (1, 0b1100)

    graph = ValueGraph()
    trace = graph.trace(compiler.to_assembly(code, hex_literals=True).decode())
    for lane in "xy":
        value = trace.outputs[f"UNSCALED_UV0.{lane}"]
        assert value == trace.outputs[f"UV0.{lane}"]
        assert "SV_VERTEXID" in graph.format(value, 3)
