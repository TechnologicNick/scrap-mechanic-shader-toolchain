from pathlib import Path

import pytest

from shader_toolchain.features import specialize_features
from shader_toolchain.hlsl import (
    FEATURE_MARKER,
    hlsl_token_sha256,
    render_shared_module,
    resolve_local_includes,
)
from shader_toolchain.materialize import materialize_semantic_variant
from shader_toolchain.recipes.abi_names import ReflectedNames
from shader_toolchain.recipes.common import asset, ensure_recovered_cbuffer_include
from shader_toolchain.recipes.material_bindings import (
    material_bindings,
    share_binding_layouts,
    stage_bindings,
)
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler


def _buffer(name, slot):
    return f"""cbuffer {name} : register(b{slot})
{{
  struct
  {{
    float3 offset;
    float scale;
  }} {name}_params[32] : packoffset(c0);
}}
"""


def test_binding_order_is_derived_across_permutations() -> None:
    sources = [
        _buffer("B", 0) + _buffer("A", 1) + _buffer("Frame", 12),
        _buffer("C", 0) + _buffer("B", 1) + _buffer("Frame", 12),
    ]
    header = stage_bindings(sources)
    assert header == stage_bindings(reversed(sources))
    assert header.count("cbuffer B") == header.count("cbuffer Frame") == 1
    assert header.index("cbuffer C") < header.index("cbuffer B") < header.index("cbuffer A")
    assert "register(b0)" not in header and "register(b1)" not in header
    assert _buffer("Frame", 12).strip() in header
    assert "B_params[32] : packoffset(c0);" in header


def test_stable_material_slots_keep_their_gaps() -> None:
    sources = [_buffer("Chunk", 2), _buffer("Adjacency", 1) + _buffer("Chunk", 2)]
    header = stage_bindings(sources)
    assert _buffer("Chunk", 2).strip() in header
    assert _buffer("Adjacency", 1).strip() in header
    assert header == stage_bindings(reversed(sources))


def test_reflected_partial_orders_reproduce_fxc_constant_operands_and_rdef():
    compiler = D3DCompiler()
    a = "cbuffer Time : register(b12)\n{\n  float time;\n}\n"
    b = "cbuffer Scroll : register(b0)\n{\n  float2 speed;\n}\n"
    body = "float2 main() : SV_Target { return frac(speed * time); }"
    original = compiler.compile(a + b + body, "main", "ps_5_0", release=True)
    row = {"selector": "variant", "bundle_index": 0}
    names = ReflectedNames.read([row], [original], compiler)
    assert names.buffers["variant"] == ("Time", "Scroll")
    header = stage_bindings([b + a], layouts=[(names.buffers["variant"], [])])
    assert header.index("cbuffer Time") < header.index("cbuffer Scroll")
    assert compiler.compile(header + "\n" + body, "main", "ps_5_0", release=True) == original


def test_infer_camera_header_order_in_each_pass_without_a_selector():
    a, b = "CB_PROJECTION", "CB_PERFRAME"
    behind = "PS_PERM_TRANSPARANT_BEHIND"
    sources = [_buffer(a, 5) + _buffer(b, 12), _buffer(b, 12) + _buffer("Extra", 10)]
    layouts = [((a, b), [behind]), ((b, a), []), ((b, "Extra"), [])]
    header = stage_bindings(sources, layouts=layouts)
    assert header == stage_bindings(reversed(sources), layouts=list(reversed(layouts)))
    assert "SM_SHADER_" not in header
    front, back = specialize_features(header, {"a": [], "b": [behind]}).values()
    assert front.index(b) < front.index(a) < front.index("Extra")
    assert back.index(a) < back.index(b) < back.index("Extra")
    for variant in (front, back):
        assert variant.count("cbuffer " + a) == variant.count("cbuffer " + b) == 1


def test_recover_declarations_only_and_choose_the_right_cutoff_dimension() -> None:
    definitions = {
        "SM_SHADER_0000000000000001": ["PIXEL_SHADER", "PS_DISSOLVE_UV1"],
        "SM_SHADER_0000000000000002": ["PIXEL_SHADER", "PS_DISSOLVE_3D"],
        "SM_SHADER_0000000000000003": ["VERTEX_SHADER"],
    }
    header = material_bindings("""\
#if defined(SM_SHADER_0000000000000001)
Texture2D<float> tCutoff : register(t5);
// 3Dmigoto declarations
void commonPS() { discard; }
#elif defined(SM_SHADER_0000000000000002)
Texture3D<float> tCutoff : register(t5);
#elif defined(SM_SHADER_0000000000000003)
cbuffer Frame : register(b12)
{
  float time;
}
#endif
""", definitions)
    assert "SM_SHADER_" not in header
    assert "commonPS" not in header
    flat, volume, vertex = specialize_features(header, definitions).values()
    assert "Texture2D" in flat and "Texture3D" not in flat
    assert "Texture3D" in volume and "Texture2D" not in volume
    assert "Frame" in vertex and "Texture" not in vertex and "Frame" not in volume


def test_denoise_channel_count_selects_a_matching_texture_element_type() -> None:
    declarations = [
        f"Texture2D<float{n if n > 1 else ''}> tSSS : register(t4);" for n in range(1, 5)
    ]
    definitions = {str(n): [f"PS_SSS_COUNT={n}"] for n in range(1, 5)}
    slices = specialize_features(stage_bindings(declarations), definitions)
    assert [v.strip() for v in slices.values()] == declarations
    other_pass = "Texture2D<float4> tSSS : register(t11);"
    assert stage_bindings([other_pass]) == other_pass


def test_layout_collisions_are_not_silently_discarded() -> None:
    with pytest.raises(ValueError, match="alternative declaration"):
        stage_bindings([_buffer("A", 0), _buffer("A", 0).replace("float3", "float4")])


def test_nested_shared_layouts_preserve_guards_order_and_other_slots(tmp_path: Path) -> None:
    root = tmp_path / "semantic"
    projection = asset("projection_abi.hlsl").partition("\n")[2]
    original = (
        "#if VERTEX_SHADER\n" + projection + _buffer("Cluster", 0)
        + "#elif PIXEL_SHADER\n" + _buffer("Local", 0) + projection + _buffer("Cluster", 6)
        + "Texture2D<float4> tIndirect_Ao : register(t0);\n#endif\n"
    )
    header = share_binding_layouts(tmp_path, original)
    assert header.count('#include "projection_abi.hlsl"') == 2
    assert 'cbuffer Cluster : register(b0)' in header
    assert '#include "cluster_abi.hlsl"' in header
    assert "cbuffer Local" in header and "tIndirect_Ao" in header
    expanded = resolve_local_includes(header, root / "include/pass.hlsl", root)
    assert hlsl_token_sha256(expanded) == hlsl_token_sha256(original)
    assert (root / "include/projection_abi.hlsl").read_text() == asset("projection_abi.hlsl")


def test_fixed_and_feature_passes_have_to_agree_on_the_buffer(tmp_path: Path) -> None:
    raw = tmp_path / "hlsl/frame.hlsl"
    raw.parent.mkdir()
    frame = _buffer("CB_PERFRAME", 12)
    raw.write_text(_buffer("CB_PERFRAME_EXTRA", 12) + frame)
    ensure_recovered_cbuffer_include(tmp_path, "frame", "CB_PERFRAME", "perframe_abi.hlsl")
    assert share_binding_layouts(tmp_path, frame).strip() == '#include "perframe_abi.hlsl"'
    changed = frame.replace("float3 offset", "float2 offset")
    with pytest.raises(RuntimeError, match="conflicting.*perframe_abi"):
        share_binding_layouts(tmp_path, changed)
    raw.write_text(changed)
    with pytest.raises(RuntimeError, match="conflicting.*perframe_abi"):
        ensure_recovered_cbuffer_include(tmp_path, "frame", "CB_PERFRAME", "perframe_abi.hlsl")
    assert frame in (tmp_path / "semantic/include/perframe_abi.hlsl").read_text()


def test_cluster_layout_shared_across_three_slots_only_with_matching_reflection(tmp_path):
    source = asset("cluster_abi.hlsl")
    graphics, compute, feedback = specialize_features(source, {
        "p": ["PIXEL_SHADER"], "c": ["COMPUTE_SHADER"],
        "f": ["COMPUTE_SHADER", "SHADOW_FEEDBACK"],
    }).values()
    assert graphics.replace("b6", "b0") == compute
    assert graphics.replace("b6", "b1") == feedback
    fields = graphics.split("{", 1)[1].split("};", 1)[0]
    anonymous = (
        "cbuffer Cluster : register(b6)\n{\n"
        "    struct {" + fields + "    } cb_cluster : packoffset(c0);\n}"
    )
    names = ReflectedNames(records={("Cluster", "cb_cluster"): "ClusterInfo"})
    assert share_binding_layouts(tmp_path, anonymous, names).strip() == '#include "cluster_abi.hlsl"'
    other = anonymous.replace("uVoxelCount", "otherCount")
    assert "otherCount" in share_binding_layouts(tmp_path, other, names)


def test_shorter_projection_layout_stays_local_regardless_of_recipe_order(tmp_path):
    local = _buffer("CB_PROJECTION", 5)
    assert share_binding_layouts(tmp_path, local) == local
    full = asset("projection_abi.hlsl").partition("\n")[2]
    assert share_binding_layouts(tmp_path, full).strip() == '#include "projection_abi.hlsl"'
    assert share_binding_layouts(tmp_path, local) == local
    assert (tmp_path / "semantic/include/projection_abi.hlsl").read_text() == asset("projection_abi.hlsl")


def test_separate_materialization_is_token_equivalent_and_never_overwrites(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    semantic = corpus / "semantic"
    semantic.mkdir(parents=True)
    (corpus / "manifest.json").write_text("""\
{"shaders": [{"source_name": "demo", "stage": "pixel", "entry_point": "shade",
  "selector": "SM_SHADER_0000000000000001", "defines": ["PIXEL_SHADER"],
  "semantic_hlsl_path": "semantic/demo.hlsl"}]}""")
    (semantic / "demo.hlsl").write_text(render_shared_module("demo", FEATURE_MARKER + """
// SM_BINDINGS_BEGIN
#if PIXEL_SHADER
Texture2D<float4> paint : register(t0);
#endif
// SM_BINDINGS_END
float4 shade() : SV_Target0 { return paint.Load(int3(0, 0, 0)); }
"""))
    whole = tmp_path / "whole.hlsl"
    split = tmp_path / "split.hlsl"
    header = tmp_path / "split.bindings.hlsl"
    materialize_semantic_variant(corpus, "demo", whole)
    header.write_text("user change")
    with pytest.raises(ToolchainError, match="already exists"):
        materialize_semantic_variant(corpus, "demo", split, split_bindings=True)
    assert not split.exists() and header.read_text() == "user change"
    header.unlink()
    info = materialize_semantic_variant(corpus, "demo", split, split_bindings=True)
    assert info["bindings"] == str(header)
    assert "Texture2D" in header.read_text() and "shade(" not in header.read_text()
    assert '#include "split.bindings.hlsl"' in split.read_text()
    flattened = resolve_local_includes(split.read_text(), split, tmp_path)
    assert hlsl_token_sha256(flattened) == hlsl_token_sha256(whole.read_text())
