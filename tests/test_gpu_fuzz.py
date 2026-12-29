import pytest

from shader_toolchain.gpu_fuzz import select_compute_shader, select_fuzz_shader, select_shader_pair
from shader_toolchain.reconstruct import ToolchainError


def manifest_with_fxaa() -> dict:
    return {
        "shaders": [
            {
                "source_name": "post_fxaa",
                "stage": "vertex",
                "selector": "SM_SHADER_VERTEX",
            },
            {
                "source_name": "post_fxaa",
                "stage": "pixel",
                "selector": "SM_SHADER_PIXEL",
                "semantic_hlsl_path": "semantic/post_fxaa.hlsl",
            },
            {
                "source_name": "unrelated",
                "stage": "pixel",
                "selector": "SM_SHADER_OTHER",
            },
        ]
    }


def test_select_shader_pair_finds_semantic_pixel_and_vertex() -> None:
    vertex, pixel = select_shader_pair(manifest_with_fxaa(), "post_fxaa")

    assert vertex["selector"] == "SM_SHADER_VERTEX"
    assert pixel["selector"] == "SM_SHADER_PIXEL"


def test_stream_output_is_opt_in_and_does_not_replace_the_pixel_fixture() -> None:
    manifest = manifest_with_fxaa()
    vertex, pixel = manifest["shaders"][:2]
    vertex["semantic_hlsl_path"] = "semantic/post_fxaa.hlsl"
    with pytest.raises(ToolchainError, match="no vertex execution fixture"):
        select_fuzz_shader(manifest, "post_fxaa", vertex["selector"])
    vertex["semantic_execution"] = {"kind": "mesh_vertex"}
    assert select_fuzz_shader(manifest, "post_fxaa", vertex["selector"]) == (None, vertex)
    assert select_fuzz_shader(manifest, "post_fxaa", None) == (vertex, pixel)


def test_select_shader_pair_rejects_missing_semantic_pixel() -> None:
    manifest = manifest_with_fxaa()
    del manifest["shaders"][1]["semantic_hlsl_path"]

    with pytest.raises(ToolchainError, match="exactly one semantic pixel"):
        select_shader_pair(manifest, "post_fxaa")


def test_select_shader_pair_selects_pixel_permutation() -> None:
    manifest = manifest_with_fxaa()
    manifest["shaders"].append(
        {
            "source_name": "post_fxaa",
            "stage": "pixel",
            "selector": "SM_SHADER_SECOND_PIXEL",
            "semantic_hlsl_path": "semantic/post_fxaa.hlsl",
        }
    )

    _vertex, pixel = select_shader_pair(
        manifest, "post_fxaa", "SM_SHADER_SECOND_PIXEL"
    )

    assert pixel["selector"] == "SM_SHADER_SECOND_PIXEL"


@pytest.mark.parametrize(
    "harness", ["fullscreen_uv", "fullscreen_gui", "fullscreen_debug"]
)
def test_select_shader_pair_allows_synthesized_fullscreen_vertex(harness: str) -> None:
    manifest = manifest_with_fxaa()
    manifest["shaders"] = [manifest["shaders"][1]]
    manifest["shaders"][0]["semantic_execution"] = {
        "vertex_harness": harness
    }

    vertex, pixel = select_shader_pair(manifest, "post_fxaa")

    assert vertex is None
    assert pixel["selector"] == "SM_SHADER_PIXEL"


def test_select_compute_shader_finds_semantic_compute_variant() -> None:
    manifest = {
        "shaders": [
            {
                "source_name": "cmp_water_normal",
                "stage": "compute",
                "selector": "SM_SHADER_COMPUTE",
                "semantic_hlsl_path": "semantic/cmp_water_normal.hlsl",
            }
        ]
    }

    shader = select_compute_shader(manifest, "cmp_water_normal")

    assert shader["selector"] == "SM_SHADER_COMPUTE"


@pytest.mark.parametrize("signature", [
    "float2 uv : TEXCOORD0, float4 tint : TEXCOORD1",
    "float4 tint : TEXCOORD0, float2 uv : TEXCOORD1",
])
def test_gui_fixture_matches_both_tint_and_uv_orderings(signature: str) -> None:
    from shader_toolchain.gpu_fuzz import fullscreen_gui_vertex
    from shader_toolchain.reflect import check_stage_linkage
    from shader_toolchain.sbc import D3DCompiler

    compiler = D3DCompiler()
    pixel = compiler.compile(
        f"float4 ps(float4 p : SV_Position, {signature}) : SV_Target {{ return tint * uv.xyxy; }}",
        "ps", "ps_5_0",
    )
    check_stage_linkage(fullscreen_gui_vertex(compiler, pixel), pixel)


@pytest.mark.parametrize(("inputs", "lookup"), [
    ("float2 uv : UV0, float2 unscaled : UNSCALED_UV0", "uv + unscaled"),
    ("float2 uv : UV0, float2 unscaled : UNSCALED_UV0", "unscaled"),
    ("float2 unscaled : UNSCALED_UV0", "unscaled"),
    ("float2 uv : UV0", "uv"),
])
def test_fullscreen_vertex_supplies_the_physical_pair_read_by_the_pixel(inputs, lookup):
    from shader_toolchain.gpu_fuzz import fullscreen_uv_vertex
    from shader_toolchain.reflect import check_stage_linkage
    from shader_toolchain.sbc import D3DCompiler

    compiler = D3DCompiler()
    pixel = compiler.compile(
        f"float2 shade(float4 p : SV_Position, {inputs}) : SV_Target0 {{ return {lookup}; }}",
        "shade", "ps_5_0",
    )
    vertex = fullscreen_uv_vertex(compiler, pixel)
    check_stage_linkage(vertex, pixel)
    if "UNSCALED_UV0" in inputs and "uv : UV0" in inputs:
        separate = compiler.compile("""
            void test(out float4 p : SV_Position, out float4 uv : UV0,
                      out float4 unscaled : UNSCALED_UV0) { p = uv = unscaled = 1; }
        """, "test", "vs_5_0")
        with pytest.raises(ValueError, match="fixture does not supply"):
            check_stage_linkage(separate, pixel)
