from shader_toolchain.dataflow import ValueGraph
from shader_toolchain.gpu_fuzz import VERTEX_HARNESSES
from shader_toolchain.proof.solver import verify_bytecodes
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


def test_volume_lists_share_the_cluster_iterator_without_shifting_cone_ids() -> None:
    # Run the real traversal with order-sensitive integer hashes in place of
    # the light integrals. Keep all header bits and table entries symbolic.
    source = asset("post_volumetric_pixel.hlsl")
    traversal = source[source.index("float3 IntegrateClusteredVolumes("):source.index("void mainPS(")]
    traversal = traversal.replace("float3", "uint2").replace("uint2 radiance = 0.0;", "uint2 radiance = 0;")
    declarations = """
StructuredBuffer<uint> sbVolumetricIds : register(t1);
struct VolumetricRay { uint unused; };
uint2 IntegrateSphereVolume(uint id, VolumetricRay ray, uint2 sums) {
    sums.x = 3u * sums.x + id;
    return sums;
}
uint2 IntegrateConeVolume(uint id, VolumetricRay ray, uint2 sums) {
    sums.y = 5u * sums.y + id;
    return sums;
}
"""
    entry = """
uint2 main(nointerpolation uint tile : TEXCOORD) : SV_Target {
    uint address = 17u * tile;
    uint header = sbVolumetricIds[address];
"""
    reference = """
    uint2 sums = 0;
    uint words = header & 255u;
    while (words) {
        uint word = firstbitlow(words);
        words ^= 1u << word;
        uint mask = sbVolumetricIds[address + 1u + word];
        while (mask) {
            uint bit = firstbitlow(mask);
            mask ^= 1u << bit;
            sums.x = 3u * sums.x + (32u * word + bit);
        }
    }
    words = header & 0xff00u;
    while (words) {
        uint word = firstbitlow(words);
        words ^= 1u << word;
        uint mask = sbVolumetricIds[address + 1u + word];
        while (mask) {
            uint bit = firstbitlow(mask);
            mask ^= 1u << bit;
            sums.y = 5u * sums.y + (32u * (word - 8u) + bit);
        }
    }
    return sums;
}
"""
    compiler = D3DCompiler()
    before = compiler.compile(declarations + entry + reference, "main", "ps_5_0")
    body = declarations + asset("cluster_bits.hlsl") + traversal + entry + """
    VolumetricRay ray = (VolumetricRay)0;
    return IntegrateClusteredVolumes(header, address + 1u, ray);
}
"""
    after = compiler.compile(body, "main", "ps_5_0")
    record = verify_bytecodes(before, after, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}
    wrong = compiler.compile(body.replace(" - 256;", ";"), "main", "ps_5_0")
    assert verify_bytecodes(before, wrong, ordered_only=True).record["status"] == "inconclusive"
