from pathlib import Path

import pytest

from shader_toolchain.features import specialize_features
from shader_toolchain.hlsl import (
    FEATURE_MARKER,
    hlsl_token_sha256,
    load_semantic_variants,
    render_shared_module,
)


DEFINITIONS = {
    "lit": ["PIXEL_SHADER", "REFLECTION"],
    "flat": ["PIXEL_SHADER"],
    "mesh": ["VERTEX_SHADER", "SKINNED"],
}


def test_specialize_nested_branches_and_derived_features() -> None:
    variants = specialize_features(
        """\
#if defined(PIXEL_SHADER) && (!REFLECTION || DEBUG)
    // Keep my formatting
    return albedo;
#elif PIXEL_SHADER
#define NEEDS_NORMAL 1
    return lit;
#else
#ifdef SKINNED
    skin();
#endif
#endif
#ifndef PIXEL_SHADER
    project();
#endif
#if NEEDS_NORMAL || SKINNED && VERTEX_SHADER
    normal();
#endif
""", DEFINITIONS)
    assert variants == {
        "lit": "#define NEEDS_NORMAL 1\n    return lit;\n    normal();\n",
        "flat": "// Keep my formatting\n    return albedo;\n",
        "mesh": "skin();\n    project();\n    normal();\n",
    }


@pytest.mark.parametrize("unsupported", [
    "#if !A == 2\nvalue\n#endif",
    "#if A == B\nvalue\n#endif",
    "#if A == 02\nvalue\n#endif",
    "#define MULTIPLY(x) (x * 2)",
    "#if defined(A) && \\\nB\nvalue\n#endif",
    "/*\n#if A\n*/",
    "#if (__HLSL_VERSION > 0)\nvalue\n#endif",
    "#if A\n#else\n#elif B\n#endif",
    "#endif",
    "#if A",
    "#if A + B\n#endif",
    "#if A &&\n#endif",
])
def test_leave_extensions_and_invalid_directives_for_compiler(unsupported: str) -> None:
    source = "#ifdef SKINNED\nskin();\n#endif\n" + unsupported + "\n"
    assert specialize_features(source, DEFINITIONS) == dict.fromkeys(DEFINITIONS, source)


@pytest.mark.parametrize("value", ["0xff", "03", "-1", "3.0", "FOO", "", "2+1"])
def test_unsupported_values_retain_the_whole_source(value: str) -> None:
    source = "#if QUALITY\nlighting();\n#endif\n"
    definitions = {"a": [f"QUALITY={value}"], "b": []}
    assert specialize_features(source, definitions) == {"a": source, "b": "\n"}


def test_material_counts_partition_selectors_with_distinct_zero_and_undefined() -> None:
    source = """\
#ifdef COUNT
layout();
#endif
#if COUNT == 1
single();
#elif COUNT >= 4 && COUNT < 7
layered();
#elif COUNT
pair();
#endif
#if !(COUNT > 0) && COUNT <= 0
empty();
#endif
#if defined(COUNT) && COUNT != 0
blend();
#endif
"""
    definitions = {
        "none": [], "zero": ["COUNT=0"], "one": ["COUNT"], "two": ["COUNT=2"],
        "six": ["COUNT=6"],
    }
    expanded = specialize_features(source, definitions)
    assert expanded == {
        "none": "empty();\n", "zero": "layout();\nempty();\n",
        "one": "layout();\nsingle();\nblend();\n",
        "two": "layout();\npair();\nblend();\n",
        "six": "layout();\nlayered();\nblend();\n",
    }
    for selector, flags in definitions.items():
        assert specialize_features(source, {selector: flags})[selector] == expanded[selector]


def test_includes_are_specialized_before_fingerprinting(tmp_path: Path) -> None:
    module = tmp_path / "example.hlsl"
    module.write_text(render_shared_module("example", FEATURE_MARKER + '\n#include "light.hlsl"'))
    header = tmp_path / "light.hlsl"
    header.write_text("#if PIXEL_SHADER && REFLECTION\nreflection();\n#endif\nbase();\n")
    before = load_semantic_variants(module, tmp_path, DEFINITIONS)
    assert "reflection();" in before["lit"]
    assert "reflection();" not in before["flat"]
    assert "#if" not in before["mesh"]
    assert load_semantic_variants(module, tmp_path, DEFINITIONS, selector="mesh") == {
        "mesh": before["mesh"]
    }

    header.write_text(header.read_text().replace("reflection();", "reflection(1);"))
    after = load_semantic_variants(module, tmp_path, DEFINITIONS)
    changed = {
        key for key in before
        if hlsl_token_sha256(before[key]) != hlsl_token_sha256(after[key])
    }
    assert changed == {"lit"}


def test_shared_module_without_marker_keeps_existing_fingerprints(tmp_path: Path) -> None:
    module = tmp_path / "example.hlsl"
    module.write_text(render_shared_module("example", '#include "common.hlsl"'))
    (tmp_path / "common.hlsl").write_text("#ifdef SKINNED\nskin();\n#endif\n")
    variants = load_semantic_variants(module, tmp_path, DEFINITIONS)
    assert "#ifdef SKINNED" in variants["lit"]
