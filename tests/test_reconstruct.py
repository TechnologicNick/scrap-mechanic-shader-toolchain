import hashlib
import json

import pytest

from shader_toolchain.hlsl import HlslFormatError, module_variants
from shader_toolchain.reconstruct import (
    ToolchainError,
    _assembly_fallback,
    _supports_migoto,
    normalize_3dmigoto,
    output_digest,
    render_module,
    run_dx_decompiler,
    verify_output,
)
from shader_toolchain.sbc import D3DCompiler


def test_min_precision_has_a_reproducible_raw_listing_and_separate_backend():
    compiler = D3DCompiler()
    src = "float main(float2 v:TEXCOORD):SV_Target { min16float x=v.y; return x*x; }"
    code = compiler.compile(src, "main", "ps_5_0")
    assert not _supports_migoto(code)
    assert _supports_migoto(compiler.compile(src.replace("min16float", "float"), "main", "ps_5_0"))
    text = _assembly_fallback(compiler, code)
    assert "{min16f}" in text and "\x00" not in text
    assert text == _assembly_fallback(compiler, code)
    key = "SM_SHADER_1234567890ABCDEF"
    raw = render_module("test", [
        dict(selector=key, defines=["HALF"], stage="pixel", entry_point="main", hlsl=text)
    ])
    assert text in module_variants(raw, {key: ["HALF"]})[key]


@pytest.mark.parametrize("data", [b"", b" \n", b"\xef\xbb\xbf\x00"])
def test_empty_fallback_is_not_counted_as_hlsl(tmp_path, monkeypatch, data):
    class Process:
        stdout = stderr = ""

    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: Process())
    tool, output = tmp_path / "decompiler", tmp_path / "fallback.hlsl"
    tool.touch()
    output.write_bytes(data)
    assert not run_dx_decompiler(tool, tmp_path / "program.dxbc", output)[0]


def test_normalize_3dmigoto_is_stable_and_repairs_compute_signature() -> None:
    source = """// ---- Created with 3Dmigoto v1.4.9 on an unstable date

void main)
{
  uint x = vThreadGroupID.x + vThreadIDInGroup.x;
}
"""
    assembly = "dcl_thread_group 8, 4, 2"

    normalized = normalize_3dmigoto(source, assembly, "mainCS")

    assert "unstable date" not in normalized
    assert "// Lifted with 3Dmigoto v1.4.9" in normalized
    assert "[numthreads(8, 4, 2)]" in normalized
    assert "void mainCS(uint3 vThreadGroupID : SV_GroupID, " in normalized
    assert "uint3 vThreadIDInGroup : SV_GroupThreadID)" in normalized


def test_render_module_uses_one_selector_branch_per_variant() -> None:
    variants = [
        {
            "selector": "SM_SHADER_000000000000000A",
            "shader_key": "0x000000000000000a",
            "stage": "pixel",
            "entry_point": "mainPS",
            "descriptor": "example:mainPS  PIXEL_SHADER",
            "lift_status": "lifted",
            "backend": "3dmigoto",
            "defines": ["PIXEL_SHADER"],
            "hlsl": "float shared;\nvoid mainPS() {}\nfloat tail;\n",
        },
        {
            "selector": "SM_SHADER_000000000000000B",
            "shader_key": "0x000000000000000b",
            "stage": "vertex",
            "entry_point": "mainVS",
            "descriptor": "example:mainVS  VERTEX_SHADER",
            "lift_status": "lifted",
            "backend": "3dmigoto",
            "defines": ["VERTEX_SHADER", "GROUP_SIZE_X=8"],
            "hlsl": "float shared;\nvoid mainVS() {}\nfloat tail;\n",
        },
    ]

    result = render_module("example", variants)

    assert result.count("float shared;") == 1
    assert result.count("float tail;") == 1
    assert "defined(PIXEL_SHADER)" in result
    assert "#define GROUP_SIZE_X 8" in result
    definitions = {
        "SM_SHADER_000000000000000A": ["PIXEL_SHADER"],
        "SM_SHADER_000000000000000B": ["VERTEX_SHADER", "GROUP_SIZE_X=8"],
    }
    expanded = module_variants(result, definitions)
    assert "void mainPS() {}" in expanded["SM_SHADER_000000000000000A"]
    assert "void mainVS() {}" in expanded["SM_SHADER_000000000000000B"]

    bad_condition = result.replace(
        "#if defined(PIXEL_SHADER) // SM_SELECT:",
        "#if defined(VERTEX_SHADER) // SM_SELECT:",
        1,
    )
    with pytest.raises(HlslFormatError, match="expression disagrees"):
        module_variants(bad_condition, definitions)

    bad_bridge = result.replace("#define PIXEL_SHADER 1", "#define PIXEL_SHADER 0")
    with pytest.raises(HlslFormatError, match="bridge differs"):
        module_variants(bad_bridge, definitions)


def test_verify_output_checks_manifest_and_is_deterministic(tmp_path) -> None:
    output = tmp_path / "output"
    hlsl = output / "hlsl"
    hlsl.mkdir(parents=True)
    (hlsl / "example.hlsl").write_text(
        "#if defined(SM_SHADER_A)\n#endif\n", encoding="utf-8"
    )
    manifest = {
        "summary": {"module_count": 1, "shader_count": 1},
        "shaders": [
            {"source_name": "example", "selector": "SM_SHADER_A"}
        ],
    }
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    result = verify_output(output, expected_modules=1)

    assert result["module_count"] == 1
    assert result["shader_count"] == 1
    assert result["digest_sha256"] == output_digest(output)


def test_verify_output_rejects_missing_selector(tmp_path) -> None:
    output = tmp_path / "output"
    (output / "hlsl").mkdir(parents=True)
    (output / "hlsl" / "example.hlsl").write_text("// empty\n", encoding="utf-8")
    manifest = {
        "summary": {"module_count": 1, "shader_count": 1},
        "shaders": [{"source_name": "example", "selector": "SM_SHADER_A"}],
    }
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ToolchainError, match="shader selectors are missing"):
        verify_output(output, expected_modules=1)


def test_verify_output_checks_exact_dxbc_sidecar(tmp_path) -> None:
    output = tmp_path / "output"
    (output / "hlsl").mkdir(parents=True)
    (output / "dxbc").mkdir()
    (output / "hlsl" / "example.hlsl").write_text(
        "#if defined(SM_SHADER_A)\n#endif\n", encoding="utf-8"
    )
    bytecode = b"DXBC example"
    (output / "dxbc" / "a.dxbc").write_bytes(bytecode)
    manifest = {
        "summary": {"module_count": 1, "shader_count": 1},
        "shaders": [
            {
                "source_name": "example",
                "selector": "SM_SHADER_A",
                "dxbc_path": "dxbc/a.dxbc",
                "dxbc_sha256": hashlib.sha256(bytecode).hexdigest(),
            }
        ],
    }
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    verify_output(output, expected_modules=1)
    (output / "dxbc" / "a.dxbc").write_bytes(b"corrupt")

    with pytest.raises(ToolchainError, match="DXBC sidecars are missing or corrupt"):
        verify_output(output, expected_modules=1)
