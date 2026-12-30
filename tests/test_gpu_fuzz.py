import pytest

from shader_toolchain.gpu_fuzz import (
    fuzz_semantic_shader, select_compute_shader, select_fuzz_shader, select_shader_pair,
    structured_buffers_argument, texture_inputs,
)
from shader_toolchain.reconstruct import ToolchainError


def test_game_samplers_require_the_entire_requested_table():
    from shader_toolchain.game_samplers import expected_states, verify_samplers

    fixture = {"game_samplers": "trilinear", "sampler_states": expected_states("trilinear")}
    verify_samplers(fixture, "trilinear")
    for setting in (None, "bilinear", "16x"):
        with pytest.raises(ToolchainError, match="readback"):
            verify_samplers(fixture, setting)
    fixture["sampler_states"][12]["comparison"] = 4
    with pytest.raises(ToolchainError, match="readback"):
        verify_samplers(fixture, "trilinear")
    with pytest.raises(ToolchainError, match="readback"):
        verify_samplers({}, "trilinear")


@pytest.mark.parametrize("field", ["absolute_tolerance", "relative_tolerance", "ulp_tolerance"])
def test_bitwise_mode_rejects_numeric_tolerances(tmp_path, field):
    with pytest.raises(ToolchainError, match="zero numeric tolerances"):
        fuzz_semantic_shader(tmp_path, bitwise=True, **{field: 1})


def test_comparison_freezes_both_blobs_across_the_control_and_the_draw(tmp_path, monkeypatch):
    import hashlib
    from shader_toolchain import gpu_fuzz

    baseline = tmp_path / "input.dxbc"
    baseline.write_bytes(b"before")
    shader = {
        "source_name": "demo", "selector": "compute", "stage": "compute",
        "dxbc_path": baseline.name, "dxbc_sha256": hashlib.sha256(b"before").hexdigest(),
        "semantic_recipe": "compute",
    }
    calls = []

    def invoke(harness, vertex, original, candidate, **kwargs):
        assert vertex is None
        assert original != baseline
        calls.append((original.read_bytes(), candidate.read_bytes()))
        baseline.write_bytes(b"refresh")
        return {"passed": True}

    monkeypatch.setattr(gpu_fuzz, "invoke_harness", invoke)
    options = dict(cases=12, seed=3, harness=baseline, warp=True, bitwise=True, game_samplers=None)
    report = gpu_fuzz.compare_shader(tmp_path, None, shader, b"after", **options)
    assert calls == [(b"before", b"before"), (b"before", b"after")]
    assert report["baseline_dxbc_sha256"] == shader["dxbc_sha256"]
    assert report["candidate_dxbc_sha256"] == hashlib.sha256(b"after").hexdigest()
    with pytest.raises(ToolchainError, match="original DXBC changed"):
        gpu_fuzz.compare_shader(tmp_path, None, shader, b"after", **options)
    assert len(calls) == 2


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


def test_writable_buffers_keep_their_feedback_profiles() -> None:
    assert structured_buffers_argument([
        {"slot": 0, "elements": 8, "stride": 4, "profile": "hdr-feedback"},
        {"slot": 1, "elements": 1, "stride": 112, "profile": "hdr-setting"},
    ]) == "0:8:4:hdr-feedback,1:1:112:hdr-setting"
    assert structured_buffers_argument([]) == ""


def test_texture_inputs_support_independent_resolution_and_volume_mips() -> None:
    textures = texture_inputs({
        "texture_slots": [3, 5, 6], "texture_kinds": ["2d", "3d", "2darray"],
        "texture_mips": [4, 3, 1], "texture_sizes": [[12, 8], [2, 1], [3, 3]],
    }, 3, 3)
    assert [t.argument(3, 3) for t in textures] == [
        "3:2d:4:1:12x8", "5:3d:3:4:2x1", "6:2darray:1:6",
    ]


@pytest.mark.parametrize("layout", [
    {"texture_sizes": []}, {"texture_sizes": [[-1, 3]]}, {"texture_sizes": [[2, 4097]]},
    {"texture_sizes": [[2]]}, {"texture_sizes": [[2, 2]], "texture_mips": [3]},
    {"texture_sizes": [[2, 3]], "texture_kinds": ["cube"]},
])
def test_invalid_input_layouts_are_rejected_before_drawing(layout: dict) -> None:
    with pytest.raises(ToolchainError, match="texture"):
        texture_inputs(layout, 3, 3)
