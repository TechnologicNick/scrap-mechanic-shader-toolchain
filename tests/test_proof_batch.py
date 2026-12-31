"""End-to-end source selection, proof replay and failure reporting."""

import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest
import z3

from shader_toolchain.build import _pack, serialize_cache, serialize_payload
from shader_toolchain.cli import main
from shader_toolchain.dxbc import parse
from shader_toolchain.export import export_library
from shader_toolchain.hlsl import hlsl_token_sha256, render_shared_module
from shader_toolchain.materialize import expand_semantic_records
from shader_toolchain.proof.batch import prove_corpus
from shader_toolchain.proof.replay import replay
from shader_toolchain.reconstruct import ToolchainError
from shader_toolchain.sbc import D3DCompiler


@pytest.fixture
def demo(tmp_path):
    root = tmp_path / "corpus"
    (root / "semantic").mkdir(parents=True)
    (root / "dxbc").mkdir()
    source = """// SM_BINDINGS_BEGIN
// SM_BINDINGS_END
float shade(nointerpolation float2 p : TEXCOORD) : SV_Target {
#ifdef SWAP
    return p.y * p.x;
#else
    return p.x * p.y;
#endif
}"""
    file = root / "semantic/demo.hlsl"
    file.write_text(render_shared_module("demo", source))
    rows = [{
        "selector": f"SM_SHADER_{n:016X}", "stage": "pixel", "entry_point": "shade",
        "source_name": "demo", "defines": ["PIXEL_SHADER", *(["SWAP"] if n == 11 else [])],
        "semantic_hlsl_path": "semantic/demo.hlsl", "semantic_module_kind": "shared",
        "dxbc_path": f"dxbc/{n}.dxbc",
    } for n in (10, 11)]
    compiler = D3DCompiler()
    expanded = expand_semantic_records(root, rows)
    for row in rows:
        code = compiler.compile_variant(source, row)
        (root / row["dxbc_path"]).write_bytes(code)
        row["dxbc_sha256"] = hashlib.sha256(code).hexdigest()
        row["semantic_hlsl_token_sha256"] = hlsl_token_sha256(expanded[row["selector"]])
    (root / "manifest.json").write_text(json.dumps({"shaders": rows}))
    return root


def test_ordered_only_viewer_refuses_to_publish_an_unproven_variant(demo, tmp_path, capsys, monkeypatch):
    dest = tmp_path / "strict"
    with pytest.raises(ToolchainError, match="requires --viewer"):
        export_library(demo, dest, ordered_only=True)
    with pytest.raises(ToolchainError, match="ordered-only"):
        export_library(demo, dest, viewer=True, ordered_only=True, restore_order=True)
    args = ["sm-shaders", "export", str(demo), str(dest), "--viewer", "--ordered-only", "-j", "1"]
    monkeypatch.setattr(sys, "argv", args)
    assert main() == 1
    assert "SM_SHADER_000000000000000B: --ordered-only rejected raw FXC" in capsys.readouterr().err
    assert not dest.exists()
    monkeypatch.setattr(sys, "argv", [*args, "--without", "SWAP", "--verify-shared"])
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ordered_only"] and result["statuses"] == {"dxbc-exact": 1}
    assert result["matched_shared"] == 1
    proof, = json.loads((dest / "proofs.json").read_bytes())["shaders"]
    assert proof["ordered_only"] and not proof["assumptions"] and "restored" not in proof
    assert replay(dest, jobs=1, corpus=demo)["summary"]["statuses"] == result["statuses"]


def test_recompile_both_variants_and_replay_saved_evidence(demo, tmp_path):
    dest = tmp_path / "evidence"
    report = tmp_path / "report.json"
    result = prove_corpus(demo, jobs=2, evidence=dest, report=report, keep_proof=True)
    assert result == json.loads(report.read_bytes()) == json.loads((dest / "report.json").read_bytes())
    summary = result["summary"]
    assert summary["statuses"] == {"dxbc-exact": 1, "conditional": 1}
    assert summary["assumptions"] == {"symmetric-mul": 1}
    assert summary["symmetry_instances"] == {"mul": 1}
    assert summary["unresolved"] == 0
    assert not (dest / "000000000000000A/query.smt2").exists()
    entry = dest / "000000000000000B"
    row = json.loads((entry / "result.json").read_bytes())
    for name, kind in [
        ("input.hlsl", "source"), ("original.dxbc", "original"), ("rebuilt.dxbc", "rebuilt"),
        ("query.smt2", "query"), ("z3.proof", "proof"),
    ]:
        assert hashlib.sha256((entry / name).read_bytes()).hexdigest() == row[kind + "_sha256"]
    assert (entry / "rebuilt.dxbc").read_bytes() == D3DCompiler().compile_variant(
        (entry / "input.hlsl").read_text(), row,
    )
    solver = z3.Solver()
    solver.from_file(str(entry / "query.smt2"))
    assert solver.check() == z3.unsat
    replayed = replay(dest, jobs=2, corpus=demo)
    assert replayed["summary"]["matched_corpus"]
    assert replayed["summary"]["statuses"] == result["summary"]["statuses"]
    with pytest.raises(ToolchainError, match="already exists"):
        prove_corpus(demo, evidence=dest)
    with pytest.raises(ToolchainError, match="already exists"):
        prove_corpus(demo, report=report)


has_writer = bool(os.environ.get("SM_VKD3D_SHADER")) or Path("build/vkd3d/libvkd3d-shader-1.dll").exists()


@pytest.mark.skipif(not has_writer, reason="optional vkd3d-shader library unavailable")
def test_restored_evidence_replays_both_claims_and_rejects_a_forged_plan(demo, tmp_path):
    dest = tmp_path / "ordered"
    result = prove_corpus(demo, jobs=1, evidence=dest, restore_order=True, keep_proof=True)
    assert result["summary"]["statuses"] == {"dxbc-exact": 1, "conditional": 1}
    ordered = result["summary"]["restored"]
    assert ordered["instructions"] == 1 and ordered["splits"] == 0
    assert ordered["statuses"] == {"dxbc-exact": 2}
    row = result["shaders"][1]
    restored = row["restored"]
    assert restored["ordered_only"] and not row["ordered_only"]
    assert restored["operand_order"]["fxc_sha256"] == row["rebuilt_sha256"]
    assert restored["rebuilt_sha256"] == row["original_sha256"]
    entry = dest / row["selector"][10:]
    output = entry / "restored/rebuilt.dxbc"
    assert output.read_bytes() == (entry / "original.dxbc").read_bytes()
    assert replay(dest, jobs=1, corpus=demo)["summary"]["restored"] == ordered
    restored["operand_order"]["swaps"][0][0] += 1
    (entry / "result.json").write_text(json.dumps(row))
    with pytest.raises(ToolchainError, match="restored proof or operand plan differs"):
        replay(entry, jobs=1)
    output.write_bytes((entry / "rebuilt.dxbc").read_bytes())
    with pytest.raises(ToolchainError, match="SHA-256 mismatch"):
        replay(entry, jobs=1)
    with pytest.raises(ToolchainError, match="ordered-only"):
        prove_corpus(demo, ordered_only=True, restore_order=True)


@pytest.mark.skipif(not has_writer, reason="optional vkd3d-shader library unavailable")
def test_restored_viewer_payload_can_be_recompiled_as_a_whole_or_separately(demo, tmp_path):
    dest = tmp_path / "ordered"
    result = export_library(demo, dest, viewer=True, restore_order=True)
    assert result["restored"]["statuses"] == {"dxbc-exact": 2}
    assert replay(dest, jobs=1, corpus=demo)["summary"]["restored"] == result["restored"]
    path = dest / "_reader/diff/000000000000000B.js"
    envelope = json.loads(path.read_text().strip()[len("loadShaderDiff("):-2])
    data = json.loads(gzip.decompress(base64.b64decode(envelope["gzip"])))
    assert data["restored"]["rebuilt"]["binary"] == data["original"]["binary"]
    single = tmp_path / "bundle.json"
    single.write_text(json.dumps(data))
    assert replay(single, jobs=1)["summary"]["restored"]["statuses"] == {"dxbc-exact": 1}
    data["restored"]["rebuilt"] = data["rebuilt"]
    single.write_text(json.dumps(data))
    with pytest.raises(ToolchainError, match="SHA-256 mismatch"):
        replay(single, jobs=1)


@pytest.mark.skipif(not has_writer or not shutil.which("node"), reason="requires Node and vkd3d-shader")
def test_offline_checker_requires_both_the_original_proof_and_each_logged_permutation(demo, tmp_path):
    dest = tmp_path / "ordered"
    export_library(demo, dest, viewer=True, restore_order=True)
    command = ["node", dest / "_reader/check-library.js", "--restored"]
    result = subprocess.run([*command, dest], capture_output=True, check=True)
    report = json.loads(result.stdout)
    assert report["exact"] == 2 and report["restored"] == report["reorderedInstructions"] == 1
    path = dest / "_reader/diff/000000000000000B.js"
    envelope = json.loads(path.read_text().strip()[len("loadShaderDiff("):-2])
    encoded = gzip.decompress(base64.b64decode(envelope["gzip"]))
    bundle = tmp_path / "bundle.json"
    for edit, message in (
        (lambda d: d["record"]["restored"]["operand_order"].update(swaps=[]), b"unexpected instruction"),
        (lambda d: d["record"]["restored"]["operand_order"].update(splits=42), b"plan coverage"),
        (lambda d: d["record"].update(query_sha256="changed"), b"query fingerprint"),
        (lambda d: d.update(rebuilt=d["original"]), b"binary comparison"),
        (lambda d: d["restored"].update(rebuilt=d["rebuilt"]), b"unexpected tokens"),
    ):
        data = json.loads(encoded)
        edit(data)
        bundle.write_text(json.dumps(data))
        bad = subprocess.run([*command, bundle], capture_output=True)
        assert bad.returncode == 2 and message in bad.stderr, bad.stderr


def test_replay_viewer_download_and_stale_source(demo, tmp_path, monkeypatch, capsys):
    dest = tmp_path / "viewer"
    export_library(demo, dest, viewer=True)
    rows = replay(dest, jobs=1)["shaders"]
    key = rows[1]["selector"][10:]
    script = (dest / "_reader/diff" / f"{key}.js").read_text()
    payload = json.loads(script.removeprefix("loadShaderDiff(").removesuffix(");\n"))
    data = json.loads(gzip.decompress(base64.b64decode(payload["gzip"])))
    for field in ("original", "rebuilt"):
        data[field] = {"binary": data[field]["binary"]}
    download = tmp_path / "snapshot.json"
    download.write_text(json.dumps(data))
    monkeypatch.setattr(sys, "argv", ["sm-shaders", "replay", str(download), "--corpus", str(demo)])
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["matched_corpus"] and result["statuses"] == {"conditional": 1}
    entry = json.loads((dest / "index.json").read_bytes())["shaders"][0]
    edited = dest / entry["source"]
    edited.write_text(edited.read_text() + "\n// changed\n")
    with pytest.raises(ToolchainError, match="changed after validation"):
        replay(dest, jobs=1)


def test_progress_distinguishes_diffs_and_both_shared_recompiles(demo, tmp_path, monkeypatch, capsys):
    dest = tmp_path / "viewer"

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["sm-shaders", *map(str, args), "-j", "1"])
        assert main() == 0
        captured = capsys.readouterr()
        assert json.loads(captured.out)["matched_shared"] == 2
        return captured.err.splitlines()

    export = run("export", demo, dest, "--viewer", "--verify-shared")
    assert export.index("generated DXBC diffs 2/2") < export.index("verified shared HLSL 2/2")
    replayed = run("replay", dest, "--corpus", demo, "--shared", demo / "semantic")
    assert (replayed.index("checked 2/2") < replayed.index("verified embedded shared HLSL 2/2")
            < replayed.index("verified shared HLSL 2/2"))


def test_replay_compiles_shared_guards_and_headers_against_standalone_proof(demo, tmp_path):
    dest = tmp_path / "view"
    export_library(demo, dest, viewer=True, restore_order=has_writer, jobs=1)
    shared = tmp_path / "shared"
    shutil.copytree(demo / "semantic", shared)
    source = shared / "demo.hlsl"
    header = shared / "implementation.hlsl"
    preamble, program = source.read_text().split("float shade(", 1)
    header.write_text("float shade(" + program)
    source.write_text(preamble + '#include "implementation.hlsl"\n')

    report = replay(dest, shared=shared, corpus=demo, require_all=True, jobs=2)
    assert report["summary"]["matched_shared"] == 2
    for row in report["shaders"]:
        check = report["shared"][row["selector"]]
        assert check["source_sha256"] != row["source_sha256"]
        assert check["rebuilt_sha256"] == row["rebuilt_sha256"]
    header.write_text(header.read_text().replace("p.y * p.x", "p.y + p.x"))
    assert replay(dest, shared=shared, selector="000000000000000A")["summary"]["matched_shared"] == 1
    with pytest.raises(ToolchainError, match="000B: shared FXC output differs"):
        replay(dest, shared=shared, jobs=1)
    header.write_text("invalid shader")
    with pytest.raises(ToolchainError, match="shared compilation failed"):
        replay(dest, shared=shared, jobs=1)


def test_verified_viewer_replays_embedded_sources_and_rejects_stale_shared_hash(demo, tmp_path):
    dest = tmp_path / "verified"
    with pytest.raises(ToolchainError, match="requires --viewer"):
        export_library(demo, dest, verify_shared=True)
    result = export_library(demo, dest, verify_shared=True, viewer=True, jobs=1)
    assert result["matched_shared"] == 2
    expected = json.loads((dest / "proofs.json").read_bytes())["shared"]
    matched = replay(dest, corpus=demo, shared=demo / "semantic", jobs=1)
    assert matched["shared"] == matched["embedded_shared"] == expected
    assert matched["summary"]["matched_embedded_shared"] == 2
    selected = replay(dest / "proofs.json", selector="000000000000000A", jobs=1)
    assert selected["summary"]["matched_shared"] == 1
    assert (dest / "shared/demo.hlsl").read_bytes() == (demo / "semantic/demo.hlsl").read_text().encode()
    command = ["node", dest / "_reader/check-library.js", dest]
    if shutil.which("node"):
        assert json.loads(subprocess.check_output(command))["sharedInputs"] == 2
    file = dest / "shared/demo.hlsl"
    file.write_text(file.read_text() + "\n// This does not change the compiled bytes.\n")
    with pytest.raises(ToolchainError, match="embedded shared inputs differ"):
        replay(dest, jobs=1, shared=demo / "semantic")
    if shutil.which("node"):
        result = subprocess.run(command, capture_output=True)
        assert result.returncode == 1 and b"Displayed HLSL differs" in result.stderr


def test_verified_export_does_not_publish_when_shared_compiler_disagrees(demo, tmp_path, monkeypatch):
    from shader_toolchain.hlsl import SharedModule

    original = SharedModule.compiler_source

    def changed(self, defines):
        return original(self, defines).replace("p.y * p.x", "p.y + p.x")

    monkeypatch.setattr(SharedModule, "compiler_source", changed)
    dest = tmp_path / "bad"
    with pytest.raises(ToolchainError, match="shared FXC output differs"):
        export_library(demo, dest, viewer=True, verify_shared=True, jobs=1)
    assert not dest.exists()


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline checker")
def test_portable_library_check_reads_inert_data_and_binds_the_actual_export(demo, tmp_path):
    dest = tmp_path / "library"
    export_library(demo, dest, viewer=True)
    command = ["node", dest / "_reader/check-library.js", dest]
    result = subprocess.run(command, capture_output=True, check=True)
    report = json.loads(result.stdout)
    assert report["snapshots"] == 2 and report["exact"] == report["conditional"] == 1
    result = subprocess.run([*command, "--ordered-only"], capture_output=True)
    assert result.returncode == 2 and json.loads(result.stdout)["open"] == 1
    first = json.loads((dest / "index.json").read_bytes())["shaders"][0]
    include = dest / first["bindings"]
    include.write_text(include.read_text() + "\n// changed\n")
    result = subprocess.run(command, capture_output=True)
    assert result.returncode == 1 and b"exported HLSL changed" in result.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node for the offline checker")
def test_portable_checker_binds_corpus_display_and_shared_sources(demo, tmp_path):
    dest = tmp_path / "library"
    export_library(demo, dest, viewer=True)
    command = ["node", dest / "_reader/check-library.js", "--corpus", demo]
    whole = [*command, "--require-all", "--shared", demo / "semantic", dest]
    result = json.loads(subprocess.check_output(whole))
    assert result["completeSelection"] and result["referenceVariants"] == result["matchedCorpus"] == 2
    assert result["checkedDisplay"] == 2 and result["sharedFiles"] == 1

    def reject(expected, args=whole):
        run = subprocess.run(args, capture_output=True)
        assert run.returncode == 1 and expected in run.stderr, run.stderr

    path = dest / "_reader/diff/000000000000000B.js"
    envelope = json.loads(path.read_text().strip()[len("loadShaderDiff("):-2])
    single = tmp_path / "snapshot.json"
    single.write_bytes(gzip.decompress(base64.b64decode(envelope["gzip"])))
    assert not json.loads(subprocess.check_output([*command, single]))["completeSelection"]
    reject(b"Missing shaders", [*command, "--require-all", single])
    reject(b"--shared needs a library directory", [*command, "--shared", demo / "semantic", single])

    # A display-only edit leaves the compiler input and the SMT file intact.
    module = dest / "_reader/module-demo.js"
    script = module.read_text()
    view = json.loads(script.strip()[len("loadShaderModule("):-2])
    view["code"]["SM_SHADER_000000000000000A"][0][0] = len(view["lines"])
    view["lines"].append("return 0;")
    module.write_text("loadShaderModule(" + json.dumps(view) + ");")
    reject(b"Displayed HLSL differs")
    module.write_text(script)
    source = demo / "semantic/demo.hlsl"
    original = source.read_text()
    source.write_text(original + "\n// stale shared edit")
    reject(b"Displayed HLSL differs")
    source.write_text(original)

    manifest = demo / "manifest.json"
    data = json.loads(manifest.read_text())
    data["shaders"][0]["entry_point"] = "other"
    manifest.write_text(json.dumps(data))
    reject(b"changed entry_point")
    data["shaders"][0]["entry_point"] = "shade"
    manifest.write_text(json.dumps(data))
    (demo / "dxbc/10.dxbc").write_bytes(b"edited")
    reject(b"differs from corpus DXBC")


@pytest.mark.parametrize("filename,field", [
    ("input.hlsl", "source"), ("original.dxbc", "original"), ("rebuilt.dxbc", "rebuilt"),
    ("query.smt2", "query"), ("z3.proof", "proof"),
])
def test_replay_rejects_modified_artifacts(demo, tmp_path, filename, field):
    dest = tmp_path / "evidence"
    prove_corpus(demo, evidence=dest, selector="000000000000000b", keep_proof=True)
    entry = dest / "000000000000000B"
    (entry / filename).write_bytes(b"edited")
    with pytest.raises(ToolchainError, match=field + " SHA-256 mismatch"):
        replay(entry)


def test_replay_regenerates_claims_even_if_all_saved_hashes_agree(demo, tmp_path):
    dest = tmp_path / "evidence"
    prove_corpus(demo, evidence=dest, selector="000000000000000b")
    entry = dest / "000000000000000B"
    record = entry / "result.json"
    row = json.loads(record.read_bytes())
    forged = b"(assert false)\n(check-sat)\n"
    (entry / "query.smt2").write_bytes(forged)
    row.update(query_sha256=hashlib.sha256(forged).hexdigest(), assumptions=[], status="proved")
    record.write_text(json.dumps(row))
    with pytest.raises(ToolchainError, match="replay differs in assumptions, query_sha256, status"):
        replay(entry)
    row["source_name"] = "wrong"
    record.write_text(json.dumps(row))
    with pytest.raises(ToolchainError, match="reference corpus"):
        replay(entry, corpus=demo)


def test_replay_checks_exact_earlier_query_and_proves_the_ordered_definitions(demo, tmp_path):
    dest = tmp_path / "evidence"
    prove_corpus(demo, evidence=dest, selector="000000000000000b")
    entry = dest / "000000000000000B"
    record = entry / "result.json"
    row = json.loads(record.read_bytes())
    query = entry / "query.smt2"
    original = query.read_text()
    prior, count = re.subn(
        r"\(declare-const (v\d+) W\)\n\(assert \(= \1 (.*)\)\) (; symmetry .*)\n"
        r"\(assert \(= \1 (.*)\)\) ; definition",
        r"(assert (= \4 \2)) \3\n(define-fun \1 () W \2)", original,
    )
    assert count == 1
    row.pop("symmetry_instances")  # Earlier exports predate the premise audit.
    for data in (prior, prior + "; extra\n"):
        query.write_bytes(data.encode())
        row["query_sha256"] = hashlib.sha256(query.read_bytes()).hexdigest()
        record.write_text(json.dumps(row))
        if data == prior:
            checked, = replay(entry, jobs=1)["shaders"]
            assert checked["previous_query_sha256"] == row["query_sha256"]
            assert checked["query_sha256"] == hashlib.sha256(original.encode()).hexdigest()
        else:
            with pytest.raises(ToolchainError, match="replay differs in query_sha256"):
                replay(entry, jobs=1)


def test_reference_policy_retains_primary_claims_and_replays_its_lemmas(demo, tmp_path):
    dest = tmp_path / "viewer"
    summary = export_library(demo, dest, viewer=True, fp32=True)
    assert summary["statuses"] == {"dxbc-exact": 1, "conditional": 1}
    assert summary["fp32"]["conditional_covered"] == 1
    assert replay(dest, jobs=1)["summary"]["fp32"] == summary["fp32"]
    (dest / "fp32/mul.smt2").write_text("(assert false)")
    with pytest.raises(ToolchainError, match="FP32 query changed"):
        replay(dest, jobs=1)


def test_cli_can_refuse_added_assumptions(demo, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [
        "sm-shaders", "prove", str(demo), "-m", "demo", "--selector", "000000000000000b",
        "--stage", "pixel", "--define", "SWAP", "--without", "OTHER", "--ordered-only",
    ])
    assert main() == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "inconclusive" and result["ordered_only"]
    assert "countermodel" in result


def test_proof_tree_exports_a_checked_assignment_for_a_rejected_edit(demo, tmp_path):
    pytest.importorskip("cvc5")
    dest = tmp_path / "rejected"
    result = prove_corpus(
        demo, selector="000000000000000B", evidence=dest, jobs=1,
        keep_proof=True, ordered_only=True, cross_check=True,
    )
    row, = result["shaders"]
    assert row["status"] == "inconclusive"
    assert result["summary"]["unresolved"] == 1 and not result["summary"]["cross_checked"]
    assert row["witness_cross_check"]["solver_result"] == "sat"
    assert "cross_check" not in row
    folder = dest / "000000000000000B"
    assert not (folder / "z3.proof").exists()
    text = (folder / "witness.smt2").read_bytes()
    assert hashlib.sha256(text).hexdigest() == row["witness_sha256"]
    solver = z3.Solver()
    solver.from_string(text.decode())
    assert solver.check() == z3.sat
    with pytest.raises(ToolchainError, match="no successful equivalence"):
        replay(dest, jobs=1)


def test_second_solver_checks_the_saved_query_and_rejects_bad_commands(demo, tmp_path):
    pytest.importorskip("cvc5")
    from shader_toolchain.proof.crosscheck import check

    dest = tmp_path / "proofs"
    result = prove_corpus(demo, cross_check=True, evidence=dest, jobs=2)
    assert result["summary"]["cross_checked"] == 1
    identical, proof = result["shaders"]
    assert "cross_check" not in identical
    query = (dest / "000000000000000B/query.smt2").read_text()
    second = proof["cross_check"]
    assert second["solver_result"] == "unsat" and second["checked"]
    assert second["proof_nodes"] > 0
    assert check(query, 5000)["checked"]
    assert not check("(set-logic QF_UFBV)(assert true)", 5000)["checked"]
    with pytest.raises(ValueError, match="unexpected SMT command"):
        check("(set-logic QF_UFBV)(push 1)", 5000)


def test_failure_of_a_requested_cross_check_prevents_success(demo, monkeypatch):
    from shader_toolchain.proof import batch, crosscheck

    monkeypatch.setattr(batch, "require_cvc5", lambda: None)
    monkeypatch.setattr(crosscheck, "check", lambda *_: {"checked": False, "solver_result": "unknown"})
    result = prove_corpus(demo, cross_check=True, jobs=1)
    assert result["summary"]["unresolved"] == 1
    assert result["shaders"][1]["status"] == "unconfirmed"
    assert result["shaders"][1]["solver_result"] == "unsat"


def test_standalone_edits_and_shared_compile_errors_never_fall_back(demo, tmp_path):
    library = tmp_path / "library"
    export_library(demo, library, excluded_defines=["SWAP"])
    file = library / json.loads((library / "index.json").read_bytes())["shaders"][0]["source"]
    file.write_text(file.read_text().replace("p.x * p.y", "p.x + p.y"))
    result = prove_corpus(demo, library=library)
    assert result["summary"]["variants"] == result["summary"]["unresolved"] == 1
    assert result["shaders"][0]["status"] == "inconclusive"
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "demo.hlsl").write_text(render_shared_module("demo", "syntax error"))
    result = prove_corpus(demo, shared=shared, selector="SM_SHADER_000000000000000A")
    failure = result["shaders"][0]
    assert failure["status"] == "compile-error" and "D3DCompile" in failure["reason"]
    assert "rebuilt_sha256" not in failure


def test_reject_stale_dx_and_invalid_selections(demo, tmp_path):
    with pytest.raises(ToolchainError, match="no shaders"):
        prove_corpus(demo, stage="compute")
    with pytest.raises(ToolchainError, match="requires"):
        prove_corpus(demo, keep_proof=True)
    (demo / "dxbc/11.dxbc").write_bytes(b"edited")
    directory = tmp_path / "invalid"
    with pytest.raises(ToolchainError, match="DXBC hash differs"):
        prove_corpus(demo, jobs=1, evidence=directory)
    assert not directory.exists()


@pytest.mark.skipif(not shutil.which("node"), reason="requires the portable checker")
def test_offline_byte_identity_checks_the_actual_packed_container(demo, tmp_path):
    row = json.loads((demo / "manifest.json").read_bytes())["shaders"][0]
    row.update(
        bundle_index=0, shader_key="0x000000000000000a", stage_value=2,
        descriptor="demo:shade  PIXEL_SHADER", resource_id_indices=[],
    )
    manifest = {"shaders": [row], "jobs": [], "resource_ids": [], "summary": {"shader_cache_version": 1}}
    compiler = D3DCompiler()
    path = demo / row["dxbc_path"]
    raw = path.read_bytes()
    bundle = compiler.compress([raw])
    packed, = compiler.extract(bundle, 1)
    assert packed != raw and parse(packed).program == parse(raw).program
    path.write_bytes(packed)
    row["dxbc_sha256"] = hashlib.sha256(packed).hexdigest()
    (demo / "manifest.json").write_text(json.dumps(manifest))
    cache = tmp_path / "packed.sbc"
    cache.write_bytes(serialize_cache(serialize_payload(manifest, bundle)))
    view = tmp_path / "viewer"
    export_library(demo, view, viewer=True, jobs=1, original_cache=cache, rebuilt_cache=cache, require_all=True)
    command = ["node", view / "_reader/check-library.js", "--byte-exact", "--corpus", demo, "--require-all"]
    good = subprocess.run([*command, view], check=True, capture_output=True)
    report = json.loads(good.stdout)
    assert report["program"] == report["packedExact"] == report["matchedCorpus"] == 1
    assert report["exact"] == report["translations"] == 0
    script, = (view / "_reader/diff").glob("*.js")
    data = json.loads(gzip.decompress(base64.b64decode(json.loads(script.read_text()[15:-3])["gzip"])))
    saved = tmp_path / "snapshot.json"
    capture = data["packing"]["fxc"]
    # A legitimate capture from the other packing order still has identical program bytes.
    capture.pop("binary")
    capture["record"].update(
        packed_exact=True, packed_matches_original=False,
        packed_dxbc_sha256=hashlib.sha256(raw).hexdigest(),
    )
    saved.write_text(json.dumps(data))
    mismatch = subprocess.run([*command, saved], capture_output=True)
    assert mismatch.returncode == 2 and b"different DXBC after cache packing" in mismatch.stderr
    del data["packing"]
    saved.write_text(json.dumps(data))
    missing = subprocess.run([*command, saved], capture_output=True)
    assert missing.returncode == 2 and b"requires a packed FXC capture" in missing.stderr


def test_proof_and_replay_bind_to_both_cache_images_and_all_dispatch_metadata(demo, tmp_path):
    dest = tmp_path / "evidence"
    original, rebuilt = tmp_path / "before.sbc", tmp_path / "after.sbc"
    manifest = json.loads((demo / "manifest.json").read_bytes())
    manifest.update(
        jobs=[{"job_key": "0x0000000000000001", "shader_index": 1}],
        resource_ids=["00" * 16], summary={"shader_cache_version": 1},
    )
    rows = manifest["shaders"]
    for i, row in enumerate(rows):
        row.update(
            bundle_index=1 - i, shader_key=f"0x{i + 10:016x}", stage_value=2,
            descriptor="demo:shade  " + " ".join(row["defines"]), resource_id_indices=[0],
        )
    (demo / "manifest.json").write_text(json.dumps(manifest))
    compiler = D3DCompiler()
    blobs = [(demo / row["dxbc_path"]).read_bytes() for row in rows]
    bundle, _ = _pack(compiler, rows, blobs, [tuple(parse(x).chunks) for x in blobs])
    original.write_bytes(serialize_cache(serialize_payload(manifest, bundle)))
    prove_corpus(demo, original_cache=original, require_all=True, jobs=1, evidence=dest)
    packed = compiler.compress([
        (dest / row["selector"][10:] / "rebuilt.dxbc").read_bytes() for row in reversed(rows)
    ])
    rebuilt.write_bytes(serialize_cache(serialize_payload(manifest, packed)))
    options = dict(original_cache=original, rebuilt_cache=rebuilt, jobs=1)
    replayed = replay(dest, require_all=True, **options)
    result = prove_corpus(demo, require_all=True, **options)
    assert replayed["packing"] == result["packing"]
    assert result["summary"]["packed_checked"] == result["summary"]["packed_chunks_exact"] == 2
    assert result["summary"]["rebuilt_cache_sha256"] == hashlib.sha256(rebuilt.read_bytes()).hexdigest()
    assert result["summary"]["complete_selection"]
    with pytest.raises(ToolchainError, match="require --viewer"):
        export_library(demo, tmp_path / "plain", **options)
    with pytest.raises(ToolchainError, match="requires --restore-order"):
        export_library(demo, tmp_path / "no-order", viewer=True, restored_cache=original, **options)
    view = tmp_path / "cache-view"
    capture = dict(viewer=True, require_all=True, **options)
    if has_writer:
        capture.update(restore_order=True, restored_cache=original)
    stats = export_library(demo, view, **capture)
    assert stats["packed_checked"] == 2
    assert stats["packed_matches_original"] == result["summary"]["packed_matches_original"]
    replayed = replay(view, corpus=demo, restored_cache=original if has_writer else None, **options)
    assert replayed["packing"] == result["packing"]
    if has_writer:
        assert stats["restored_packed_matches_original"] == 2
    script = (view / "_reader/diff/000000000000000B.js").read_text()
    payload = json.loads(gzip.decompress(base64.b64decode(json.loads(script[15:-3])["gzip"])))
    saved = tmp_path / "cache-bundle.json"
    saved.write_text(json.dumps(payload))
    assert replay(saved, jobs=1)["summary"]["unresolved"] == 0
    if shutil.which("node"):
        command = ["node", view / "_reader/check-library.js"]
        different = subprocess.run([*command, "--byte-exact", saved], capture_output=True)
        assert different.returncode == 2 and b"different FXC program bytes" in different.stderr
        conflict = subprocess.run([*command, "--byte-exact", "--restored", view], capture_output=True)
        assert conflict.returncode == 1 and b"cannot be combined" in conflict.stderr
        if has_writer:
            command.append("--restored")
        portable = subprocess.run([*command, view], check=True, capture_output=True)
        assert json.loads(portable.stdout)["packed"] == 2
    # A packed byte stream is also bound to the raw FXC program. Replacing
    # it with the original shader must fail even in a lone downloaded bundle.
    payload["packing"]["fxc"]["binary"] = payload["original"]["binary"]
    saved.write_text(json.dumps(payload))
    with pytest.raises(ToolchainError, match="packing changed DXBC"):
        replay(saved, jobs=1)
    if shutil.which("node"):
        negative = subprocess.run([*command, saved], capture_output=True)
        assert negative.returncode == 2 and b"packing" in negative.stderr
    report_file = view / "proofs.json"
    changed = json.loads(report_file.read_bytes())
    del changed["packing"]
    report_file.write_text(json.dumps(changed))
    with pytest.raises(ToolchainError, match="cache capture differs"):
        replay(view, jobs=1)
    with pytest.raises(ToolchainError, match="missing or unexpected restored"):
        replay(dest, restored_cache=original, **options)
    if has_writer:
        ordered = tmp_path / "ordered"
        proof = prove_corpus(demo, restored_cache=original, evidence=ordered, **options)
        assert proof["summary"]["restored_packed_matches_original"] == 2
        fresh = replay(ordered, restored_cache=original, **options)
        assert fresh["restored_packing"] == proof["restored_packing"]
        with pytest.raises(ToolchainError, match="packing changed DXBC"):
            replay(ordered, restored_cache=rebuilt, **options)
    first = rows[0]["selector"]
    assert not replay(dest, selector=first, **options)["summary"]["complete_selection"]
    with pytest.raises(ToolchainError, match="selected 1 of 2"):
        replay(dest, selector=first, require_all=True, **options)
    with pytest.raises(ToolchainError, match="selected 1 of 2"):
        prove_corpus(demo, selector=first, require_all=True)
    with pytest.raises(ToolchainError, match="original shader differs"):
        replay(dest, original_cache=rebuilt, jobs=1)
    with pytest.raises(ToolchainError, match="packing changed DXBC"):
        replay(dest, original_cache=original, rebuilt_cache=original, jobs=1)
    for change in [
        {"jobs": [{"job_key": "0x0000000000000001", "shader_index": 0}]},
        {"resource_ids": ["12" * 16]},
        {"shaders": [rows[0], {**rows[1], "descriptor": "other:main"}]},
    ]:
        rebuilt.write_bytes(serialize_cache(serialize_payload({**manifest, **change}, packed)))
        # A filter narrows the program checks only. The cache tables are global.
        with pytest.raises(ToolchainError, match="rebuilt cache metadata differs"):
            replay(dest, selector=first, **options)
