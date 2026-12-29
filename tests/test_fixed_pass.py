"""Exercise multi-entry and channel selection on standalone DXBC examples."""

import json
from pathlib import Path

from shader_toolchain.hlsl import hlsl_token_sha256, resolve_local_includes
from shader_toolchain.materialize import materialize_semantic_variant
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
    for include in ("post_fxaa_abi.hlsl", "luminance.hlsl"):
        source = source.replace(f'#include "include/{include}"', asset(include))
    entries = ["mainHorizontalPS", "mainVerticalPS"]
    exports = _lift_and_export(tmp_path, "post_dof", [(entry, [], source) for entry in entries])
    for i, (body, bindings, draw) in enumerate(exports):
        assert entries[i] in body and entries[1 - i] not in body
        assert "float Luminance(" in body
        assert "cbuffer CB_PROJECTION" in bindings
        assert draw["texture_slots"] == [0, 1]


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
