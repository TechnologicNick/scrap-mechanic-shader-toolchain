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
