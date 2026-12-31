import hashlib
import json
from functools import partial

import pytest

from shader_toolchain import build
from shader_toolchain.build import (
    meaningfully_edited,
    select_shader_source,
    serialize_cache,
    serialize_payload,
    stable_diagnostic,
)
from shader_toolchain.cache_artifacts import CacheImage
from shader_toolchain.cli import build_parser
from shader_toolchain.dxbc import parse
from shader_toolchain.hlsl import hlsl_token_sha256, module_variants
from shader_toolchain.sbc import D3DCompiler, parse_cache, parse_payload
from shader_toolchain.reconstruct import ToolchainError, verify_output


def test_module_variants_extracts_generated_branches() -> None:
    source = """// module
#if defined(SM_SHADER_000000000000000A)
void first() {}
#elif defined(SM_SHADER_000000000000000B)
void second() {}
#endif
"""
    assert module_variants(source) == {
        "SM_SHADER_000000000000000A": "void first() {}\n",
        "SM_SHADER_000000000000000B": "void second() {}\n",
    }


def test_cache_metadata_serialization_round_trip(tmp_path) -> None:
    manifest = {
        "jobs": [{"job_key": "0x0000000000000020", "shader_index": 0}],
        "resource_ids": ["00" * 16],
        "shaders": [
            {
                "shader_key": "0x0000000000000010",
                "stage_value": 2,
                "resource_id_indices": [0],
                "descriptor": "example:mainPS  PIXEL_SHADER",
            }
        ],
    }
    bundle = b"BSCDexample"
    cache = serialize_cache(serialize_payload(manifest, bundle))
    path = tmp_path / "shaders.sbc"
    path.write_bytes(cache)

    header, payload = parse_cache(path)
    metadata, parsed_bundle = parse_payload(payload)

    assert header["shader_cache_version"] == 1
    assert parsed_bundle == bundle
    assert metadata["shaders"][0]["source_name"] == "example"
    assert metadata["jobs"] == manifest["jobs"]


def test_cache_uses_the_release_lz4_block_encoding() -> None:
    # This synthetic table distinguishes HC level 9 from adjacent levels,
    # even though all of them decompress to the same payload.
    payload = b"".join(
        f"variant{i % 257:04} body {i % 37} pixel {i % 11} ENTRY\x00".encode()
        for i in range(640)
    )
    assert hashlib.sha256(serialize_cache(payload)).hexdigest() == (
        "1ea76130496d3ae30c6eb8c8581903a046758d509ffbf7eb1deee06de6e04655"
    )


@pytest.mark.parametrize("case", [
    "packed", "legacy", "different-program", "different-container", "different-cache", "missing-hash",
])
def test_byte_exact_build_checks_the_compiler_and_decompressed_bytes(tmp_path, monkeypatch, case):
    source = "float mainPS(float2 uv : TEXCOORD) : SV_Target { return uv.x * uv.y; }"
    compiler = D3DCompiler()
    raw = compiler.compile(source, "mainPS", "ps_5_0", release=True)
    bundle = compiler.compress([raw])
    original = compiler.extract(bundle, 1)[0]
    if case == "different-program":
        source = source.replace("uv.x * uv.y", "uv.y * uv.x")
    elif case == "different-container":
        original = compiler.compile(source, "mainPS", "ps_5_0", release=True, debug=True)
    assert parse(original).program == parse(raw).program
    (tmp_path / "original.dxbc").write_bytes(original)
    selector = "SM_SHADER_0000000000000010"
    (tmp_path / "hlsl").mkdir()
    (tmp_path / "hlsl/demo.hlsl").write_text(f"#if defined({selector})\n{source}\n#endif\n")
    manifest = {
        "corpus_format_version": 2,
        "summary": {"module_count": 1, "shader_count": 1},
        "jobs": [{"job_key": "0x0000000000000020", "shader_index": 0}],
        "resource_ids": ["00" * 16],
        "shaders": [{
            "selector": selector, "source_name": "demo", "stage": "pixel", "stage_value": 2,
            "entry_point": "mainPS", "defines": ["PIXEL_SHADER"], "bundle_index": 0,
            "shader_key": "0x0000000000000010", "descriptor": "demo:mainPS  PIXEL_SHADER",
            "resource_id_indices": [0], "hlsl_token_sha256": hlsl_token_sha256(source),
            "dxbc_path": "original.dxbc", "dxbc_sha256": hashlib.sha256(original).hexdigest(),
        }],
    }
    reference = serialize_cache(serialize_payload(manifest, bundle), literal_only=case == "legacy")
    manifest["summary"]["compressed_size"] = len(reference) - 20
    if case != "missing-hash":
        digest = hashlib.sha256(reference).hexdigest()
        manifest["summary"]["sha256"] = "0" * 64 if case == "different-cache" else digest
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(build, "verify_output", partial(verify_output, expected_modules=1))
    out = tmp_path / "built.sbc"
    if case in {"packed", "legacy"}:
        result = build.build_cache(tmp_path, out, byte_exact=True)
        assert result["compiled_count"] == result["fxc_program_exact_count"] == 1
        assert result["fallback_count"] == result["unchanged_exact_count"] == 0
        assert result["fxc_dxbc_exact_count"] == int(original == raw)
        assert result["packed_matches_original_count"] == 1
        assert result["cache_matches_original"]
        assert result["compression"] == ("lz4-literals" if case == "legacy" else "lz4hc-9")
        assert out.read_bytes() == reference
        assert CacheImage.read(out, compiler).blobs == [original]
    else:
        detail = {
            "different-program": rf"{selector}: --byte-exact .*FXC program",
            "different-container": rf"{selector}: --byte-exact .*after cache packing",
            "different-cache": r"--byte-exact .*SBC SHA-256 differs",
            "missing-hash": r"--byte-exact requires the input cache SHA-256",
        }[case]
        with pytest.raises(ToolchainError, match=detail):
            build.build_cache(tmp_path, out, byte_exact=True)
        assert not out.exists() and not (tmp_path / "built.sbc.build.json").exists()
        assert not (tmp_path / ".built.sbc.tmp").exists()


def test_byte_exact_build_forbids_shader_replacement_or_interface_exceptions(tmp_path):
    args = build_parser().parse_args(["build", "corpus", "out.sbc", "--byte-exact"])
    assert args.byte_exact
    for unsafe in ("allow_dxbc_fallback", "allow_interface_changes", "restore_order"):
        with pytest.raises(ToolchainError, match="--byte-exact"):
            build.build_cache(tmp_path, tmp_path / "out.sbc", byte_exact=True, **{unsafe: True})


def test_stable_diagnostic_removes_local_path() -> None:
    message = (
        "D3DCompile failed: C:\\machine\\reconstructed.hlsl(12,4): "
        "error X3004: undeclared identifier 'thing'\n\x00"
    )
    assert stable_diagnostic(message) == "error X3004: undeclared identifier 'thing'"


def test_meaningful_edit_ignores_formatting_but_detects_code_change() -> None:
    shader = {
        "selector": "SM_SHADER_A",
        "hlsl_token_sha256": hlsl_token_sha256("return 1;"),
    }
    assert not meaningfully_edited(shader, "/* comment */ return   1 ;")
    assert meaningfully_edited(shader, "return 2;")


def semantic_shader() -> dict[str, str]:
    return {
        "selector": "SM_SHADER_A",
        "hlsl_token_sha256": hlsl_token_sha256("raw();"),
        "semantic_hlsl_token_sha256": hlsl_token_sha256("readable();"),
    }


def test_semantic_edit_takes_precedence_over_unchanged_raw_hlsl() -> None:
    assert select_shader_source(
        semantic_shader(), "raw();", "changed_readable();", recompile_all=False
    ) == ("changed_readable();", "semantic", "edited-semantic")


def test_unchanged_semantic_shader_preserves_exact_bytecode() -> None:
    assert select_shader_source(
        semantic_shader(), "raw();", "readable();", recompile_all=False
    ) == (None, "exact", "unchanged-exact")


def test_research_build_prefers_semantic_hlsl() -> None:
    assert select_shader_source(
        semantic_shader(), "raw();", "readable();", recompile_all=True
    ) == ("readable();", "semantic", "research-semantic")


def test_conflicting_raw_and_semantic_edits_are_rejected() -> None:
    with pytest.raises(ToolchainError, match="both raw and semantic HLSL"):
        select_shader_source(
            semantic_shader(), "changed_raw();", "changed_readable();", recompile_all=False
        )


@pytest.mark.parametrize("semantic,library,mode", [
    ("readable();", "/* comment */ readable();", "unchanged-exact"),
    ("readable();", "edit();", "edited-library"),
    ("edit();", "edit();", "edited-library"),
    ("edit();", "readable();", "edited-semantic"),
])
def test_standalone_edits_share_the_original_fingerprint(semantic, library, mode):
    source, _, actual = select_shader_source(
        semantic_shader(), "raw();", semantic, recompile_all=False, library_source=library,
    )
    assert actual == mode
    assert source == (None if mode == "unchanged-exact" else "edit();")


@pytest.mark.parametrize("raw,semantic", [
    ("raw_edit();", "readable();"), ("raw();", "another_edit();"),
])
def test_conflicting_standalone_edits_fail_even_in_research_mode(raw, semantic):
    with pytest.raises(ToolchainError, match="conflicting edits"):
        select_shader_source(
            semantic_shader(), raw, semantic, recompile_all=True, library_source="edit();",
        )


def test_recompile_all_can_compile_unmodified_library_files():
    assert select_shader_source(
        semantic_shader(), "raw();", "readable();", recompile_all=True,
        library_source="// standalone\nreadable();",
    ) == ("// standalone\nreadable();", "library", "research-library")
