"""End-to-end source selection, proof replay and failure reporting."""

import base64
import gzip
import hashlib
import json
import sys

import pytest
import z3

from shader_toolchain.cli import main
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


def test_recompile_both_variants_and_replay_saved_evidence(demo, tmp_path):
    dest = tmp_path / "evidence"
    report = tmp_path / "report.json"
    result = prove_corpus(demo, jobs=2, evidence=dest, report=report, keep_proof=True)
    assert result == json.loads(report.read_bytes()) == json.loads((dest / "report.json").read_bytes())
    summary = result["summary"]
    assert summary["statuses"] == {"dxbc-exact": 1, "conditional": 1}
    assert summary["assumptions"] == {"symmetric-mul": 1}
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
