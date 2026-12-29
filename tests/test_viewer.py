import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from shader_toolchain.export import export_library
from shader_toolchain.hlsl import SharedModule, render_factored_module, render_shared_module
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.viewer import _Module, _shared_sources


def payload(path, function):
    text = path.read_text(encoding="utf-8")
    assert text.startswith(function + "(") and text.endswith(");\n")
    return json.loads(text[len(function) + 1:-3])


def test_reader_uses_original_stage_signatures_and_embeds_exact_files(tmp_path):
    corpus = tmp_path / "corpus"
    (corpus / "semantic").mkdir(parents=True)
    (corpus / "dxbc").mkdir()
    variants = []
    compiler = D3DCompiler()
    for i, stage in enumerate(("vertex", "vertex", "pixel")):
        record = {
            "selector": f"SM_SHADER_{i:016X}", "stage": stage, "source_name": "demo",
            "entry_point": "shade", "defines": [stage.upper() + "_SHADER"],
            "semantic_hlsl_path": "semantic/demo.hlsl", "dxbc_path": f"dxbc/{i}.dxbc",
        }
        code = (
            "void shade(float4 p : POSITION, out float4 clip : SV_Position, "
            f"out float2 uv : TEXCOORD{i}) {{ clip = p; uv = p.xy; }}"
            if stage == "vertex" else
            "float4 shade(float4 p : SV_Position, float2 uv : TEXCOORD0) : SV_Target "
            "{ return float4(uv, 1, 1); }"
        )
        blob = compiler.compile_variant(code, record)
        (corpus / record["dxbc_path"]).write_bytes(blob)
        record["dxbc_sha256"] = hashlib.sha256(blob).hexdigest()
        record["hlsl"] = (
            "// SM_BINDINGS_BEGIN\n// SM_BINDINGS_END\n"
            "// </script><script>window.unwanted = true</script>\n" + code
        )
        variants.append(record)
    (corpus / "manifest.json").write_text(json.dumps({"shaders": variants}))
    (corpus / "semantic/demo.hlsl").write_text(render_factored_module("demo", variants))
    dest = tmp_path / "library"
    summary = export_library(corpus, dest, viewer=True)
    assert Path(summary["viewer"]) == dest / "index.html"
    for name in ("code.js", "viewer.js", "catalog.js", "viewer.css"):
        assert (dest / "_reader" / name).is_file()
        assert name in (dest / "index.html").read_text(encoding="utf-8")
    rows = payload(dest / "_reader/catalog.js", "loadShaderCatalog")
    module = dest / "_reader/module-demo.js"
    assert "<script>" not in module.read_text()
    data = payload(module, "loadShaderModule")
    first, second, pixel = (r["signature"] for r in rows)
    assert data["links"] == {str(first): [pixel], str(pixel): [first]}
    assert second != first
    for row in rows:
        sources = [[data["lines"][line] for line in file] for file in data["code"][row["selector"]]]
        for k, lines in zip(("source", "bindings"), sources):
            assert lines == (dest / row[k]).read_text().splitlines()
        assert sources[-2][0] == ("vs_5_0" if row["stage"] == "vertex" else "ps_5_0")
        assert any("signature:" in line for line in sources[-1])

    (corpus / variants[0]["dxbc_path"]).write_bytes(b"wrong blob")
    with pytest.raises(ToolchainError, match="hash differs"):
        export_library(corpus, tmp_path / "corrupt", viewer=True)
    assert not (tmp_path / "corrupt").exists()


def test_signature_interning_and_missing_writes():
    module = _Module()
    row = {"semantic": "UV", "index": 0, "component_type": 3, "register": 1, "mask": 3}
    vertex = {"outputs": [{**row, "read_write_mask": 14}]}
    pixel = {"inputs": [{**row, "read_write_mask": 3}]}
    a = module.signature("vertex", vertex)
    assert module.signature("vertex", vertex) == a
    assert module.signature("compute", {}) is None
    b = module.signature("pixel", pixel)
    assert b != a and module.links() == {}
    pixel["inputs"][0]["read_write_mask"] = 1
    c = module.signature("pixel", pixel)
    assert module.links() == {a: [c], c: [a]}


def test_shared_navigation_tracks_guards_across_nested_includes(tmp_path):
    inc = tmp_path / "include"
    inc.mkdir()
    (tmp_path / "one.hlsl").write_text(render_shared_module("one", """// SM_FEATURE_MODULE 1
#include "include/features.hlsl"
#if USE_FILTER
float read() { return filter(); }
#else
float read() { return 1; }
#endif
"""))
    (inc / "features.hlsl").write_text(
        '#if COUNT > 1\n#define USE_FILTER 1\n#include "filter.hlsl"\n#endif\n'
    )
    (inc / "filter.hlsl").write_text("float filter() { return 0; }\n")
    module = _Module()
    variants = [
        {"selector": "a", "defines": ["COUNT=1"]}, {"selector": "b", "defines": ["COUNT=2"]},
    ]
    root, features, helper = _shared_sources(module, SharedModule.read(tmp_path, "one"), variants)
    assert root["includes"] == {"include/features.hlsl": 1}
    assert features["includes"] == {"filter.hlsl": 2}
    assert helper["guards"] == [(1, 1, "01")]
    assert root["guards"] == [(8, 8, "01"), (10, 10, "10")]
    assert list(module.lines)[root["lines"][7]] == "float read() { return filter(); }"
    (inc / "filter.hlsl").write_text("#pragma warning(disable: 3206)\nfloat filter() { return 0; }")
    files = _shared_sources(module, SharedModule.read(tmp_path, "one"), variants)
    assert all(not f["guards"] for f in files)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_reader_diff_line_numbers_and_source_escaping():
    code = Path(__file__).parents[1] / "src/shader_toolchain/reader/code.js"
    subprocess.run(["node", "-"], input=code.read_text(encoding="utf-8") + r"""
const assert = require("node:assert/strict");
const before = ["a","b","b","c"];
const after = ["a","b","d","e","c"];
const rows = lineDiff(before, after);
assert.deepEqual(rows.filter(r=>r.kind!=="remove").map(r=>r.text), after);
assert.deepEqual(rows.filter(r=>r.kind!=="add").map(r=>r.text), before);
assert.equal(rows.at(-1).line, 5);
assert.equal(lineDiff([],after).length, 5);
const source = ['// <script>bad()</script>', 'float4 mainPS()', '{', '  return a < b && b > c;', '}'];
const symbols = symbolsIn(source, 0);
assert.deepEqual(symbols.get("mainPS"), {file:0, line:2});
const {html} = renderLines(source, null, symbols, false);
assert(!html.includes("<script>"));
assert(html.includes("&lt;script&gt;"));
assert(html.includes("&lt; b &amp;&amp; b &gt;"));
const lines = ["#if USE_A", "float f() { return 1; }", "#endif", "float f() { return 2; }"];
const files = [
  {lines: [0,1,2], guards:[[2,2,"10"]]},
  {lines: [3], guards:[[1,1,"01"]]},
];
assert.deepEqual(sharedSymbols(files,lines,4,0).get("f"), {file:4, line:2});
assert.deepEqual(sharedSymbols(files,lines,4,1).get("f"), {file:5, line:1});
""", check=True, encoding="utf-8")
