import hashlib
from pathlib import Path

import pytest

from shader_toolchain.hlsl import (
    HlslFormatError,
    SharedModule,
    hlsl_token_sha256,
    hlsl_tokens,
    load_semantic_variants,
    render_shared_module,
    resolve_local_includes,
    semantic_module_variants,
)


def test_token_fingerprint_ignores_comments_and_whitespace() -> None:
    first = "float4 main() { return 1; } // first\n"
    second = "/* second */ float4\nmain ( ) { return 1 ; }\n"
    assert hlsl_token_sha256(first) == hlsl_token_sha256(second)


def test_token_fingerprint_detects_meaningful_edit() -> None:
    assert hlsl_token_sha256("return 1;") != hlsl_token_sha256("return 2;")


@pytest.mark.parametrize("source", [
    "return a\n+ +b; // don't combine these\n",
    "float x; // one\rfloat y; // two\r\nfloat z;",
    'float a; /* "ignore"\na/b; */ float b;',
    'foo("https://example.com/\nmore"); // continued',
    "one // /* ignored\nbar + baz;",
    "foo();\n" + "x " * 2049,
    "a // middle \u2028 b \n c",
])
def test_cached_fingerprints_match_the_whole_lexical_stream(source: str) -> None:
    digest = hashlib.sha256()
    for token in hlsl_tokens(source):
        data = token.encode("utf-8")
        digest.update(len(data).to_bytes(4, "little"))
        digest.update(data)
    assert hlsl_token_sha256(source) == digest.hexdigest()


def test_tokenizer_preserves_strings_and_operators() -> None:
    assert hlsl_tokens('#include "a.hlsl"\nvalue <<= 2;') == [
        "#",
        "include",
        '"a.hlsl"',
        "value",
        "<<=",
        "2",
        ";",
    ]


def test_shared_semantic_module_expands_recovered_definitions() -> None:
    source = render_shared_module(
        "example", "#if defined(FEATURE)\nfloat value = 1;\n#endif"
    )
    variants = semantic_module_variants(
        source,
        {
            "SM_SHADER_0000000000000001": ["PIXEL_SHADER", "FEATURE=2"],
            "SM_SHADER_0000000000000002": ["VERTEX_SHADER"],
        },
    )

    assert "#define PIXEL_SHADER 1" in variants["SM_SHADER_0000000000000001"]
    assert "#define FEATURE 2" in variants["SM_SHADER_0000000000000001"]
    assert "SM_SELECT" not in source
    assert set(variants) == {
        "SM_SHADER_0000000000000001",
        "SM_SHADER_0000000000000002",
    }


def test_local_include_resolver_recursively_inlines_semantic_headers(tmp_path) -> None:
    root = tmp_path / "semantic"
    include = root / "include"
    include.mkdir(parents=True)
    module = root / "shader.hlsl"
    common = include / "common.hlsl"
    nested = include / "nested.hlsl"
    module.write_text('#include "include/common.hlsl"\nmain();\n')
    common.write_text('#include "nested.hlsl"\ncommon();\n')
    nested.write_text("nested();\n")

    assert resolve_local_includes(module.read_text(), module, root) == (
        "nested();\ncommon();\nmain();\n"
    )


def test_local_include_resolver_rejects_escape(tmp_path) -> None:
    root = tmp_path / "semantic"
    root.mkdir()
    module = root / "shader.hlsl"
    outside = tmp_path / "outside.hlsl"
    outside.write_text("outside();\n")

    with pytest.raises(HlslFormatError, match="escapes semantic root"):
        resolve_local_includes('#include "../outside.hlsl"\n', module, root)


def test_local_include_resolver_rejects_cycles(tmp_path) -> None:
    root = tmp_path / "semantic"
    root.mkdir()
    module = root / "shader.hlsl"
    module.write_text('#include "shader.hlsl"\n')

    with pytest.raises(HlslFormatError, match="cyclic semantic include"):
        resolve_local_includes(module.read_text(), module, root)


def test_shared_snapshot_only_contains_reachable_files_and_keeps_guards(tmp_path):
    root = tmp_path / "semantic"
    inc = root / "include"
    inc.mkdir(parents=True)
    (root / "unused.hlsl").write_text("unused")
    (root / "module.hlsl").write_text(render_shared_module(
        "module", '// SM_FEATURE_MODULE 1\n#include "include/first.hlsl"\n',
    ))
    (inc / "first.hlsl").write_text('#include "second.hlsl"\n#if LEVEL == 2\nfloat val;\n#endif')
    (inc / "second.hlsl").write_text("float helper;")
    snapshot = SharedModule.read(root, "module")
    assert list(snapshot.files) == ["module.hlsl", "include/first.hlsl", "include/second.hlsl"]
    assert snapshot.links["include/first.hlsl"] == {"second.hlsl": "include/second.hlsl"}
    assert '#include "second.hlsl"' in snapshot.files["include/first.hlsl"]
    src = snapshot.compiler_source(["PIXEL_SHADER", "LEVEL=2"])
    assert "#define PIXEL_SHADER 1\n#define LEVEL 2" in src and "#include" not in src
    assert "float helper;\n#if LEVEL == 2" in src

    (inc / "first.hlsl").write_text(f'#include "{(inc / "second.hlsl").as_posix()}"')
    with pytest.raises(HlslFormatError, match="non-portable include"):
        SharedModule.read(root, "module")
    with pytest.raises(HlslFormatError, match="invalid shared module"):
        SharedModule.read(root, "../other")


def test_includes_are_read_once_per_load_and_specialized_per_selector(tmp_path, monkeypatch):
    module = tmp_path / "module.hlsl"
    first, second = "SM_SHADER_0000000000000001", "SM_SHADER_0000000000000002"
    definitions = {first: ["FEATURE"], second: []}
    module.write_text(
        f'#if defined({first})\n#include "a.hlsl"\n'
        f'#elif defined({second})\n#include "b.hlsl"\n#endif\n'
    )
    for name in ("a", "b"):
        (tmp_path / f"{name}.hlsl").write_text(
            '// SM_FEATURE_MODULE 1\n#include "common.hlsl"\n' + f"{name}();\n"
        )
    shared = tmp_path / "common.hlsl"
    shared.write_text("#if FEATURE\nextra();\n#endif\ncommon();\n")
    read_text = Path.read_text
    reads = []

    def tracked(path, *args, **kwargs):
        reads.append(path)
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", tracked)
    before = load_semantic_variants(module, tmp_path, definitions)
    assert reads.count(shared) == 1
    assert before[first].endswith("extra();\ncommon();\na();\n")
    assert before[second].endswith("common();\nb();\n")
    assert "extra();" not in before[second]
    shared.write_text("updated();\n")
    after = load_semantic_variants(module, tmp_path, definitions)
    assert reads.count(shared) == 2
    assert all("updated();" in body for body in after.values())
    reads.clear()
    assert load_semantic_variants(module, tmp_path, definitions, selector={second}) == {
        second: after[second],
    }
    assert tmp_path / "a.hlsl" not in reads


def test_select_specializes_only_requested_variants_in_manifest_order(tmp_path, monkeypatch):
    from shader_toolchain import hlsl

    module = tmp_path / "module.hlsl"
    module.write_text(render_shared_module("demo", """// SM_FEATURE_MODULE 1
#if FEATURE
float f() { return 1; }
#else
float f() { return 2; }
#endif
"""))
    definitions = {"c": [], "b": ["FEATURE=0"], "a": ["FEATURE"]}
    full = load_semantic_variants(module, tmp_path, definitions)
    specialize = hlsl.specialize_features
    visits = []

    def track(source, variants):
        visits.extend(variants)
        return specialize(source, variants)

    monkeypatch.setattr(hlsl, "specialize_features", track)
    subset = load_semantic_variants(module, tmp_path, definitions, selector={"a", "c"})
    assert visits == ["c", "a"]
    assert subset == {key: full[key] for key in visits}
    with pytest.raises(KeyError, match="missing"):
        load_semantic_variants(module, tmp_path, definitions, selector={"c", "missing"})
    assert visits == ["c", "a"]
