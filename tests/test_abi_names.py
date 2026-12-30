from shader_toolchain.recipes.abi_names import ReflectedNames, natural_layout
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
    assert "Item items[2];" in recovered and "Scene scene;" in recovered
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
    assert names.buffer(data) == data.replace(" : packoffset(c0)", "")
    for name in ("First", "Second"):
        names.collect(f"// cbuffer P\n// {{\n//   struct {name}\n//   {{\n//   }} x;\n// }}\n")
    assert names.buffer(data) == data.replace(" : packoffset(c0)", "")


def test_implicit_material_slots_still_recover_types_and_layout(tmp_path):
    names = ReflectedNames(records={("P", "x"): "Surface"})
    header = "cbuffer P\n{\n  struct { float4 a; } x : packoffset(c0);\n}"
    recovered = share_binding_layouts(tmp_path, header, names)
    assert "struct Surface" in recovered and "Surface x;" in recovered
    assert "register(" not in recovered and "packoffset" not in recovered


def test_distinguish_implicit_and_explicit_b0_even_when_the_slot_never_changes():
    compiler = D3DCompiler()
    declared = "cbuffer P : register(b0) { float gain; }"
    automatic = "cbuffer P { float gain; }"
    body = "float main(): SV_Target { return gain; }"
    a, b = [compiler.compile(source + body, "main", "ps_5_0") for source in (automatic, declared)]
    assert a != b
    records = [{"bundle_index": 0}, {"bundle_index": 1}]
    assert ReflectedNames.read(records[:1], [a], compiler).buffer(declared) == automatic
    assert ReflectedNames.read(records[:1], [b], compiler).buffer(declared) == declared
    assert ReflectedNames.read(records, [a, b], compiler).buffer(declared) == declared


def test_restore_automatic_packing_only_after_an_exact_fxc_probe():
    fields = "float4 a : packoffset(c0); float scale : packoffset(c1);"
    source = "cbuffer P : register(b3) { " + fields + " }"
    assert natural_layout(source) == "cbuffer P : register(b3) { float4 a; float scale; }"
    # Even though the probe reads only a, the RDEF check must catch the
    # different location of the following field.
    sparse = source.replace("c1", "c4.y")
    assert natural_layout(sparse) == sparse
    incomplete = "cbuffer P { Unknown fields[3] : packoffset(c0); }"
    assert natural_layout(incomplete) == incomplete


def test_automatic_packing_recovers_the_order_of_literal_products():
    c = D3DCompiler()
    cb = "cbuffer P : register(b12) {float strength : packoffset(c0);}"
    expr = "float main(): SV_Target { return 127.1 * strength; }"
    original = c.compile(cb.replace(" : packoffset(c0)", "") + expr, "main", "ps_5_0", release=True)
    assert c.compile(natural_layout(cb) + expr, "main", "ps_5_0", release=True) == original
