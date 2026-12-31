import json
from functools import partial

import pytest

from shader_toolchain import build, reconstruct
from shader_toolchain.cli import build_parser
from shader_toolchain.declarations import recipe_declarations
from shader_toolchain.recipes.abi_names import ReflectedNames
from shader_toolchain.recipes.common import asset
from shader_toolchain.recipes.material_bindings import share_binding_layouts, stage_bindings
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import D3DCompiler


def test_reflected_declarations_reproduce_nested_types_and_sparse_offsets(tmp_path):
    header = """
struct Color { float3 tint; uint weight; };
struct Params { Color pairs[2]; float4 spare; };
cbuffer Scene : register(b5) {
    Params scene : packoffset(c0);
    row_major float3x3 warp : packoffset(c8);
    float gain : packoffset(c19.z);
}
Texture2DArray<float2> image : register(t2);
StructuredBuffer<uint> indices : register(t4);
SamplerState filtering : register(s1);
Texture2D<float> depth : register(t8);
SamplerComparisonState testDepth : register(s12);
"""
    body = """
float3 mainPS(float2 uv : UV0) : SV_Target {
    float2 color = image.Sample(filtering, float3(uv, 1));
    float visibility = depth.SampleCmp(testDepth, uv, 1);
    return mul(warp, scene.pairs[indices[0]].tint) * gain + float3(color, visibility);
}
"""
    compiler = D3DCompiler()
    code = compiler.compile(header + body, "mainPS", "ps_5_0", release=True)
    declarations = recipe_declarations(ShaderReflector(), code)
    assert "mainPS" not in declarations
    assert "row_major float3x3 warp : packoffset(c8)" in declarations
    assert "uint weight;" in declarations
    assert "float gain : packoffset(c19.z)" in declarations
    names = ReflectedNames.read([{"bundle_index": 0}], [code], compiler)
    merged = share_binding_layouts(tmp_path, stage_bindings([declarations]), names)
    assert "Color pairs[2];" in merged
    assert compiler.compile(merged + body, "mainPS", "ps_5_0", release=True) == code


def test_declarations_handle_uniform_parameters_and_compute_inputs():
    compiler = D3DCompiler()
    reflector = ShaderReflector()
    gui = compiler.compile(asset("gui_silhouette_pixel.hlsl"), "mainPS", "ps_5_0")
    declarations = recipe_declarations(reflector, gui)
    assert "SamplerState sampleSampler : register(s3);" in declarations
    assert "Texture2D<float4> sampleTexture : register(t0);" in declarations
    kernel = compiler.compile("""
        cbuffer Inputs : register(b3) { uint count; }
        RWStructuredBuffer<uint> result : register(u0);
        [numthreads(1,1,1)] void mainCS() { result[0] = count; }
    """, "mainCS", "cs_5_0")
    declarations = recipe_declarations(reflector, kernel)
    assert "cbuffer Inputs : register(b3)" in declarations
    assert "uint count" in declarations
    assert "result" not in declarations


def _cache(tmp_path, name):
    compiler = D3DCompiler()
    code = compiler.compile(asset("copy_depth_pixel.hlsl"), "mainPS", "ps_5_0", release=True)
    manifest = {
        "jobs": [{"job_key": "0x0000000000000020", "shader_index": 0}],
        "resource_ids": [],
        "shaders": [{
            "shader_key": "0x0000000000000010", "stage_value": 2, "resource_id_indices": [],
            "descriptor": f"{name}:mainPS  PIXEL_SHADER",
        }],
    }
    path = tmp_path / "input.sbc"
    path.write_bytes(build.serialize_cache(build.serialize_payload(manifest, compiler.compress([code]))))
    return path


def test_no_decompilers_keeps_the_normal_validation_and_build_paths(tmp_path, monkeypatch):
    args = build_parser().parse_args(["reconstruct", "input.sbc", "output", "--no-decompilers"])
    assert args.no_decompilers
    verify = partial(reconstruct.verify_output, expected_modules=1)
    monkeypatch.setattr(reconstruct, "verify_output", verify)
    monkeypatch.setattr(build, "verify_output", verify)
    monkeypatch.setattr(reconstruct, "_mechanical_sources", lambda *args: pytest.fail("ran decompiler"))
    cache = _cache(tmp_path, "copy_depth")
    corpus = tmp_path / "output"
    summary = reconstruct.reconstruct(cache, corpus, no_decompilers=True)
    assert summary["backends"] == {"reflection": 1}
    assert summary["lift_statuses"] == {"declarations-only": 1}
    raw = corpus / "hlsl/copy_depth.hlsl"
    assert "Texture2D<float4> tIn" in raw.read_text()
    assert ".Sample(" not in raw.read_text()
    assert ".Sample(" in (corpus / "semantic/copy_depth.hlsl").read_text()
    row = json.loads((corpus / "manifest.json").read_bytes())["shaders"][0]
    assert row["semantic_proof"]["status"] in {"dxbc-exact", "program-exact"}
    rebuilt = tmp_path / "rebuilt.sbc"
    report = build.build_cache(corpus, rebuilt, shared=corpus / "semantic", byte_exact=True)
    assert report["compiled_count"] == 1
    assert rebuilt.read_bytes() == cache.read_bytes()
    raw.write_text(raw.read_text().replace("tIn", "changed"))
    with pytest.raises(reconstruct.ToolchainError, match="only reflected declarations"):
        build.build_cache(corpus, tmp_path / "edited.sbc")


def test_no_decompilers_rejects_missing_recipes_and_conflicting_paths(tmp_path):
    cache = _cache(tmp_path, "unknown")
    corpus = tmp_path / "output"
    with pytest.raises(reconstruct.ToolchainError, match="--no-decompilers cannot"):
        reconstruct.reconstruct(cache, corpus, migoto=tmp_path, no_decompilers=True)
    with pytest.raises(reconstruct.ToolchainError, match="no readable recipe for unknown"):
        reconstruct.reconstruct(cache, corpus, no_decompilers=True)
    assert not corpus.exists()


def test_missing_vendor_header_has_submodule_command(tmp_path, monkeypatch):
    monkeypatch.setattr(reconstruct, "repository_root", lambda: tmp_path)
    with pytest.raises(reconstruct.ToolchainError, match=r"git submodule update .*third_party/SMAA"):
        reconstruct.reconstruct(_cache(tmp_path, "post_smaa"), tmp_path / "out", no_decompilers=True)


def test_module_names_are_stems_in_both_reconstruction_modes(tmp_path):
    cache = _cache(tmp_path, "../elsewhere")
    for no_decompilers in (False, True):
        with pytest.raises(reconstruct.ToolchainError, match="invalid shader module name"):
            reconstruct.reconstruct(cache, tmp_path / "out", no_decompilers=no_decompilers)
