"""Only transfer compiler locations to a checked release program."""

import struct

from shader_toolchain.dxbc import Container, parse
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.source_map import _line_index, _locations, _offsets, source_map


def _program(*words, version=0x50):
    raw = struct.pack(f"<{2 + len(words)}I", version, 2 + len(words), *words)
    return Container({"SHEX": raw}, "SHEX", {})


def test_offset_transfer_can_only_skip_debug_nops():
    nop, end, otherwise = 0x0100003A, 0x0100003E, 0x01000012
    a = _program(otherwise, end)
    b = _program(nop, otherwise, nop, end)
    assert _offsets(a, a) == {8: 2, 12: 3}
    assert _offsets(a, b) == {12: 2, 20: 3}
    assert not _offsets(b, a)
    assert not _offsets(a, _program(end, otherwise))
    assert not _offsets(a, _program(otherwise))
    assert not _offsets(a, _program(otherwise, end, end))
    assert not _offsets(a, _program(otherwise, end, version=0x10050))
    assert not _offsets(a, _program(nop, otherwise, nop, end ^ 1))


def test_repeated_nested_includes_map_to_displayed_tab_lines():
    files = {
        "ps/main.hlsl": 'a\n\n#include "cb.hlsl"\n\nb\n#include "cb.hlsl"\nc\n',
        "ps/cb.hlsl": '#include "values.h"\na\n',
        "ps/values.h": "\na\n",
    }
    text = "a\n\na\na\nb\n\na\na\nc\n"
    assert _line_index(text, files) == {
        1: (0, 1), 3: (2, 2), 4: (1, 2), 5: (0, 5), 7: (2, 2), 8: (1, 2), 9: (0, 7),
    }
    assert not _line_index(text.replace("b", "c"), files)
    assert not _line_index(text[:-2], files)
    assert not _line_index('#line 2 "other.hlsl"', {"a": '#line 2 "other.hlsl"'})


def test_location_directives_do_not_leak_paths_or_guess_after_missing_rows():
    listing = r"""
0x00000000: ps_5_0
0x00000008: dcl_temps 1
#line 45 "C:\local\private\reconstructed.hlsl"
0x00000010: nop
0x00000014: mov r1.x, v0.x // r1.x <- radius
0x00000024: mov o0.x, r1.x // Prior locations: r1.x <- x
#line 0
0x00000034: ret
"""
    offsets = {8: 2, 20: 4, 36: 8, 52: 12}
    lines = {45: (1, 11)}
    assert _locations(listing, offsets, lines) == [[4, 1, 11, "r1.x <- radius"], [8, 1, 11]]
    for changed in (
        listing.replace("reconstructed", "other"),
        listing.replace("0x00000024", "0x00000014"),
        listing.replace("0x00000024", "0x00000022"),
        listing.replace("0x00000024:", ""),
        listing.replace("#line 45", "#line ?"),
    ):
        assert not _locations(changed, offsets, lines)


def test_real_fxc_mapping_to_a_helper_and_a_changed_release_literal():
    compiler = D3DCompiler()
    row = {"stage": "pixel", "entry_point": "shade", "defines": []}
    # A multiply would fuse with the addition and get the caller's line.
    header = "float brighten(float x) {\n    return sqrt(x);\n}"
    pixel = "float shade(float x : TEXCOORD) : SV_Target {\n    return brighten(x) + 1.0;\n}"
    source = header + "\n" + pixel
    files = {"shader.hlsl": '#include "brighten.h"\n' + pixel, "brighten.h": header}
    ordinary = compiler.compile_variant(source, row)
    locations = source_map(compiler, row, source, ordinary, files)
    valid = {op.offset for op in parse(ordinary).instructions()}
    assert locations and not locations["extraNops"]
    assert all(point[0] in valid for point in locations["points"])
    assert (1, 2) in {tuple(point[1:3]) for point in locations["points"]}
    other = compiler.compile_variant(source.replace("1.0", "2.0"), row)
    assert not source_map(compiler, row, source, other, files)
    assert not source_map(compiler, row, source, ordinary, {"bad.hlsl": source + "\n// changed"})


def test_no_debug_info_does_not_change_the_release_result():
    class Unavailable:
        def compile_variant(self, source, row, *, debug):
            assert debug
            raise RuntimeError("no debugger")

    assert source_map(Unavailable(), {}, "float x;", b"", {"p.hlsl": "float x;"}) is None
