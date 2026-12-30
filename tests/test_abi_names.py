from shader_toolchain.recipes.abi_names import ReflectedNames
from shader_toolchain.recipes.material_bindings import share_binding_layouts
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.slice_hlsl import slice_entry_point


def test_recover_nested_cbuffer_and_sampler_spelling_with_identical_dxbc(tmp_path):
    c = D3DCompiler()
    original = """
struct Item { float4 color; };
struct Scene { Item items[2]; };
cbuffer Params : register(b1) { Scene scene : packoffset(c0); }
SamplerState linearClamp : register(s1);
Texture2D<float4> image : register(t0);
float4 main(float2 uv:TEXCOORD0): SV_Target {
    return scene.items[1].color * image.Sample(linearClamp, uv);
}
"""
    code = c.compile(original, "main", "ps_5_0")
    names = ReflectedNames.read([{"bundle_index": 0}], [code], c)
    recovered = share_binding_layouts(tmp_path, """\
cbuffer Params : register(b1)
{
    struct
    {
        struct
        {
            float4 color;
        } items[2];
    } scene : packoffset(c0);
}
SamplerState linearClamp_s : register(s1);
Texture2D<float4> image : register(t0);
""", names)
    assert recovered.index("struct Item") < recovered.index("struct Scene") < recovered.index("cbuffer")
    assert "Item items[2];" in recovered and "Scene scene : packoffset(c0);" in recovered
    assert "linearClamp_s" not in recovered
    assert names.sampler("linearClamp_s", 4) == "linearClamp_s"
    source = (
        "// SM_ENTRY_POINTS main\n// SM_BINDINGS_BEGIN\n" + recovered
        + "SamplerState unused : register(s2);\n// SM_BINDINGS_END\n"
        + "float4 main" + original.split("float4 main", 1)[1]
    )
    selected = slice_entry_point(source)
    assert "unused" not in selected
    assert c.compile(selected, "main", "ps_5_0") == code


def test_missing_or_ambiguous_names_leave_anonymous_types_intact():
    names = ReflectedNames()
    data = "cbuffer P\n{\n  struct { float4 a; } x : packoffset(c0);\n}"
    assert names.buffer(data) == data
    for name in ("First", "Second"):
        names.collect(f"// cbuffer P\n// {{\n//   struct {name}\n//   {{\n//   }} x;\n// }}\n")
    assert names.buffer(data) == data
