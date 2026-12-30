from pathlib import Path

import pytest

from shader_toolchain.hlsl import hlsl_token_sha256, load_semantic_variants, render_shared_module
from shader_toolchain.recipes.material import apply_material_recipe, material_source
from shader_toolchain.sbc import D3DCompiler


def test_material_recipe_keeps_bindings_but_replaces_both_mechanical_bodies(tmp_path: Path) -> None:
    raw = tmp_path / "hlsl"
    raw.mkdir()
    vertex = "SM_SHADER_0000000000000001"
    pixel = "SM_SHADER_0000000000000002"
    (raw / "main_part.hlsl").write_text(f"""\
#if defined({vertex})
cbuffer CB_PROJECTION : register(b5)
{{
  float4x4 cb_xViewToProjection;
  float4x4 worldToView;
}}
cbuffer CB_PERFRAME : register(b12)
{{
  float3 cb_vShake;
}}
// 3Dmigoto declarations
void mainVS() {{ unusable(); }}
#elif defined({pixel})
// 3Dmigoto declarations
void commonPS() {{ unusable(); }}
#endif
""")
    definitions = {
        vertex: ["VERTEX_SHADER", "VS_FULL_TRANSFORM", "TRANSFER_COLOR"],
        pixel: ["PIXEL_SHADER", "PS_PERM_WIREFRAME"],
    }
    records = [
        dict(source_name="main_part", selector=key, defines=definitions[key],
             entry_point=entry, stage=stage, bundle_index=index)
        for index, (key, entry, stage) in enumerate(
            [(vertex, "mainVS", "vertex"), (pixel, "commonPS", "pixel")]
        )
    ]
    root = tmp_path / "semantic"
    module = root / "main_part.hlsl"
    source = material_source(tmp_path, "main_part", definitions)
    module.write_text(render_shared_module("main_part", source))
    assert "mainVS(PartVertex" in source and "commonPS(MaterialVaryings" in source
    assert "SM_SHADER_" not in source and "unusable" not in source
    variants = load_semantic_variants(module, root, definitions)
    compiler = D3DCompiler()
    blobs = []
    for record in records:
        body = variants[record["selector"]]
        assert "unusable" not in body and "#if" not in body
        assert ("float4x4 placement =" in body) == (record["stage"] == "vertex")
        assert ("commonPS(" in body) == (record["stage"] == "pixel")
        blobs.append(compiler.compile_variant(body, record))

    def apply():
        return apply_material_recipe(
            tmp_path, records, blobs, compiler, source_name="main_part",
        )

    assert apply() == {"name": "main_part", "shader_count": 2, "assembly_exact_count": 2}
    assert [r["semantic_execution"]["kind"] for r in records] == ["mesh_vertex", "mesh_pixel"]
    assert all(r["semantic_module_kind"] == "shared" for r in records)
    assert all(r["semantic_traced_outputs"] > 0 and not r["semantic_traced_loops"] for r in records)
    for record in records:
        assert record["semantic_hlsl_token_sha256"] == hlsl_token_sha256(variants[record["selector"]])

    # Editing a shared function changes only permutations that include it.
    helper = root / "include" / "material_paint.hlsl"
    helper.write_text(helper.read_text().replace("/ 255.0", "/ 128.0"))
    after = load_semantic_variants(module, root, definitions)
    assert after[pixel] == variants[pixel]
    assert after[vertex] != variants[vertex]
    with pytest.raises(RuntimeError, match="changed output traces: VERTEXCOLOR0"):
        apply()
    records[0]["entry_point"] = "unexpected"
    assert apply() is None
    assert "/ 128.0" in helper.read_text()
