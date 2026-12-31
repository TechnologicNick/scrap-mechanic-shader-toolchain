import base64
import gzip
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import z3

from shader_toolchain.export import export_library
from shader_toolchain.hlsl import SharedModule, render_factored_module, render_shared_module
from shader_toolchain.proof.batch import Comparison, Source
from shader_toolchain.proof.solver import verify_bytecodes
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler
from shader_toolchain.viewer import _Module, _shared_sources
from shader_toolchain.viewer_diff import _instructions, _side, swap_sites


def payload(path, function):
    text = path.read_text(encoding="utf-8")
    assert text.startswith(function + "(") and text.endswith(");\n")
    return json.loads(text[len(function) + 1:-3])


def diff(directory, selector):
    row = payload(directory / f"_reader/diff/{selector[10:]}.js", "loadShaderDiff")
    assert row["id"] == selector[10:]
    return json.loads(gzip.decompress(base64.b64decode(row["gzip"])))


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
    for name in (
        "code.js", "source.js", "names.js", "diff.js", "trace.js", "binary.js", "words.js", "execute.js",
        "lift.js", "layout.js", "check.js", "local.js",
        "check-library.js", "summary.js", "swaps.js", "viewer.js", "catalog.js", "viewer.css",
        "probes.js", "devices.js", "packing.js",
    ):
        assert (dest / "_reader" / name).is_file()
        assert name in (dest / "index.html").read_text(encoding="utf-8")
    rows = payload(dest / "_reader/catalog.js", "loadShaderCatalog")
    assert payload(dest / "_reader/swaps.js", "loadShaderSwaps") == {"lines": [], "sites": {}}
    assert payload(dest / "_reader/devices.js", "loadDeviceProbes") is None
    assert not (dest / "fp32-probes.zip").exists()
    assert summary["statuses"] == {"dxbc-exact": 3}
    assert json.loads(Path(summary["report"]).read_bytes())["summary"]["unresolved"] == 0
    module = dest / "_reader/module-demo.js"
    assert "<script>" not in module.read_text()
    data = payload(module, "loadShaderModule")
    first, second, pixel = (r["signature"] for r in rows)
    assert data["links"] == {str(first): [pixel], str(pixel): [first]}
    assert second != first
    for row in rows:
        item = diff(dest, row["selector"])
        assert item["record"]["status"] == row["validation"] == "dxbc-exact"
        assert item["original"] == item["rebuilt"]
        assert base64.b64decode(item["rebuilt"]["binary"]) == compiler.compile_variant(item["input"], row)
        assert item["query"] == ""
        sources = [[data["lines"][line] for line in file] for file in data["code"][row["selector"]]]
        assert item["sourceMap"]["points"] and item["sourceMap"]["extraNops"] == 0
        assert row["hasSourceMap"]
        for offset, file, line, *_ in item["sourceMap"]["points"]:
            assert offset in item["rebuilt"]["offsets"]
            assert sources[file][line - 1].strip()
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
const globals = symbolsIn(["cbuffer Params", "{", "  float4 color;", "  Frame frames[5];", "}",
  "void f()", "{", "  float local;", "}"], 1);
assert.deepEqual(globals.get("color"), {file:1, line:3});
assert.deepEqual(globals.get("frames"), {file:1, line:4});
assert(!globals.has("local"));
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


def test_viewer_recompiles_an_edit_hidden_by_decimal_disassembly(tmp_path):
    root, dest = tmp_path / "corpus", tmp_path / "library"
    (root / "dxbc").mkdir(parents=True)
    (root / "semantic").mkdir()
    row = {
        "selector": "SM_SHADER_ABCDEF0123456789", "source_name": "demo", "stage": "pixel",
        "entry_point": "shade", "defines": [], "semantic_hlsl_path": "semantic/demo.hlsl",
        "semantic_module_kind": "shared", "dxbc_path": "dxbc/one.dxbc",
    }
    source = (
        "// SM_BINDINGS_BEGIN\n// SM_BINDINGS_END\n"
        "float shade(): SV_Target { return asfloat(0x3f800000u); }"
    )
    compiler = D3DCompiler()
    original = compiler.compile_variant(source, row)
    (root / row["dxbc_path"]).write_bytes(original)
    row["dxbc_sha256"] = hashlib.sha256(original).hexdigest()
    (root / "manifest.json").write_text(json.dumps({"shaders": [row]}))
    path = root / row["semantic_hlsl_path"]
    path.write_text(render_shared_module("demo", source.replace("0000u", "0001u")))
    assert export_library(root, dest, viewer=True)["unresolved"] == 1
    item = diff(dest, row["selector"])
    record = item["record"]
    assert record["status"] == "inconclusive" and record["countermodel"]["mismatches"]
    difference, = record["countermodel"]["differences"]
    assert (difference["left"]["word"], difference["right"]["word"]) == ("0x3f800000", "0x3f800001")
    assert record["changed_chunks"] == ["SHEX"]
    assert record["source_sha256"] == hashlib.sha256(item["input"].encode()).hexdigest()
    a, b = [item[name]["listing"] for name in ("original", "rebuilt")]
    assert a != b and [line[0] for line in a] == [line[0] for line in b]
    solver = z3.Solver()
    solver.from_string(item["query"])
    assert solver.check() == z3.sat

    path.write_text(render_shared_module("demo", source.replace("asfloat", "missing")))
    failure = tmp_path / "failure"
    assert export_library(root, failure, viewer=True)["statuses"] == {"compile-error": 1}
    item = diff(failure, row["selector"])
    assert item["rebuilt"] is None and item["query"] == ""
    assert "missing" in item["record"]["reason"]


def test_multiline_constants_and_unrecognized_disassembly_layouts():
    example = "ps_5_0\ndcl_immediateConstantBuffer { { 1, 0, 0, 0 },\n { 2, 0, 0, 0 } }\nret\n"
    assert len(_instructions(example)) == 3
    c = D3DCompiler()
    code = c.compile("float main():SV_Target {return 1;}", "main", "ps_5_0")
    side = _side(code, c, "unknown format")
    assert side["listing"] == []
    offset, size = side["chunks"]["SHEX"]
    assert code[offset-8:offset-4] == b"SHEX" and len(code[offset:offset+size]) == size
    assert side["offsets"][:2] == [0, 2]


def test_swap_sites_count_each_equation_and_do_not_map_original_side_sites():
    compiler = D3DCompiler()
    lines = ["float2 main(nointerpolation float4 v:TEXCOORD):SV_Target", "{"]
    sources = ["\n".join([*lines, f"    return {expr};", "}"]) for expr in ("v.xy*v.zw", "v.zw*v.xy")]
    a, b = [compiler.compile(code, "main", "ps_5_0", skip_optimization=True) for code in sources]
    evidence = verify_bytecodes(a, b)
    assert evidence.record["symmetry_instances"] == {"mul": 2}
    files = {"source.hlsl": sources[1]}
    item = Comparison(Source({}, a, sources[1], files), b, evidence)
    data = {}
    [(op, line, count, value)] = swap_sites(item, data)
    assert (op, line, count) == ("mul", -2, 2)
    assert f"symmetry of mul at {value}," in evidence.smt2
    item.locations = {"points": [[offset, 0, 3] for offset in _side(b, compiler)["offsets"]]}
    assert swap_sites(item, data) == [("mul", 0, 2, value)]
    assert data == {"return v.zw*v.xy;": 0}
    evidence.smt2 = evidence.smt2.replace("; rebuilt DWORD", "; original DWORD")
    assert swap_sites(item, data) == [("mul", -1, 2, value)]
    evidence.record["symmetry_instances"] = {"mul": 1}
    with pytest.raises(ValueError, match="counts differ"):
        swap_sites(item, data)


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_reader_indexes_rebuilt_source_and_follows_only_unambiguous_shared_lines():
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader"
    code = "\n".join((reader / name).read_text(encoding="utf-8") for name in ("code.js", "source.js", "diff.js"))
    subprocess.run(["node", "-"], input=code + r"""
const assert = require("node:assert/strict");
const lines = ['return x < y && y > z; // "text"', '{', 'return y;', 'return x;', 'return z;'];
const refs = indexLocations([
  [2,0,1,'r0.x <- color.x'], [3,0,1], [4,0,2], [6,1,1], [7,0,1], [9,1,2], [10,0,0], [11,3,2]
], [lines, ['return 2;']], [0,2,3,4,6,9,10,11]);
assert.equal(refs.size, 4);
assert.deepEqual(refs.get(2).group, [2,3]);
assert.equal(refs.get(3).index, 1);
const html = sourceButton(refs.get(2));
assert(html.includes("&quot;text&quot;") && html.includes("&lt;") && html.includes("&amp;&amp;"));
const rows = [...refs].map(([,source]) => [{text:"return"}, {text:"mul", source}]);
assert.deepEqual(searchRows(rows, "CoLoR", "source"), [{index: 0, cells: [1]}]);
assert.deepEqual(searchRows(rows, "0:L1", "source").map(r => r.index), [0,1]);
assert.deepEqual(searchRows(rows, "L1", "source").map(r => r.index), [0,1,3]);
assert.deepEqual(searchRows(rows, "1:L1", "source").map(r => r.index), [3]);
assert.deepEqual(searchRows(rows, "mul", "source"), []);
const data = {lines, code:{v:[[0,1,2,3],[3,4],[4],[4]]}, shared:[
  {lines:[0,1,2,3], guards:[[1,1,"10"]]}, {lines:[2,0,4], guards:[[2,2,"01"]]},
]};
const link = sharedLineLinks(data, {selector:"v",column:0});
assert.deepEqual(link(false, 0, 1), {file:0, line:1});
assert.deepEqual(link(true, 0, 1), {file:0, line:1});
assert.deepEqual(link(true, 1, 3), {file:1, line:2});
assert.equal(link(true, 1, 2), undefined); // inactive
assert.equal(link(false, 0, 2), undefined); // brace
assert.equal(link(false, 0, 3), undefined); // repeated in shared
assert.equal(link(true, 0, 4), undefined); // repeated in standalone
assert.deepEqual(sharedLineLinks(data, {selector:"v",column:1})(false, 0, 1), {file:1,line:2});
""", check=True, encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_named_operands_follow_physical_swizzles_and_nested_cbuffer_offsets():
    compiler = D3DCompiler()
    code = compiler.compile("""
struct Settings { float2 scale; float weight; };
cbuffer Projection : register(b3) {
    float2 shift;
    float2 speed;
    Settings layers[3];
    column_major float2x3 rotation;
    row_major float2x3 frame;
}
Texture2D<float4> tAlbedo : register(t2);
SamplerState Linear : register(s1);
float4 main(float2 uv : TEXCOORD2) : SV_Target {
    float2 p = uv * layers[1].scale + shift * speed;
    return tAlbedo.Sample(Linear, p) * layers[1].weight + rotation[1][2] * frame[1][1];
}
""", "main", "ps_5_0")
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader"
    script = "\n".join(
        (reader / name).read_text(encoding="utf-8") for name in ("code.js", "names.js", "diff.js")
    ) + "\nconst side = " + json.dumps(_side(code, compiler)) + r""";
const assert = require("node:assert/strict");
side.bytes = Uint8Array.from(Buffer.from(side.binary, "base64"));
const names = text => operandNames(side, text);
assert.equal(names("sample r0.xy, v0.xyxx, t2.xyzw, s1"),
  "v0.xy → TEXCOORD2 · t2 → tAlbedo · s1 → Linear");
assert.equal(names("cb3[0].zwzz"), "cb3[0].zw → speed");
assert.equal(names("cb3[0].xwxx"), "cb3[0].x → shift · cb3[0].w → speed");
assert.equal(names("cb3[2].xzxx"), "cb3[2].x → layers[1].scale · cb3[2].z → layers[1].weight");
assert.equal(names("cb3[6].y"), "cb3[6].y → rotation column 2");
assert.equal(names("cb3[8].y"), "cb3[8].y → frame row 1");
assert.equal(names("mov o0.xyzw, cb3[r2.w + 1].xyzw"), "o0 → SV_Target0 · cb3 → Projection");
assert.equal(names("dcl_constantbuffer CB3[9], immediateIndexed"), "cb3 → Projection");
assert.equal(names("r12.x, t20, cb3[3].w"), "cb3 → Projection"); // padding
const plain = displayRows(side, side, "asm");
const named = displayRows(side, side, "names");
assert.deepEqual(named.map(r => r[0].key), plain.map(r => r[0].key));
assert.deepEqual(changes(named), []);
assert.ok(searchRows(named, "layers[1].weight", "rebuilt").length);
assert.equal(searchRows(plain, "layers[1].weight", "rebuilt").length, 0);
const truncated = {...side, chunks: {RDEF: [0, 7]}};
assert.equal(operandNames(truncated, "cb3[0].x"), "");
"""
    subprocess.run(["node", "-"], input=script, check=True, encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_reopening_evidence_before_a_queued_close_keeps_new_downloads_alive():
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader/diff.js"
    script = reader.read_text(encoding="utf-8") + r"""
const assert = require("node:assert/strict");
const elements = {}, revoked = [];
const $ = id => elements[id] ??= {};
const URL = {revokeObjectURL: href => revoked.push(href)};
const location = {hash:"#F58063BE2BA112C2/diff/layout/cases"};
const history = {replaceState: (_, title, url) => { location.hash = url; }};
const initSource = () => {};
let href = "first";
$("downloads").querySelectorAll = () => [{href}];
$("downloads").replaceChildren = () => { href = null; };
initDiff();
clearDownloads();
assert.deepEqual(revoked, ["first"]);
href = "second";
$("evidence").open = true;
$("evidence").onclose();
assert.equal(href, "second");
assert.equal(location.hash, "#F58063BE2BA112C2/diff/layout/cases");
$("evidence").open = false;
$("evidence").onclose();
assert.equal(location.hash, "#F58063BE2BA112C2/diff/layout");
assert.deepEqual(revoked, ["first", "second"]);
assert.equal(href, null);
"""
    subprocess.run(["node", "-"], input=script, check=True, encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_reader_traces_a_real_obligation_and_premise_to_both_token_streams():
    compiler = D3DCompiler()
    a, b = [
        compiler.compile(
            "float main(nointerpolation float2 v:TEXCOORD):SV_Target {return " + expr + ";}",
            "main", "ps_5_0", skip_optimization=True,
        ) for expr in ("v.x*v.y", "v.y*v.x")
    ]
    evidence = verify_bytecodes(a, b)
    assert evidence.record["status"] == "conditional"
    ordered = verify_bytecodes(a, b, ordered_only=True)
    assert ordered.record["status"] == "inconclusive"
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader/trace.js"
    script = reader.read_text(encoding="utf-8") + "\nconst data = " + json.dumps({
        "original": _side(a, compiler), "rebuilt": _side(b, compiler), "query": evidence.smt2,
        "strict": {"record": ordered.record, "query": ordered.smt2},
    }) + r""";
const assert = require("node:assert/strict");
const strict = traceGraph(data.strict.query);
const [model] = modelDifferences(strict, data.strict.record);
assert.equal(model.title, "Operands reversed");
assert.deepEqual(model.names, strict.goals[model.pair.index].names);
for (const node of [model.pair.left, model.pair.right]) {
  assert.deepEqual(strict.values.get(node.name).site, {side: node.side, offset: node.offset});
}
assert.deepEqual(modelDifferences(strict, {status:"inconclusive", countermodel:{}}), []);
assert.deepEqual(modelDifferences(strict, {status:"proved"}), []);
model.pair.index = 1234;
assert.deepEqual(modelDifferences(strict, data.strict.record), []);
const graph = traceGraph(data.query);
const {goals, premises, values} = graph;
assert.equal(premises.length, 1);
assert.equal(premises[0].op, "mul");
assert.equal(premises[0].equality, "(= (f_mul $input_v0.x $input_v0.y) (f_mul $input_v0.y $input_v0.x))");
assert.equal(goals.length, 2);
assert.equal(goals[0].label, "output SV_TARGET0.x");
assert.deepEqual(goals[0].names, premises[0].names);
for (const [i, side] of ["original", "rebuilt"].entries()) {
  const {site, expression} = values.get(goals[0].names[i]);
  assert.equal(site.side, side);
  const index = data[side].offsets.indexOf(site.offset);
  const here = traceSite(graph, side + "/" + site.offset);
  assert.deepEqual(here.definitions[0].names, [goals[0].names[i]]);
  assert.deepEqual(here.goals, [goals[0]]);
  assert.deepEqual(here.premises, [premises[0]]);
  assert.match(data[side].listing[index][0], /mul /);
  assert.equal(expression, i ? "(f_mul $input_v0.x $input_v0.y)" : "(f_mul $input_v0.y $input_v0.x)");
}
const check = traceGraph(`; original DWORD 2
(define-fun v1 () W (bvneg #x00000000))
; original DWORD 5
(define-fun v10 () W (bvneg #x00000001))
; join
(define-fun v11 () W (bvor v10 #x00000002))
  (distinct v11 v10) ; other
  (distinct v1 v11) ; mine`);
assert.deepEqual(traceSite(check, "original/2").goals.map(v => v.label), ["mine"]);
const rows = expressionRows(graph, data);
assert.equal(rows.length, 1);
const [[a,b]] = rows;
assert.equal(a.id, b.id);
assert.equal(a.text, "e1 = (f_mul $input_v0.y $input_v0.x)");
assert.equal(b.text, "e1 = (f_mul $input_v0.x $input_v0.y)");
assert.notEqual(a.key, b.key);
assert.match(a.location, /mul /);
assert.equal(a.name, goals[0].names[0]);
assert.equal(b.name, goals[0].names[1]);
const refs = traceReferences(graph);
assert.equal(refs.get(a.name), refs.get(b.name));
const ordered = traceReferences(graph, true);
assert.notEqual(ordered.get(a.name), ordered.get(b.name));
const args = name => graph.values.get(name).expression.match(/\$input_[^\s()]+/g);
assert.deepEqual(traceLinks(refs, args(a.name), args(b.name)), [[1,0],[1,0]]);
assert.deepEqual(traceLinks(ordered, [a.name], [b.name]), [[],[]]);
const scheduled = traceGraph(`; original DWORD 2
(declare-const $phi_a W)
(define-fun v1 () W (bvneg $phi_a))
(define-fun v2 () W (bvnot $phi_a))
(define-fun v3 () W (bvor v1 v2))
; rebuilt DWORD 2
(declare-const $phi_b W)
(define-fun v4 () W (bvnot $phi_a))
(define-fun v5 () W (bvneg $phi_a))
(define-fun v6 () W (bvneg $phi_b))
(define-fun v7 () W (bvor v5 v4))
(define-fun v8 () W (bvnot $phi_a))`);
const paired = expressionRows(scheduled, data);
assert.deepEqual(paired.map(([a,b]) => [a?.name,b?.name]), [
  ["v1","v5"], ["v2","v4"], ["v3","v7"], [undefined,"v6"], [undefined,"v8"],
]);
assert.notEqual(paired[3][1].id, paired[0][0].id);
assert.equal(paired[2][0].key, paired[2][1].key);
const matched = traceLinks(traceReferences(scheduled), ["v1","v2","v2"], ["v4","v8","v5"]);
assert.deepEqual(matched, [[2,0,1],[1,2,0]]);
assert.deepEqual(traceLinks(traceReferences(scheduled), ["v1"], ["v6"]), [[],[]]);
assert.deepEqual(traceLinks(refs, ["$input_v0.x","$input_v0.x"], ["$input_v0.x"]), [[0],[0]]);
"""
    subprocess.run(["node", "-"], input=script, check=True, encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_packed_views_distinguish_compiler_status_and_cache_identity():
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader"
    script = (reader / "packing.js").read_text(encoding="utf-8") + r"""
const assert = require("node:assert/strict");
const row = {validation: "conditional", restored: {status: "program-exact"},
  packed: {fxc: false, restored: true}};
assert.equal(activeValidation(row, false, false), "conditional");
assert.equal(activeValidation(row, false, true), "conditional");
assert.equal(activeValidation(row, true, false), "program-exact");
assert.equal(activeValidation(row, true, true), "dxbc-exact");
assert.equal(activeValidation({validation: "dxbc-exact", packed: {fxc: false}}, false, true), "program-exact");
assert.equal(activeValidation({validation: "unconfirmed", packed: {fxc: true}}, false, true), "unconfirmed");
assert.equal(hasOutput({packed: {fxc: true}}, true, true), false);
assert.equal(hasOutput({packed: {fxc: false}}, false, true), true);
assert.equal(hasOutput({}, false, true), false);
assert.equal(outputMode(true, true), "packed-restored");
"""
    subprocess.run(["node", "-"], input=script, check=True, encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_register_diff_preserves_each_instruction_even_with_repeated_writes():
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader"
    script = (reader / "diff.js").read_text(encoding="utf-8") + r"""
const assert = require("node:assert/strict");
function side(words) {
  const bytes = new Uint8Array(new Uint32Array([0,...words]).buffer);
  return {bytes, offsets:[0,1,2,3,4], listing:[], program:"SHEX", chunks:{SHEX:[0,bytes.length]}};
}
const a = side([54,56,56,54]), b = side([56,56,54,54]);
for (const [left, right, original, rebuilt] of [[a,b,1,3],[b,a,3,1]]) {
  const detail = {summary:{kind:"move",original,rebuilt,crossed:2}, edits:[{writes:["o6.z"]}]};
  const rows = registerRows(left, right, detail);
  assert.deepEqual(changes(rows), [1,4]);
  assert.match(registerSummary(detail), original === 1 ? /2 instructions later/ : /2 instructions earlier/);
  for (const [i, stream] of [left,right].entries()) {
    const column = rows.map(pair => pair[i]).filter(Boolean);
    assert.deepEqual(column.map(row => row.offset), stream.offsets);
    assert.deepEqual(column.filter(row => row.annotation).map(row => row.offset), [i ? rebuilt : original]);
    assert.equal(column.at(-1).annotation, "");
  }
}
const edit = {original:2, rebuilt:2, reads:[["r0.x","r0.y"]], writes:[["r1.z","r1.w"]]};
const rows = registerRows(a, side([54,57,56,54]), {summary:{kind:"temporary-lanes"},edits:[edit]});
assert.deepEqual(changes(rows), [2]);
assert.deepEqual(rows[2].map(row => row.annotation), ["Read r0.x  ·  Write r1.z", "Read r0.y  ·  Write r1.w"]);
assert.deepEqual(searchRows(rows, "r1.w", "both"), [{index:2,cells:[1]}]);
const copy = {summary:{kind:"self-copy", rebuilt:3, component:"r0.z"}, edits:[{producer:1}]};
const extra = side([54,56,54,56,54]);
extra.offsets.push(5);
const compared = registerRows(a, extra, copy);
assert.deepEqual(changes(compared), [2]);
assert.equal(compared[2][0], undefined);
assert.match(compared[2][1].annotation, /Read and write r0.z.*DWORD 1/);
assert.match(compared[0][1].annotation, /Last write of r0.z/);
assert.match(registerSummary(copy), /copies r0.z to itself/);
const masks = {summary:{kind:"guarded", temporaries:[8,9], cases:4},
  edits:[{original:2, rebuilt:2, outputs:["r0.x","r0.y"], length:2,
          guards:["r4.x","r4.y"], rows:[{},{},{},{}]}]};
const maskRows = registerRows(side([104,54,1,62]), side([104,60,54,62]), masks);
assert.equal(maskRows[0][0].annotation, "8 temporary registers");
assert.equal(maskRows[0][1].annotation, "9 temporary registers");
assert.equal(maskRows[1][0].annotation, maskRows[1][1].annotation);
assert.match(maskRows[1][0].annotation, /r0.x, r0.y.*4 mask combinations.*2 instructions/);
assert.match(registerSummary(masks), /4 mask combinations.*8 → 9/);
"""
    subprocess.run(["node", "-"], input=script, check=True, encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_proof_summary_keeps_module_counts_disjoint_and_sorts_missing_results_as_zero():
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader"
    script = (reader / "summary.js").read_text(encoding="utf-8") + r"""
const assert = require("node:assert/strict");
const rows = [
  {source_name:"main_part", validation:"proved"},
  {source_name:"main_particles", validation:"conditional"},
  {source_name:"main_part", validation:"conditional"},
  {source_name:"post", validation:"compile-error"},
];
const result = summaryRows(rows, "total", false);
assert.deepEqual(result.map(r => [r.name, r.total]), [["main_part", 2], ["main_particles", 1], ["post", 1]]);
assert.deepEqual(result[0], {name:"main_part", total:2, proved:1, conditional:1});
assert.equal(summaryRows(rows, "compile-error", false)[0].name, "post");
assert.equal(summaryRows(rows, "conditional", true)[0].name, "post");
assert.deepEqual(summaryRows([], "name", false), []);
assert.equal(changeCategory(rows[0]), "other-proof");
assert.equal(changeCategory(rows[1]), "");
assert.equal(changeCategory({validation:"dxbc-exact"}), "");
assert.equal(changeCategory({validation:"proved",layout:"temporary-lanes"}), "temporary-lanes");
assert.equal(changeFilter(changeCategory({validation:"proved",layout:"move"})), "independent-move");
assert.equal(changeFilter(changeCategory({validation:"proved",layout:"guarded"})), "guarded");
assert.equal(summaryHash("layout", "main_part", "", ""), "#summary/layout?q=main_part");
assert.equal(summaryScope(rows, "main_part", "", false).length, 2);
assert.equal(summaryScope(rows, "main_part", "", true).length, 2);
assert.equal(summaryScope(rows, "main_pa", "", false).length, 3);
assert.equal(summaryScope(rows, "x * y", "", true).length, rows.length);
assert.deepEqual(summaryScope([{source_name:"main_part",stage:"vertex"}], "main", "pixel", false), []);
assert.equal(summaryHash("modules", "", "", ""), "#summary");
assert.equal(summaryHash("restored", "main_part", "pixel", ""), "#summary/restored?q=main_part&stage=pixel");
assert.equal(summaryState("#001E5808A29B1553/diff/restored"), null);
const link = summaryHash("swaps", "x + y & z", "vertex", "symmetric-add");
assert.deepEqual(summaryState(link), {mode:"swaps", query:"x + y & z", stage:"vertex", rule:"symmetric-add"});
const selected = [
  {id:"a",source_name:"main_part"}, {id:"b",source_name:"main_part"}, {id:"c",source_name:"main_light"},
];
const index = {lines:["return x * y;", "z += 1;"], sites: {
  a:[["mul",0,3,"v21"],["add",1,1,"v40"]],
  b:[["mul",0,2,"v2"],["mul",-1,3,"v11"]],
  c:[["mul",0,2,"v2"]],
}};
const swaps = swapGroups(selected, "", "", index);
assert.equal(swaps.groups.length, 4);
assert.equal(swaps.groups[0].count, 5);
assert.equal(swaps.groups[0].examples[1].value, "v2");
assert.deepEqual([swaps.total,swaps.mapped,swaps.variants], [11,8,3]);
assert.equal(swapGroups(selected, "symmetric-mul", "main_part", index).total, 8);
assert.equal(swapGroups(selected, "", "x * y", index).total, 7);
assert.equal(swapGroups(selected, "symmetric-add", "main_light", index).variants, 0);
"""
    subprocess.run(["node", "-"], input=script, check=True, encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline UI helpers")
def test_reader_aligns_program_words_and_highlights_an_invisible_literal_change():
    reader = Path(__file__).parents[1] / "src/shader_toolchain/reader"
    code = "\n".join((reader / name).read_text(encoding="utf-8") for name in ("code.js", "diff.js"))
    subprocess.run(["node", "-"], input=code + r"""
const assert = require("node:assert/strict");
const side = last => ({
  bytes: new Uint8Array([80,0,0,0, 4,0,0,0, 54,0,0,2, last,0,128,63]),
  chunks: {SHEX: [0,16]}, program: "SHEX", offsets: [0,2],
  listing: [["ps_5_0"], ["mov r0.x, l(1.000000)", "mov r0.x, l(0x3f80000" + last + ")"]]
});
for (const mode of ["asm", "hex", "words"]) {
  const rows = displayRows(side(0), side(1), mode, "");
  assert.deepEqual(changes(rows), [1]);
  assert.deepEqual(searchRows(rows, "3F800001", "both"), [{index: 1, cells: [1]}]);
  assert.deepEqual(searchRows(rows, "3f800001", "original"), []);
  assert.deepEqual(searchRows(rows, "@3", "both"), [{index: 1, cells: [0, 1]}]);
  assert.deepEqual(searchRows(rows, "@4", "rebuilt"), []);
  const html = diffHTML(rows, mode, true);
  assert(html.includes("<mark>"));
  assert(html.includes("3f800001"));
  assert.deepEqual(changes(displayRows(side(1), side(1), mode, "")), []);
}
assert.equal(displayRows(side(0), side(1), "container", "SHEX").length, 1);
assert.deepEqual(changes(displayRows(side(0), side(1), "container", "SHEX")), [0]);
assert(!markedPair("<script>", "a&b").join("").includes("<script>"));
const operand = (key, op) => ({key, op, text:key, line:0});
const a = Array.from({length: 35}, (_, i) => operand("a"+i, i));
const b = [operand("new", 36), ...a.slice(0, 10), operand("changed", 10), ...a.slice(11, 34)];
const rows = alignRows(a, b);
assert.deepEqual(rows.flatMap(r=>r[0] || []), a);
assert.deepEqual(rows.flatMap(r=>r[1] || []), b);
assert.deepEqual(changes(rows), [0,11,35]);
assert(diffHTML(rows, "asm", true).includes("unchanged lines"));
""", check=True, encoding="utf-8")
