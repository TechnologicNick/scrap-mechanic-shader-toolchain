import json
import sys
import zipfile

import pytest

from shader_toolchain.cli import build_parser, main
from shader_toolchain.export import archive_sources, export_library
from shader_toolchain.hlsl import (
    HlslFormatError, hlsl_token_sha256, render_factored_module, render_shared_module, resolve_local_includes,
)
from shader_toolchain.library import SharedLibrary, SourceLibrary, open_library
from shader_toolchain.materialize import expand_semantic_records
from shader_toolchain.reconstruct import ToolchainError


@pytest.fixture
def corpus(tmp_path):
    root = tmp_path / "corpus"
    (root / "semantic").mkdir(parents=True)
    records = [
        {
            "selector": f"SM_SHADER_{index:016X}", "bundle_index": index,
            "source_name": "parts", "stage": "pixel", "entry_point": "shade",
            "defines": ["PIXEL_SHADER", "PS_PERM_GBUFFER"] + (["PS_NOR_TEX"] if index else []),
            "semantic_hlsl_path": "semantic/parts.hlsl",
            "semantic_traced_outputs": 4,
        }
        for index in range(2)
    ]
    module = root / records[0]["semantic_hlsl_path"]
    module.write_text(render_shared_module("parts", """// SM_FEATURE_MODULE 1
// SM_ENTRY_POINTS shade
// SM_BINDINGS_BEGIN
Texture2D<float4> image : register(t0);
// SM_BINDINGS_END
float4 shade() : SV_Target
{
#if PS_NOR_TEX
    return image.Load(0);
#else
    return 0;
#endif
}
"""), encoding="utf-8")
    bodies = expand_semantic_records(root, records)
    for record in records:
        record["semantic_hlsl_token_sha256"] = hlsl_token_sha256(bodies[record["selector"]])
    (root / "manifest.json").write_text(json.dumps({"shaders": records}))
    return root


def test_batch_export_verifies_disk_sources_and_preserves_edits(corpus, tmp_path):
    path = corpus / "semantic/parts.hlsl"
    path.write_text(path.read_text().replace("return 0;", "return 1;"))
    dest = tmp_path / "library"
    summary = export_library(corpus, dest)
    assert summary["modules"] == 1
    assert summary["variants"] == 2
    assert summary["edited"] == 1
    a, b = json.loads((dest / "index.json").read_text())["shaders"]
    assert a["state"] == "edited" and "semantic_traced_outputs" not in a
    assert b["state"] == "unchanged" and b["semantic_traced_outputs"] == 4
    assert b["source"] == "parts/pixel/ps_gbuffer_normal_map_0000000000000001.hlsl"
    assert "return 1;" in (dest / a["source"]).read_text()
    for row in (a, b):
        source = dest / row["source"]
        assert source.parent == (dest / row["bindings"]).parent
        assert "#if" not in source.read_text()
        body = resolve_local_includes(source.read_text(), source, source.parent)
        assert hlsl_token_sha256(body) == row["hlsl_token_sha256"]


def test_filtered_cli_export_keeps_the_full_dispatch_tree(corpus, tmp_path, monkeypatch, capsys):
    records = json.loads((corpus / "manifest.json").read_text())["shaders"]
    (corpus / "semantic/parts.hlsl").write_text(render_factored_module("parts", [
        dict(record, hlsl=(
            "// SM_BINDINGS_BEGIN\n// SM_BINDINGS_END\n"
            f"float4 shade() : SV_Target {{ return {index}; }}"
        )) for index, record in enumerate(records)
    ]))
    dest = tmp_path / "subset"
    monkeypatch.setattr(sys, "argv", [
        "sm-shaders", "export", str(corpus), str(dest), "--module", "parts",
        "--stage", "pixel", "--define", "PS_NOR_TEX", "--without", "GLASS",
    ])
    assert main() == 0
    assert json.loads(capsys.readouterr().out)["variants"] == 1
    row, = json.loads((dest / "index.json").read_text())["shaders"]
    assert "return 1;" in (dest / row["source"]).read_text()


@pytest.mark.parametrize("options,match", [
    ({"modules": ["missing"]}, "unknown"),
    ({"stage": "vertex"}, "no semantic variants"),
])
def test_bad_filters_leave_no_output(corpus, tmp_path, options, match):
    dest = tmp_path / "subset"
    with pytest.raises(ToolchainError, match=match):
        export_library(corpus, dest, **options)
    assert not dest.exists()


def test_never_overwrite_an_existing_directory_or_write_into_the_corpus(corpus, tmp_path):
    target = tmp_path / "existing"
    target.mkdir()
    with pytest.raises(ToolchainError, match="already exists"):
        export_library(corpus, target)
    with pytest.raises(ToolchainError, match="outside"):
        export_library(corpus, corpus / "inside")


def test_source_archive_shares_only_the_reachable_tree(corpus, tmp_path, monkeypatch, capsys):
    root = corpus / "semantic"
    module = root / "parts.hlsl"
    (root / "include").mkdir()
    (root / "include/shared.hlsl").write_text('#include "value.h"\n')
    (root / "include/value.h").write_text("float zero() { return 0; }\n")
    (root / "include/stale.hlsl").write_text("stale")
    module.write_text(module.read_text().replace(
        "float4 shade", '#include "include/shared.hlsl"\nfloat4 shade',
    ).replace("return 0;", "return zero();"))
    dest = tmp_path / "sources.zip"
    monkeypatch.setattr(sys, "argv", [
        "sm-shaders", "archive", str(corpus), str(dest), "--module", "parts",
    ])
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["variants"] == 2 and result["shared_files"] == 3
    with zipfile.ZipFile(dest) as bundle:
        assert bundle.namelist() == [
            "shared/include/shared.hlsl", "shared/include/value.h", "shared/parts.hlsl",
        ]
        assert bundle.read("shared/parts.hlsl").decode() == module.read_text()
    copy = tmp_path / "copy.zip"
    assert archive_sources(corpus, copy)["sha256"] == result["sha256"]
    assert copy.read_bytes() == dest.read_bytes()
    with pytest.raises(ToolchainError, match="already exists"):
        archive_sources(corpus, dest)
    with pytest.raises(ToolchainError, match="outside"):
        archive_sources(corpus, corpus / "archive.zip")

    both = tmp_path / "both.zip"
    summary = archive_sources(corpus, both, standalone=True)
    assert summary["standalone_files"] == 4
    with zipfile.ZipFile(both) as bundle:
        assert len(bundle.namelist()) == 7
        assert all(p.endswith((".h", ".hlsl")) for p in bundle.namelist())
        edited = bundle.read("standalone/parts/pixel/ps_gbuffer_0000000000000000.hlsl")
        assert b"return zero();" in edited and b"#if PS_NOR_TEX" not in edited


def test_archive_rejects_missing_include_without_leaving_a_partial_zip(corpus, tmp_path):
    source = corpus / "semantic/parts.hlsl"
    source.write_text(source.read_text() + '#include "missing.hlsl"\n')
    dest = tmp_path / "broken.zip"
    with pytest.raises(RuntimeError, match="include does not exist"):
        archive_sources(corpus, dest)
    assert not dest.exists() and not list(tmp_path.glob(".archive-*"))


def test_incomplete_or_corrupt_export_is_never_published(corpus, tmp_path, monkeypatch):
    from shader_toolchain import export

    write = export.write_semantic_source

    def corrupt(record, body, output, **kwargs):
        result = write(record, body, output, **kwargs)
        if record["bundle_index"] == 1:
            output.write_text("float4 shade() : SV_Target { return 0; }")
        return result

    monkeypatch.setattr(export, "write_semantic_source", corrupt)
    dest = tmp_path / "broken"
    with pytest.raises(ToolchainError, match="changed HLSL tokens"):
        export_library(corpus, dest)
    assert not dest.exists()
    assert not list(tmp_path.glob(".export-*"))


def test_read_standalone_edits_from_a_partial_library(corpus, tmp_path):
    dest = tmp_path / "parts"
    records = json.loads((corpus / "manifest.json").read_text())["shaders"]
    export_library(corpus, dest, required_defines=["PS_NOR_TEX"])
    row, = json.loads((dest / "index.json").read_text())["shaders"]
    library = SourceLibrary(dest, records)
    assert records[0]["selector"] not in library
    with pytest.raises(ToolchainError, match="missing"):
        library.read(records[0]["selector"])
    bindings = dest / row["bindings"]
    bindings.write_text(bindings.read_text().replace("t0", "t1"))
    assert "register(t1)" in library.read(row["selector"])
    assert "register(t1)" not in (corpus / "semantic/parts.hlsl").read_text()


@pytest.mark.parametrize("field,match", [
    ("defines", "descriptor"), ("semantic_hlsl_token_sha256", "different semantic"),
    ("dxbc_sha256", "original DXBC"),
])
def test_stale_exports_cannot_silently_change_a_different_shader(corpus, tmp_path, field, match):
    dest = tmp_path / "parts"
    records = json.loads((corpus / "manifest.json").read_text())["shaders"]
    records[0]["dxbc_sha256"] = "original"
    (corpus / "manifest.json").write_text(json.dumps({"shaders": records}))
    export_library(corpus, dest)
    records[0][field] = "changed"
    with pytest.raises(ToolchainError, match=match):
        SourceLibrary(dest, records)


def test_library_cannot_read_a_file_outside_the_export(corpus, tmp_path):
    dest = tmp_path / "parts"
    records = json.loads((corpus / "manifest.json").read_text())["shaders"]
    export_library(corpus, dest)
    path = dest / "index.json"
    index = json.loads(path.read_text())
    index["shaders"][0]["source"] = "../corpus/semantic/parts.hlsl"
    path.write_text(json.dumps(index))
    with pytest.raises(ToolchainError, match="invalid library path"):
        SourceLibrary(dest, records).read(records[0]["selector"])


def test_shared_archive_compiles_the_full_tree_but_fingerprints_only_active_edits(corpus, tmp_path):
    dest = tmp_path / "source.zip"
    archive_sources(corpus, dest)
    with zipfile.ZipFile(dest) as bundle:
        bundle.extractall(tmp_path)
    root = tmp_path / "shared"
    source = root / "parts.hlsl"
    source.write_text(source.read_text().replace("return 0;", '#include "fallback.h"'))
    helper = root / "fallback.h"
    helper.write_text("    return 1;\n")
    records = json.loads((corpus / "manifest.json").read_text())["shaders"]
    other = dict(records[0], selector="unrelated", source_name="decal")
    library = open_library([*records, other], library=None, shared=root)
    assert isinstance(library, SharedLibrary)
    assert other["selector"] not in library
    with pytest.raises(ToolchainError, match="missing from the shared"):
        library.read(other["selector"])
    a, b = [s["selector"] for s in records]
    assert "#if PS_NOR_TEX" in library.read(a)
    assert "#define PS_NOR_TEX 1" in library.read(b)
    helper.write_text("    return 2;\n")
    bodies = library.specialized()
    assert "return 1;" in bodies[a] and "return 1;" in library.read(a)
    assert "return 1;" not in bodies[b]
    assert hlsl_token_sha256(bodies[b]) == records[1]["semantic_hlsl_token_sha256"]
    assert "return 2;" in SharedLibrary(root, records).read(a)
    helper.unlink()
    with pytest.raises(HlslFormatError, match="include does not exist"):
        SharedLibrary(root, records)


def test_shared_source_rejects_empty_roots_and_unknown_modules(tmp_path):
    with pytest.raises(ToolchainError, match="no shared HLSL modules"):
        SharedLibrary(tmp_path, [])
    (tmp_path / "orphan.hlsl").write_text("float f;")
    with pytest.raises(ToolchainError, match="unknown shared HLSL modules: orphan"):
        SharedLibrary(tmp_path, [])
    with pytest.raises(ToolchainError, match="either --library or --shared"):
        open_library([], library=tmp_path, shared=tmp_path)


@pytest.mark.parametrize("command", [["build", "corpus", "result.sbc"], ["gpu-fuzz", "corpus"]])
def test_cli_source_kinds_are_exclusive(command):
    with pytest.raises(SystemExit):
        build_parser().parse_args([*command, "--library", "standalone", "--shared", "shared"])
