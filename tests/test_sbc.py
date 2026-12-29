from concurrent.futures import ThreadPoolExecutor

import pytest

from shader_toolchain.sbc import (
    D3DCompiler,
    FormatError,
    lz4_compress_literals,
    lz4_decompress_block,
)


def test_lz4_literal_only_block() -> None:
    assert lz4_decompress_block(b"\x50hello", 5) == b"hello"


def test_lz4_size_mismatch_is_rejected() -> None:
    with pytest.raises(FormatError, match="size mismatch"):
        lz4_decompress_block(b"\x50hello", 6)


@pytest.mark.parametrize("size", [0, 1, 14, 15, 270, 4096])
def test_literal_lz4_round_trip(size: int) -> None:
    source = bytes(index % 251 for index in range(size))
    assert lz4_decompress_block(lz4_compress_literals(source), size) == source


def test_concurrent_disassembly_keeps_hex_and_decimal_listings_separate() -> None:
    compilers = [D3DCompiler(), D3DCompiler()]
    source = """
float4 mainPS(float4 uv : TEXCOORD0) : SV_Target {
    [unroll] for (int i = 0; i < 16; ++i)
        uv = frac(uv * (1.1 + i) + 0.1);
    return uv;
}
"""
    blob = compilers[0].compile(source, "mainPS", "ps_5_0")

    def listing(index: int) -> bytes:
        return compilers[index].to_assembly(blob, hex_literals=bool(index))

    decimal, hexadecimal = listing(0), listing(1)
    assert decimal != hexadecimal
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(listing, [0, 1] * 100)) == [decimal, hexadecimal] * 100
