"""Lock the shared material layout to the byte read by all three lighting passes."""

import pytest

from shader_toolchain.proof.solver import verify_bytecodes
from shader_toolchain.recipes.common import asset
from shader_toolchain.sbc import D3DCompiler


def _check(reference: str, shared: str) -> None:
    compiler = D3DCompiler()
    before = compiler.compile(reference, "main", "ps_5_0", release=True)
    after = compiler.compile(asset("material_tags.hlsl") + shared, "main", "ps_5_0", release=True)
    record = verify_bytecodes(before, after, ordered_only=True).record
    assert record["status"] in {"proved", "program-exact", "dxbc-exact"}, record


def test_dynamic_material_layout_matches_the_independent_read_and_write_expressions() -> None:
    header = """
uint4 main(nointerpolation uint2 fields : TEXCOORD0, float4 encoded : TEXCOORD1,
           out uint4 quad : SV_Target1) : SV_Target0 {
"""
    reference = """
    quad = uint4(encoded * 255.0 + 0.5);
    float alpha = float(((fields.y & 31u) << 3) | (fields.x & 7u)) / 255.0;
    uint tag = uint(encoded.x * 255.0 + 0.5);
    return uint4(asuint(alpha), tag, tag & 7u, (tag >> 3) & 31u);
}
"""
    shared = """
    quad = DecodeMaterialQuad(encoded);
    float alpha = EncodeMaterialTag(fields.x, fields.y);
    uint tag = DecodeMaterialTag(encoded.x);
    return uint4(asuint(alpha), tag, MaterialModel(tag), MaterialProfileIndex(tag));
}
"""
    _check(header + reference, header + shared)


@pytest.mark.parametrize("model, name", list(enumerate((
    "DEFAULT", "FOLIAGE", "CLUTTER", "SKIN", "HAIR", "TRANSLUCENT", "METAL", "VOXEL_TERRAIN",
))))
def test_all_256_tags_survive_fxc_constant_folding(model: int, name: str) -> None:
    # Each shader writes one model at all 32 profile indices to eight uint4 targets.
    outputs = ", ".join(f"out uint4 t{i} : SV_Target{i}" for i in range(8))
    header = f"void main({outputs}) {{\n"
    reference = shared = header
    for target in range(8):
        profiles = range(4 * target, 4 * target + 4)
        expected = ", ".join(str(profile * 8 + model) for profile in profiles)
        actual = ", ".join(
            f"DecodeMaterialTag(EncodeMaterialTag(MODEL_{name}, {profile}u))"
            for profile in profiles
        )
        reference += f"t{target} = uint4({expected});\n"
        shared += f"t{target} = uint4({actual});\n"
    _check(reference + "}", shared + "}")


def test_reflection_prepass_markers_keep_their_normalized_thresholds() -> None:
    _check(
        "float2 main() : SV_Target { return float2(240.0 / 255.0, 248.0 / 255.0); }",
        "float2 main() : SV_Target { return float2(WATER_REFLECTION_TAG, SURFACE_REFLECTION_TAG); }",
    )
