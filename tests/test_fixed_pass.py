"""Exercise multi-entry and channel selection on standalone DXBC examples."""

import json
from collections import Counter
from pathlib import Path

from shader_toolchain.dxbc import parse
from shader_toolchain.hlsl import hlsl_token_sha256, resolve_local_includes
from shader_toolchain.materialize import materialize_semantic_variant
from shader_toolchain.proof.tokens import decode
from shader_toolchain.recipes import REGISTRY
from shader_toolchain.recipes.common import asset
from shader_toolchain.sbc import D3DCompiler


def _lift_and_export(root: Path, name: str, inputs: list[tuple[str, list[str], str]]):
    compiler = D3DCompiler()
    records = []
    blobs = []
    for i, (entry, flags, source) in enumerate(inputs):
        records.append({
            "source_name": name, "stage": "pixel", "entry_point": entry,
            "selector": f"SM_SHADER_{i:016X}", "defines": ["PIXEL_SHADER", *flags],
            "bundle_index": i,
        })
        blobs.append(compiler.compile(source, entry, "ps_5_0"))
    assert REGISTRY[name](root, records, blobs, compiler)
    shared = (root / "semantic" / f"{name}.hlsl").read_text()
    assert "// SM_SHARED_MODULE 1" in shared and "SM_SHADER_" not in shared
    assert all(record["semantic_module_kind"] == "shared" for record in records)
    (root / "manifest.json").write_text(json.dumps({"shaders": records}))
    for record in records:
        output = root / (record["selector"] + ".hlsl")
        result = materialize_semantic_variant(
            root, name, output, selector=record["selector"], split_bindings=True,
        )
        body = output.read_text()
        expanded = resolve_local_includes(body, output, root)
        assert hlsl_token_sha256(expanded) == record["semantic_hlsl_token_sha256"]
        assert compiler.compile_variant(expanded, record)
        assert "SM_ENTRY_POINTS" not in body
        yield body, Path(result["bindings"]).read_text(), record["semantic_execution"]


def test_identical_flags_kept_distinct_by_their_entry_points(tmp_path: Path) -> None:
    source = asset("post_dof_pixel.hlsl")
    for include in ("projection_abi.hlsl", "luminance.hlsl"):
        source = source.replace(f'#include "include/{include}"', asset(include))
    entries = ["mainHorizontalPS", "mainVerticalPS"]
    exports = _lift_and_export(tmp_path, "post_dof", [(entry, [], source) for entry in entries])
    for i, (body, bindings, draw) in enumerate(exports):
        assert entries[i] in body and entries[1 - i] not in body
        assert "float Luminance(" in body
        assert "cbuffer CB_PROJECTION" in bindings
        assert draw["texture_slots"] == [0, 1]


def test_downsample_and_two_blur_axes_share_one_texture_and_use_distinct_samplers(tmp_path):
    source = asset("post_downsample_pixel.hlsl")
    for include in ("projection_abi.hlsl", "gaussian_blur.hlsl"):
        source = source.replace(f'#include "include/{include}"', asset(include))
    entries = ("mainDownsamplePS", "mainHorizontalPS", "mainVerticalPS")
    exports = _lift_and_export(tmp_path, "post_downsample", [(e, [], source) for e in entries])
    for entry, (body, bindings, draw) in zip(entries, exports, strict=True):
        linear = entry == "mainDownsamplePS"
        assert all((name in body) == (name == entry) for name in entries)
        assert ("GaussianBlur(" in body) == (not linear)
        assert ("LinearClampClamp" in bindings) == linear
        assert ("PointClampClamp" in bindings) != linear
        assert bindings.count("Texture2D<float4> tColor0 : register(t0);") == 1
        assert [s["slot"] for s in draw["samplers"]] == [6 if linear else 1]
    shared = (tmp_path / "semantic/post_downsample.hlsl").read_text()
    assert shared.count("gaussian_blur.hlsl") == 1
    assert shared.count("register(t0)") == 1


def test_reflection_probe_spiral_folds_to_constant_taps_in_all_four_layouts(tmp_path):
    source = asset("gen_reflection_probe_pixel.hlsl")
    for include in ("luminance", "material_ground_normal", "probe_frame", "probe_uv"):
        source = source.replace(f'#include "include/{include}.hlsl"', asset(include + ".hlsl"))
    variants = []
    compiler = D3DCompiler()
    for flags in ([], ["PS_ARRAY"], ["PS_OCTAHEDRAL"], ["PS_OCTAHEDRAL", "PS_ARRAY"]):
        program = "".join(f"#define {flag} 1\n" for flag in flags) + source
        variants.append(("mainPS", flags, program))
        ops = decode(parse(compiler.compile(program, "mainPS", "ps_5_0"))).body
        point, linear = ("s2", "s11") if "PS_OCTAHEDRAL" in flags else ("s1", "s6")
        assert [op.args[3].slot for op in ops if op.name == "sample_l"] == [point] + [linear] * 32
        # The only trigonometric operation left at runtime is the cone angle.
        assert sum(op.name == "sincos" for op in ops) == 1
        assert all(op.name != "loop" for op in ops)

    for body, _, _ in _lift_and_export(tmp_path, "gen_reflection_probe", variants):
        assert "GOLDEN_ANGLE" in body
        assert "DecodeOctNormal(" in body
        assert "HemisphereDirection(" in body
        assert "float2 GOLDEN_ANGLE_DIRECTIONS[" not in body


def test_channel_copies_use_the_original_resource_width(tmp_path: Path) -> None:
    prefix = "SamplerState PointClampClamp : register(s1);\n"
    cases = [("PS_R", "float", "sampled.xxx"), ("PS_RG", "float2", "sampled, 1.0")]
    variants = []
    for flag, kind, output in cases:
        variants.append(("mainPS", [flag], prefix + f"""
Texture2D<{kind}> tex : register(t0);
float4 mainPS(float4 p : SV_Position0, float2 uv : UV0) : SV_Target0 {{
    {kind} sampled = tex.SampleLevel(PointClampClamp, uv, 0);
    return float4({output}, 1.0);
}}
"""))
    for i, (body, bindings, draw) in enumerate(_lift_and_export(tmp_path, "copy_rgba", variants)):
        assert "PS_TO_BACKBUFFER" not in body
        assert f"Texture2D<{cases[i][1]}>" in bindings
        assert draw["constant_buffers"] == []
        assert draw["samplers"] == [{"slot": 1, "filter": "point", "comparison": False}]


def test_depth_filters_share_a_kernel_but_keep_their_sample_footprints(tmp_path: Path) -> None:
    compiler = D3DCompiler()
    common = asset("depth_filter.hlsl")
    projection = asset("projection_abi.hlsl")
    volume = asset("volumetric_blur.hlsl")
    for name, count, mip in (
        ("bloom_upres_depth", 9, 0x3F800000),  # center, four corners and four axial taps at mip 1
        ("blur_vol_a", 5, 0x40000000),  # center and four corners at mip 2
        ("blur_vol_b", 5, 0x40000000),
    ):
        source = asset(name + "_pixel.hlsl")
        source = source.replace('#include "include/volumetric_blur.hlsl"', volume)
        for prefix in ("include/", ""):
            source = source.replace(f'#include "{prefix}depth_filter.hlsl"', common)
        source = source.replace('#include "projection_abi.hlsl"', projection)
        (body, bindings, draw), = _lift_and_export(tmp_path / name, name, [("mainPS", [], source)])
        assert body.count("float4 DepthWeights(") == 1
        assert body.count("float3 WeightedColor(") == 1
        assert ("AxialOffsets(" in body) == (count == 9)
        assert bindings.count("register(t1)") == 1
        assert [s["slot"] for s in draw["samplers"]] == [1, 6]

        # Check the emitted operations, including the exact mip words and
        # which sampler is used for each texture.
        ops = decode(parse(compiler.compile(source, "mainPS", "ps_5_0"))).body
        assert all(op.name != "loop" for op in ops)
        taps = Counter(
            (op.args[2].slot, op.args[3].slot, op.args[4].bits)
            for op in ops if op.name == "sample_l"
        )
        assert taps == {("t0", "s6", (0,)): count, ("t1", "s1", (mip,)): count}
