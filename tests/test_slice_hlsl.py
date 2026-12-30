import pytest

from shader_toolchain.hlsl import hlsl_token_sha256, load_semantic_records, semantic_module_variants
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.slice_hlsl import slice_entry_point


MODULE = """\
// SM_SHARED_MODULE 1
// SM_FEATURE_MODULE 1
// SM_ENTRY_POINTS mainVS shade
// SM_BINDINGS_BEGIN
cbuffer Tile : register(b5)
{
    struct {
        float4 color;
        struct { float4 value; } nested;
    } tiles[2] : packoffset(c0);
    float4 unused : packoffset(c4);
}
cbuffer Frame : register(b6) { float4 time : packoffset(c0); }
SamplerState linearSampler : register(s2);
Texture2D<float4> paint : register(t0);
// SM_BINDINGS_END
static const float2 coords[2] = { float2(0, 0), float2(1, 1) };
struct Varyings { float4 position : SV_Position; };
float4 Tint(int index) { return tiles[index].color; }
float4 Tint(float blend) { return lerp(Tint(0), Tint(1), blend); }
// Retain this comment with the lookup. Ignore the words time, unused and braces }.
float4 Lookup(float2 uv)
{
    if (uv.x > 0) { uv *= 0.5; }
    return paint.Sample(linearSampler, uv) * Tint(uv.y);
}
#if VERTEX_SHADER
Varyings mainVS(float4 pos : POSITION)
{
    Varyings v;
    v.position = pos + time;
    return v;
}
#else
float4 shade(Varyings v) : SV_Target0 { return Lookup(coords[1]); }
#endif
"""
DEFINITIONS = {"vs": ["VERTEX_SHADER"], "ps": ["PIXEL_SHADER"]}


def test_follow_functions_types_overloads_and_arrays_after_selecting_a_stage() -> None:
    variants = semantic_module_variants(MODULE, DEFINITIONS)
    vs, ps = variants["vs"], variants["ps"]
    assert "struct Varyings" in vs and "struct Varyings" in ps
    assert "Frame" in vs and "Frame" not in ps
    assert "lookup" in ps and "lookup" not in vs
    for declaration in ("Texture2D", "SamplerState", "cbuffer Tile", "coords", "Lookup", "Tint"):
        assert declaration not in vs and declaration in ps
    assert ps.count("float4 Tint(") == 2
    assert "float4 unused : packoffset(c4);" in ps
    assert "struct { float4 value; } nested;" in ps
    compiler = D3DCompiler()
    assert compiler.compile(vs, "mainVS", "vs_5_0")
    assert compiler.compile(ps, "shade", "ps_5_0")


def test_changes_only_affect_the_permutations_reaching_the_edited_symbol() -> None:
    def changed(edit: str) -> set[str]:
        before = semantic_module_variants(MODULE, DEFINITIONS)
        after = semantic_module_variants(edit, DEFINITIONS)
        return {
            k for k in before if hlsl_token_sha256(before[k]) != hlsl_token_sha256(after[k])
        }

    assert changed(MODULE.replace("register(s2)", "register(s3)")) == {"ps"}
    assert changed(MODULE.replace("uv *= 0.5", "uv *= 0.25")) == {"ps"}
    assert changed(MODULE.replace("register(b6)", "register(b7)")) == {"vs"}
    assert changed(MODULE.replace("float4 position", "float3 position")) == {"ps", "vs"}


def test_manifest_entry_selects_a_call_graph_when_flags_are_identical(tmp_path):
    module = tmp_path / "filter.hlsl"
    records = [
        {"selector": name, "entry_point": name, "defines": ["PIXEL_SHADER"]}
        for name in ("left", "right")
    ]
    source = """\
// SM_SHARED_MODULE 1
// SM_FEATURE_MODULE 1
// SM_ENTRY_POINTS left right
// SM_BINDINGS_BEGIN
Texture2D<float4> image : register(t0);
// SM_BINDINGS_END
float Scale(float x) { return x * 2.0; }
float4 left() : SV_Target0 { return Scale(image.Load(int3(0, 0, 0)).x); }
float4 right() : SV_Target0 { return Scale(1.0); }
"""
    module.write_text(source)
    before = load_semantic_records(module, tmp_path, iter(records))
    for key, body in before.items():
        assert ("float4 left()" in body) == ("Texture2D" in body) == (key == "left")
        assert ("float4 right()" in body) == (key == "right")
        assert "float Scale(" in body
        assert load_semantic_records(module, tmp_path, records, selector=key) == {key: body}
        assert D3DCompiler().compile(body, key, "ps_5_0")
    module.write_text(source.replace("Scale(1.0)", "Scale(0.5)"))
    after = load_semantic_records(module, tmp_path, records)
    assert before["left"] == after["left"]
    assert before["right"] != after["right"]
    assert slice_entry_point(source, "unlisted") == source
    assert slice_entry_point(source) == source


def test_simple_type_aliases_retain_their_definition_and_underlying_type() -> None:
    source = MODULE.replace(
        "float4 Tint(int",
        "typedef float4 Paint;\ntypedef Paint Color;\ntypedef float Unused;\nColor Tint(int",
    )
    vs, ps = semantic_module_variants(source, DEFINITIONS).values()
    assert "typedef float4 Paint;" in ps and "typedef Paint Color;" in ps
    assert "Unused" not in ps and "typedef" not in vs
    assert D3DCompiler().compile(ps, "shade", "ps_5_0")


def test_static_constructor_keeps_its_dependencies_only_in_the_using_stage() -> None:
    source = MODULE.replace(
        "struct Varyings",
        "static const float2 edge = float2(max(coords[1].x, 0.5), 1.0);\nstruct Varyings",
    ).replace("Lookup(coords[1])", "Lookup(edge)")
    vs, ps = semantic_module_variants(source, DEFINITIONS).values()
    for symbol in ("edge", "coords"):
        assert symbol in ps and symbol not in vs
    assert D3DCompiler().compile(ps, "shade", "ps_5_0")


@pytest.mark.parametrize("extra", [
    "typedef float4 Paint[4];", "#define PAINT(a) (a)", "struct Missing { float a;",
    "static const int a = 1, b = 2;", "#include \"unknown.hlsl\"",
    "static const int2 a = int2(1, 2), b = int2(3, 4);",
    "static const int2 a = int2(1, 2;", "static const int a = x[0);",
    "/* comment */", "#if UNKNOWN\n#endif", "void mainVS() {}",
])
def test_unrecognized_or_ambiguous_source_survives_unchanged(extra: str) -> None:
    source = MODULE.partition("#if VERTEX_SHADER")[0] + "void shade() {}\n" + extra
    assert slice_entry_point(source) == source


def test_slicing_requires_opt_in_and_understood_layouts() -> None:
    source = MODULE.partition("#if VERTEX_SHADER")[0] + "void shade() {}\n"
    assert "cbuffer" not in slice_entry_point(source)
    for variant in (
        source.replace("// SM_ENTRY_POINTS", "// scope"),
        source.replace("shade()", "different()"),
        source.replace("tiles[2] : packoffset(c0);", "tiles[2];"),
        source.replace("// SM_BINDINGS_END", "// SM_BINDINGS_BEGIN"),
    ):
        assert slice_entry_point(variant) == variant


def test_compute_entry_keeps_the_whole_uav_record_and_live_group_storage():
    source = """\
// SM_ENTRY_POINTS mainCS
// SM_BINDINGS_BEGIN
struct Info { uint count; };
struct Particle { float3 pos; Info state; };
struct Unused { uint other; };
RWStructuredBuffer<Particle> particles : register(u0);
RWStructuredBuffer<Unused> extra : register(u1);
RWTexture2D<float2> velocities : register(u2);
// SM_BINDINGS_END
groupshared uint totals[2 * SIZE];
groupshared float stale[32];
static uint flags[2] = {0, 0};
void UnusedPass() { extra[0].other = 1; }
[numthreads(SIZE, 1, 1)]
void mainCS(uint3 id : SV_DispatchThreadID)
{
    uint i = id.x;
    totals[i] = particles[i].state.count;
    GroupMemoryBarrierWithGroupSync();
    flags[i & 1] = totals[i] + 1;
    velocities[id.xy] = float2(flags[i & 1], 0);
}
"""
    sliced = slice_entry_point(source)
    for symbol in ("struct Info", "struct Particle", "particles", "velocities", "totals", "flags"):
        assert symbol in sliced
    for symbol in ("Unused", "extra", "stale"):
        assert symbol not in sliced
    assert D3DCompiler().compile("#define SIZE 4\n" + sliced, "mainCS", "cs_5_0")
