import pytest

from shader_toolchain.build import _pack, serialize_cache, serialize_payload
from shader_toolchain.cache_artifacts import CacheImage, verify_packing
from shader_toolchain.compare import compare_caches
from shader_toolchain.dxbc import parse
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler


@pytest.fixture
def literals():
    compiler = D3DCompiler()
    return [compiler.compile(
        f"float4 ps() : SV_Target {{ return asfloat({bits}u); }}", "ps", "ps_5_0",
    ) for bits in (0x3f800000, 0x3f800001)]


def test_packing_cannot_hide_a_single_bit_behind_rounded_assembly(literals):
    a, b = literals
    with pytest.raises(ToolchainError, match="packing changed DXBC chunks SHEX"):
        verify_packing("shader", a, b)


def test_packing_permits_only_empty_legacy_signatures_on_minimum_precision_compute():
    compiler = D3DCompiler()
    cs = compiler.compile(
        "RWBuffer<float> data; [numthreads(1,1,1)] void main(uint n : SV_GroupIndex) {"
        " min16float a = (min16float)data[n]; data[n] = a*a; }", "main", "cs_5_0",
    )
    extracted, = compiler.extract(compiler.compress([cs]), 1)
    report = verify_packing("shader", cs, extracted)
    assert not report["packed_exact"]
    assert report["packed_added_signatures"] == ["ISGN", "OSGN"]
    for tag in parse(extracted).chunks:
        altered = bytearray(extracted)
        altered[parse(extracted).offsets[tag] + (8 if tag == "SHEX" else 0)] ^= 1
        with pytest.raises(ToolchainError, match="packing changed DXBC chunks"):
            verify_packing("shader", cs, bytes(altered))
    with pytest.raises(ToolchainError, match="packing changed DXBC chunks"):
        verify_packing("shader", extracted, cs)


def test_packing_uses_bundle_indices_and_recovers_both_container_orders(tmp_path, literals):
    c = D3DCompiler()
    rows = [{
        "shader_key": f"0x{i + 10:016x}", "bundle_index": 1 - i, "stage_value": 2,
        "descriptor": "demo:ps  PIXEL_SHADER", "resource_id_indices": [],
    } for i in range(2)]
    manifest = {"jobs": [], "resource_ids": [], "shaders": rows}
    reference = tmp_path / "reference.sbc"
    permuted = tmp_path / "permuted.sbc"
    reversed_layout = c.extract(c.compress(literals), 2)
    for targets in (literals, reversed_layout):
        bundle, passes = _pack(c, rows, literals, [tuple(parse(x).chunks) for x in targets])
        assert passes in (1, 2)
        permuted.write_bytes(serialize_cache(serialize_payload(manifest, bundle)))
        image = CacheImage.read(permuted, c)
        assert [image.shader(row) for row in rows] == targets
        assert not image.differences(manifest, 1)
        assert image.differences(manifest, 2) == ["shader_cache_version"]
    ordered = [{**row, "bundle_index": i} for i, row in enumerate(rows)]
    reference.write_bytes(serialize_cache(serialize_payload(
        {**manifest, "shaders": ordered}, c.compress(literals),
    )))
    result = compare_caches(reference, permuted)
    assert result["dxbc_exact_true"] == 2
    assert not result["metadata_equal"]
    assert result["metadata_differences"] == ["shader 0 (bundle_index)"]


def test_aliased_bundle_slots_cannot_silently_replace_a_shader(literals):
    with pytest.raises(ToolchainError, match="permutation"):
        _pack(D3DCompiler(), [{"bundle_index": 0}] * 2, literals, [])
