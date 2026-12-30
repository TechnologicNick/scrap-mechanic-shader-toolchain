"""Small integration checks for the optional D3D11 differential harness."""

import json
import subprocess
from pathlib import Path

import pytest

from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.recipes.common import asset

HARNESS = Path("build/gpu_diff/sm-gpu-diff.exe")
pytestmark = pytest.mark.skipif(not HARNESS.is_file(), reason="build the D3D11 harness first")


def run_pair(
    tmp_path: Path, stage: str, original: str, mutation: str, *args: str,
    width: int = 3, height: int = 3, cases: int = 7, expect_pass: bool = False,
) -> dict:
    assert mutation != original, "The mutation did not match the shader source"
    compiler = D3DCompiler()
    profile = {"vertex": "vs_5_0", "pixel": "ps_5_0", "compute": "cs_5_0"}[stage]
    left, right = tmp_path / "left.dxbc", tmp_path / "right.dxbc"
    left.write_bytes(compiler.compile(original, "main", profile))
    right.write_bytes(compiler.compile(mutation, "main", profile))
    process = subprocess.run(
        [
            HARNESS, "--stage", stage, "--baseline", left, "--candidate", right,
            "--width", str(width), "--height", str(height), "--cases", str(cases), "--warp", *args,
        ],
        capture_output=True, text=True, check=False,
    )
    assert process.returncode == (0 if expect_pass else 2), process.stderr or process.stdout
    report = json.loads(process.stdout)
    assert report["passed"] == expect_pass
    assert report["driver"] == "warp" and report["device_flags"] == 0
    if not expect_pass:
        assert report["replay"]["baseline_changed_values"] == 0
        assert report["replay"]["candidate_changed_values"] == 0
    return report


def triangle(tmp_path: Path) -> Path:
    vertex = tmp_path / "vertex.dxbc"
    vertex.write_bytes(D3DCompiler().compile("""
float4 main(uint id : SV_VertexID) : SV_Position {
    float2 pos = id == 0 ? float2(-1, -1) : id == 1 ? float2(3, -1) : float2(-1, 3);
    return float4(pos, 0.5, 1);
}
""", "main", "vs_5_0"))
    return vertex


@pytest.mark.parametrize("setting", ["bilinear", "trilinear", "2x", "4x", "8x", "16x"])
def test_game_sampler_table_matches_the_renderer(setting: str) -> None:
    from shader_toolchain.game_samplers import expected_states

    report = json.loads(subprocess.check_output(
        [HARNESS, "--device-info", "--warp", "--game-samplers", setting],
    ))
    assert report["game_samplers"] == setting
    assert report["sampler_states"] == expected_states(setting)


@pytest.mark.parametrize("sampler", ["11:point", "12:linear", "14:linear"])
def test_game_sampler_table_rejects_conflicting_bindings(sampler: str) -> None:
    result = subprocess.run(
        [HARNESS, "--device-info", "--warp", "--samplers", sampler, "--game-samplers", "trilinear"],
        text=True, capture_output=True,
    )
    assert result.returncode == 1
    assert "conflicts with game sampler" in result.stderr


@pytest.mark.parametrize("slot,filtering", [(12, "linear"), (13, "point")])
def test_game_shadow_sampling_compares_against_reverse_depth(tmp_path, slot, filtering):
    # The synthetic shadow texels are in [0,1). A reference of 1 passes
    # GREATER_EQUAL everywhere, including every tap of the linear sampler.
    shader = f"""
Texture2D<float> depth : register(t12);
SamplerComparisonState shadow : register(s{slot});
float4 main() : SV_Target {{
    return depth.SampleCmpLevelZero(shadow, float2(0.5, 0.5), 1.0);
}}
"""
    args = ("--vertex", str(triangle(tmp_path)), "--textures", "12:2d",
            "--fixture", "mesh-material", "--samplers", f"{slot}:{filtering}:comparison", "--bitwise")
    white = "float4 main() : SV_Target { return 1; }"
    run_pair(tmp_path, "pixel", shader, white, *args, cases=1)
    result = run_pair(tmp_path, "pixel", shader, white, *args,
                      "--game-samplers", "trilinear", cases=1, expect_pass=True)
    assert result["sampler_states"][slot]["comparison"] == 7


def test_replay_locates_the_last_single_channel_target(tmp_path: Path) -> None:
    vertex = triangle(tmp_path)
    shader = """
void main(out float4 color : SV_Target0, out float2 normal : SV_Target1, out float z : SV_Target2) {
    color = 0;
    normal = 0;
    z = 1;
}
"""
    result = run_pair(
        tmp_path, "pixel", shader, shader.replace("z = 1", "z = 2"),
        "--vertex", str(vertex), "--output-targets", "3", "--output-target-components", "4,2,1",
        "--failure-dir", str(tmp_path / "failure"),
    )
    assert result["failed_case"] == 0 and result["tested_cases"] == 1
    assert result["worst_output"] == "SV_Target2.x"
    assert result["worst_value_index"] == 54
    assert result["differing_pixels"] == result["replay"]["pair_differing_values"] == 9
    saved = json.loads((tmp_path / "failure/failure.json").read_text())
    assert saved["replay"] == result["replay"]


def test_replay_keeps_the_physical_index_of_a_sparse_target(tmp_path: Path) -> None:
    shader = "float2 main() : SV_Target1 { return float2(0, 1); }"
    result = run_pair(
        tmp_path, "pixel", shader, shader.replace("(0, 1)", "(0, 2)"),
        "--vertex", str(triangle(tmp_path)), "--output-targets", "2",
        "--output-target-components", "0,2",
    )
    assert result["worst_output"] == "SV_Target1.y"
    assert result["compared_values"] == 18
    assert result["worst_value_index"] == 1
    assert result["replay"]["pair_differing_values"] == 9


def test_paired_depth_draws_measure_discard_coverage(tmp_path: Path) -> None:
    shader = "void main(float4 p : SV_Position) { if (p.x < 1) discard; }"
    result = run_pair(
        tmp_path, "pixel", shader, shader.replace("< 1", "< 2"),
        "--vertex", str(triangle(tmp_path)), "--output", "depth",
    )
    assert result["worst_output"] == "SV_Depth"
    assert result["compared_values"] == 9
    assert result["replay"]["pair_differing_values"] == 3


def test_compute_restores_the_uav_before_each_dispatch(tmp_path: Path) -> None:
    shader = """
RWStructuredBuffer<float> data : register(u0);
[numthreads(1, 1, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    data[id.y * 3 + id.x] += 1;
}
"""
    result = run_pair(
        tmp_path, "compute", shader, shader.replace("+= 1", "+= 2"),
        "--output-components", "1", "--texture-outputs", "0",
        "--structured-outputs", "0:9:4", "--thread-group", "1,1,1",
    )
    assert result["compared_values"] == 9
    assert result["worst_baseline"] == 1
    assert result["worst_candidate"] == 2
    assert result["replay"]["pair_differing_values"] == 9


@pytest.mark.parametrize(("before", "after"), [(0, 0x80000000), (0x7FC00001, 0x7FC00002)])
def test_compute_preserves_integer_words_inside_mixed_records(
    tmp_path: Path, before: int, after: int,
) -> None:
    shader = """
struct Pair { float weight; uint mask; };
struct Entry { float2 uv; Pair pair[2]; };
RWTexture2D<float> depth : register(u0);
RWStructuredBuffer<Entry> records : register(u2);
[numthreads(1, 1, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    uint i = id.y * 3 + id.x;
    depth[id.xy] = 1;
    records[i].pair[1].weight = 0.5;
    records[i].pair[1].mask = MASK;
}
"""
    result = run_pair(
        tmp_path, "compute", shader.replace("MASK", f"{before}u"),
        shader.replace("MASK", f"{after}u").replace("0.5", "0.625"),
        "--output-components", "1", "--structured-outputs", "2:9:24",
        "--thread-group", "1,1,1", "--absolute-tolerance", "0.25",
    )
    assert result["worst_output"] == "u2.word5"
    assert result["worst_baseline_bits"] == before
    assert result["worst_candidate_bits"] == after
    assert result["worst_baseline"] == before
    assert result["worst_candidate"] == after
    assert result["max_absolute_error"] == after - before
    assert result["max_ulp_error"] == 2**21  # float weight, 0.5 -> 0.625
    assert result["differing_values"] == result["differing_pixels"] == 9
    assert result["replay"]["pair_differing_values"] == 18  # Strict replay includes weights.


def test_replay_keeps_packed_nan_payloads_bit_exact(tmp_path: Path) -> None:
    shader = """
void main(float3 p : POSITION, out float4 clip : SV_Position, out uint data : DATA) {
    clip = float4(p, 1);
    data = 0x7fc00001u;
}
"""
    result = run_pair(tmp_path, "vertex", shader, shader.replace("01u", "02u"))
    assert result["failed_semantic"].upper() == "DATA0.X"
    assert result["failed_case"] == 0
    assert result["replay"]["pair_differing_values"] == 7
    assert result["exact_values"] == 28
    assert result["differing_values"] == result["differing_vertices"] == 7
    assert result["worst_baseline_bits"] == result["worst_baseline"] == 0x7FC00001
    assert result["worst_candidate_bits"] == result["worst_candidate"] == 0x7FC00002
    assert result["nan_bit_differences"] == result["signed_zero_differences"] == 0


@pytest.mark.parametrize("stage", ["vertex", "pixel", "compute"])
@pytest.mark.parametrize(("a", "b", "counter"), [
    (0x00000000, 0x80000000, "signed_zero_differences"),
    (0x7FC00001, 0x7FC00002, "nan_bit_differences"),
])
def test_numeric_equality_and_bitwise_equality(
    tmp_path: Path, stage: str, a: int, b: int, counter: str,
) -> None:
    if stage == "vertex":
        shader = """
void main(float3 p : POSITION, out float4 clip : SV_Position, out float data : DATA) {
    clip = float4(p, 1);
    data = asfloat(WORD);
}
"""
        flags = []
    elif stage == "pixel":
        shader = "float main(float4 p : SV_Position) : SV_Target { return asfloat(WORD); }"
        flags = ["--vertex", str(triangle(tmp_path)), "--output-components", "1"]
    else:
        shader = """
RWStructuredBuffer<float> data : register(u0);
[numthreads(1, 1, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    data[id.y * 3 + id.x] = asfloat(WORD);
}
"""
        flags = ["--texture-outputs", "0", "--structured-outputs", "0:9:4",
                 "--output-components", "1", "--thread-group", "1,1,1"]
    # FXC folds a literal asfloat(0x80000000u) to +0. Produce the sign
    # dynamically so that the two shaders write opposite zeros on every lane.
    def variant(word: int) -> str:
        index = "id.x" if stage == "compute" else "p.x"
        value = f"{word >> 31}u << ({index} > 1000 ? 30u : 31u)" if a == 0 else f"{word}u"
        return shader.replace("WORD", value)

    args = (tmp_path, stage, variant(a), variant(b))
    normal = run_pair(*args, *flags, expect_pass=True)
    assert not normal["bitwise"]
    assert normal[counter] == normal["compared_values"] - normal["exact_values"]
    assert normal[counter] == (7 if stage == "vertex" else 7 * 9)

    failed = run_pair(*args, *flags, "--bitwise")
    assert failed["bitwise"]
    assert failed[counter] == failed["differing_values"] == (7 if stage == "vertex" else 9)
    assert failed["replay"]["pair_differing_values"] == failed[counter]
    assert {failed["worst_baseline_bits"], failed["worst_candidate_bits"]} == {a, b}


def test_fullscreen_vertex_ids_repeat_per_triangle_and_capture_the_tail(tmp_path: Path) -> None:
    shader = asset("fullscreen_triangle.hlsl") + """
void main(uint id : SV_VertexID, out float4 clip : SV_Position, out float2 uv : UV0) {
    clip = FullscreenPosition(id);
    uv = FullscreenUv(id);
}
"""
    # Only the last corner differs. Seven vertices cover two whole triangles
    # and the first corner of a third, all without an input buffer.
    result = run_pair(
        tmp_path, "vertex", shader, shader.replace("float2(0.0, -1.0)", "float2(0.0, 2.0)"),
    )
    assert result["failed_semantic"].upper() == "UV0.Y"
    assert result["failed_case"] == 2
    assert result["worst_value_index"] == 2 * result["components_per_vertex"] + 5
    assert result["differing_vertices"] == result["differing_values"] == 2
    assert result["replay"]["pair_differing_values"] == 2
    assert result["exact_values"] == 40


@pytest.mark.parametrize(("field", "splat"), [("height", "width"), ("y", "x")])
def test_depth_rect_exercises_both_axes(tmp_path: Path, field: str, splat: str) -> None:
    source = asset("fullscreen_triangle.hlsl") + """
void main(uint id : SV_VertexID, out float4 clip : SV_Position, out float2 uv : UV0) {
    clip = FullscreenPosition(id);
    uv = FullscreenUv(id);
}
"""
    vertex = tmp_path / "vertex.dxbc"
    vertex.write_bytes(D3DCompiler().compile(source, "main", "vs_5_0"))
    shader = asset("copy_depth_rect_to_color_pixel.hlsl").replace("mainPS(", "main(")
    result = run_pair(
        tmp_path, "pixel", shader, shader.replace(f"cb_rect.{field}", f"cb_rect.{splat}"),
        "--vertex", str(vertex), "--constant-buffers", "0:rect", "--output-components", "1",
        width=19, height=13, cases=24,
    )
    assert result["worst_output"] == "SV_Target0.x"


def test_mixed_resolutions_allocate_and_capture_the_whole_input(tmp_path: Path) -> None:
    shader = """
Texture2D<float4> data : register(t3);
float main() : SV_Target0 {
    uint w, h, levels;
    data.GetDimensions(2, w, h, levels);
    return w * 10 + h;
}
"""
    failure = tmp_path / "failure"
    result = run_pair(
        tmp_path, "pixel", shader, shader.replace("+ h;", "+ h + 1;"),
        "--textures", "3:2d:3:1:12x8,7:2darray:1:2:5x6,2:2d",
        "--vertex", str(triangle(tmp_path)), "--output-components", "1",
        "--failure-dir", str(failure),
    )
    assert result["texture_sizes"] == [[12, 8], [5, 6], [3, 3]]
    assert result["worst_baseline"] == 32 and result["worst_candidate"] == 33
    assert (failure / "input1.rgba32f").stat().st_size == 5 * 6 * 2 * 16
    saved = json.loads((failure / "failure.json").read_text())
    assert saved["texture_sizes"] == result["texture_sizes"]
