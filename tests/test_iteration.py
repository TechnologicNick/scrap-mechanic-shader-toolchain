from shader_toolchain.iteration import check, representatives
from shader_toolchain.artifacts import Artifacts, digest
from shader_toolchain.proof.batch import prove_corpus
from shader_toolchain.reconstruct import ToolchainError
from test_proof_batch import demo, has_writer

import pytest


def test_single_variant_before_a_parallel_group(demo, tmp_path):
    import json

    manifest = demo / "manifest.json"
    data = json.loads(manifest.read_bytes())
    first = dict(data["shaders"][0], source_name="alpha", selector="SM_SHADER_0000000000000009",
                 semantic_hlsl_path="semantic/alpha.hlsl")
    data["shaders"].insert(0, first)
    manifest.write_text(json.dumps(data))
    (demo / first["semantic_hlsl_path"]).write_bytes((demo / "semantic/demo.hlsl").read_bytes())

    serial = check(demo, tmp_path / "serial.db", jobs=1)
    cache = tmp_path / "parallel.db"
    parallel = check(demo, cache, jobs=2)
    assert len(parallel["shaders"]) == 3
    assert parallel["shaders"] == serial["shaders"]
    assert check(demo, cache, jobs=2)["summary"]["work"] == {"result_hits": 3}


def test_reuse_across_edits_and_reverts(demo, tmp_path):
    cache = tmp_path / "development.db"
    entry = demo / "semantic/demo.hlsl"
    header = entry.with_name("nested.hlsl")
    header.write_text(entry.read_text().split("// SM_BINDINGS_END\n")[1])
    entry.write_text(entry.read_text().split("// SM_BINDINGS_END")[0]
                     + '// SM_BINDINGS_END\n#include "nested.hlsl"\n')
    original = header.read_text()
    cold = check(demo, cache, jobs=2)
    assert cold["summary"]["work"] == {"compiled": 2, "validated": 2}
    assert cold["summary"]["statuses"] == prove_corpus(demo, jobs=1)["summary"]["statuses"]
    warm = check(demo, cache, jobs=1)
    assert warm["summary"]["work"] == {"result_hits": 2}
    assert warm["shaders"] == cold["shaders"]
    header.write_text("// refreshed\n" + original)
    comments = check(demo, cache, jobs=1)
    assert comments["summary"]["work"] == {"compiled": 2, "proof_hits": 2}
    header.write_text(original.replace("p.y * p.x", "p.y + p.x"))
    changed = check(demo, cache, jobs=1)
    assert changed["summary"]["unresolved"] == 1
    assert changed["summary"]["work"]["validated"] == 1
    assert check(demo, cache, jobs=1, quick=1)["summary"]["unresolved"] == 1
    header.write_text(original)
    assert check(demo, cache, jobs=1)["shaders"] == cold["shaders"]
    header.write_text("invalid source")
    for _ in range(2):
        bad = check(demo, cache, jobs=1)
        assert bad["summary"]["statuses"] == {"compile-error": 2}


def test_policies_and_original_bytes(demo, tmp_path):
    cache = tmp_path / "development.db"
    check(demo, cache, jobs=1)
    strict = check(demo, cache, jobs=1, ordered_only=True)
    assert strict["summary"]["work"] == {"compile_hits": 2, "validated": 2}
    assert strict["summary"]["unresolved"] == 1
    (demo / "dxbc/10.dxbc").write_bytes(b"edited")
    with pytest.raises(ToolchainError, match="hash differs"):
        check(demo, cache)


def test_program_exact_remembers_cached_symbolic_results(demo, tmp_path, capsys):
    from shader_toolchain.cli import build_parser
    from shader_toolchain.iteration import run

    cache = tmp_path / "development.db"
    args = build_parser().parse_args([
        "check", "--program-exact", "--corpus", str(demo), "--cache", str(cache), "-j", "1",
    ])
    before = check(demo, cache, jobs=1)
    assert before["summary"]["statuses"] == {"dxbc-exact": 1, "conditional": 1}
    assert run(args) == 2
    message = capsys.readouterr().out
    assert "SM_SHADER_000000000000000B conditional --program-exact" in message
    assert '"result_hits": 2' in message
    assert '"program_exact_failures": 1' in message

    # A successful ordinary check must leave the exact policy's retry list intact.
    assert check(demo, cache, jobs=1, quick=1)["shaders"] == before["shaders"][:1]
    exact = dict(program_exact=True, quick=1, jobs=1)
    assert check(demo, cache, **exact)["shaders"] == before["shaders"][1:]
    with pytest.raises(ToolchainError, match="--program-exact"):
        check(demo, cache, **exact, restore_order=True)
    file = demo / "semantic/demo.hlsl"
    file.write_text(file.read_text().replace("p.y * p.x", "p.x * p.y"))
    assert run(args) == 0
    assert '"program_exact_failures": 0' in capsys.readouterr().out
    assert check(demo, cache, **exact)["shaders"][0]["selector"].endswith("A")


def test_program_exact_accepts_container_changes_and_rejects_ssa_and_abi_changes():
    from shader_toolchain.iteration import passes_check
    from shader_toolchain.proof.solver import verify_bytecodes
    from shader_toolchain.sbc import D3DCompiler

    compiler = D3DCompiler()
    source = """uint main(nointerpolation uint4 v : TEXCOORD0) : SV_Target {
        return v.x == 2 ? v.y : v.x == 3 ? v.z : 0;
    }"""

    def compile_pixel(text):
        return compiler.compile(text, "main", "ps_5_0", release=True)

    raw = compile_pixel(source)
    packed, = compiler.extract(compiler.compress([raw]), 1)
    reordered = compile_pixel(source.replace("2 ? v.y : v.x == 3 ? v.z", "3 ? v.z : v.x == 2 ? v.y"))
    renamed = compile_pixel(source.replace("TEXCOORD0", "CUSTOM1"))
    for candidate, status, accepted in (
        (raw, "dxbc-exact", True), (packed, "program-exact", True),
        (reordered, "proved", False), (renamed, "interface-changed", False),
    ):
        row = verify_bytecodes(raw, candidate, ordered_only=True).record
        assert row["status"] == status
        assert passes_check(row, True) == accepted
        assert passes_check(row, False) == (status != "interface-changed")


@pytest.mark.skipif(not has_writer, reason="optional vkd3d-shader library unavailable")
def test_restored_edit_reuses_raw_proofs_and_replays_both_previews(demo, tmp_path):
    from shader_toolchain.proof.replay import replay

    cache = tmp_path / "cache.db"
    raw = check(demo, cache, jobs=1)
    with pytest.raises(ToolchainError, match="checks raw FXC"):
        check(demo, cache, ordered_only=True, restore_order=True)
    cold = check(demo, cache, jobs=1, restore_order=True)
    assert cold["summary"]["work"] == {"compile_hits": 2, "proof_hits": 2, "restored": 1}
    assert cold["summary"]["statuses"] == raw["summary"]["statuses"]
    assert cold["summary"]["restored"]["statuses"] == {"dxbc-exact": 2}
    assert check(demo, cache, jobs=1)["shaders"] == raw["shaders"]
    assert check(demo, cache, jobs=1, restore_order=True)["summary"]["work"] == {"result_hits": 2}
    first = check(demo, cache, jobs=2, restore_order=True, preview=tmp_path / "first")
    second = check(demo, cache, jobs=1, restore_order=True, preview=tmp_path / "second")
    assert second["summary"]["work"]["restoration_hits"] == 1
    assert second["summary"]["work"]["diff_hits"] == 2
    assert first["shaders"] == second["shaders"]
    for folder in ("first", "second"):
        summary = replay(tmp_path / folder, corpus=demo, jobs=1)["summary"]
        assert summary["restored"]["changed"] == 1 and not summary["unresolved"]

    # A new source location must be derived from this edit even on a plan hit.
    hlsl = demo / "semantic/demo.hlsl"
    hlsl.write_text("// edited\n" + hlsl.read_text())
    third = check(demo, cache, jobs=1, restore_order=True, preview=tmp_path / "third")
    assert third["summary"]["work"]["restoration_hits"] == 1
    assert replay(tmp_path / "third", corpus=demo, jobs=1)["summary"]["unresolved"] == 0


def test_damaged_artifact_misses(tmp_path):
    store = Artifacts(tmp_path / "cache.db")
    try:
        store.put("fxc", "one", b"bytes")
        store.db.execute("UPDATE artifacts SET data=?", (b"changed",))
        assert store.get("fxc", "one") is None
    finally:
        store.close()


def test_subset_stable_and_prioritizes_failures():
    group = [{"selector": str(i), "defines": [str(i)], "stage": "vertex" if i == 2 else "pixel"}
             for i in range(5)]
    sample = representatives(group, 2, set())
    assert sample == representatives(group[::-1], 2, set())
    assert {r["stage"] for r in sample} == {"vertex", "pixel"}
    assert representatives(group, 1, {"3", "4"}) == group[3:]


def test_cached_preview_replays_and_keeps_locations(demo, tmp_path):
    from shader_toolchain.proof.replay import replay
    from shader_toolchain.preview import LivePreview

    cache = tmp_path / "development.db"
    live = LivePreview(tmp_path / "snapshots", demo)
    first, second = live.next(), None
    cold = check(demo, cache, jobs=1, preview=first)
    live.publish(first)
    second = live.next()
    warm = check(demo, cache, jobs=2, preview=second)
    live.publish(second)
    assert (live.root / "latest.js").read_text() == "latest(2);\n"
    assert cold["shaders"] == warm["shaders"]
    assert warm["summary"]["work"] == {"compile_hits": 2, "proof_hits": 2, "diff_hits": 2}
    assert replay(second, corpus=demo, jobs=1)["summary"]["unresolved"] == 0
    with pytest.raises(ToolchainError, match="new directory"):
        check(demo, cache, jobs=1, preview=first)


def test_preview_rejects_source_mismatch(demo, tmp_path):
    with pytest.raises(ToolchainError, match="specialized"):
        check(demo, tmp_path / "cache.db", shared=demo / "semantic", preview=tmp_path / "viewer")


def test_device_cache_requires_the_same_driver_and_case_count(demo, tmp_path, monkeypatch):
    from shader_toolchain import iteration_devices as devices
    from shader_toolchain.game_samplers import expected_states

    monkeypatch.setattr(devices, "repository_root", lambda: tmp_path)
    binary = tmp_path / "build/gpu_diff/sm-gpu-diff.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"fixture")
    cache = tmp_path / "cache.db"
    selector = "000000000000000A"
    expected = check(demo, cache, jobs=1, selector=selector)["shaders"][0]
    adapter = {"id": "driver-1", "adapter": "fixture"}
    monkeypatch.setattr(devices, "_identity", lambda *args: adapter)
    monkeypatch.setattr(devices, "select_fuzz_shader", lambda m, *args: (None, m["shaders"][0]))
    passed = True

    def fake(corpus, vertex, shader, candidate, **kwargs):
        assert kwargs["bitwise"]
        assert digest(candidate) == expected["rebuilt_sha256"]
        setting = kwargs["game_samplers"]
        return {"baseline_dxbc_sha256": expected["original_sha256"],
                "candidate_dxbc_sha256": expected["rebuilt_sha256"],
                "comparison": {"passed": passed, "adapter": "fixture", "bitwise": True,
                               "driver": "warp", "game_samplers": setting,
                               "sampler_states": expected_states(setting) if setting else None,
                               "tested_cases": kwargs["cases"], "compared_values": 8, "exact_values": 8}}

    monkeypatch.setattr(devices, "compare_shader", fake)

    def evaluate(cases, game_samplers=None):
        return check(demo, cache, jobs=1, selector=selector, device="warp",
                     cases=cases, game_samplers=game_samplers)["summary"]["devices"]

    assert evaluate(4)["executed"] == 1
    assert evaluate(4)["hits"] == 1
    assert evaluate(4, "trilinear")["executed"] == 1
    assert evaluate(4, "trilinear")["hits"] == 1
    assert evaluate(4, "8x")["executed"] == 1
    assert evaluate(4)["hits"] == 1
    assert evaluate(8)["executed"] == 1
    adapter["id"] = "driver-2"
    assert evaluate(8)["executed"] == 1
    passed = False
    assert evaluate(10)["failed"] == 1
    assert evaluate(10)["executed"] == 1


@pytest.mark.skipif(not has_writer, reason="optional vkd3d-shader library unavailable")
def test_ordered_device_checks_require_both_binaries(demo, tmp_path, monkeypatch):
    from shader_toolchain import iteration_devices as devices

    monkeypatch.setattr(devices, "repository_root", lambda: tmp_path)
    binary = tmp_path / "build/gpu_diff/sm-gpu-diff.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"fixture")
    cache = tmp_path / "cache.db"
    selector = "000000000000000B"
    expected = check(demo, cache, jobs=1, selector=selector, restore_order=True)["shaders"][0]
    monkeypatch.setattr(devices, "_identity", lambda *args: {"id": "test-1", "adapter": "fixture"})
    monkeypatch.setattr(devices, "select_fuzz_shader", lambda m, *args: (None, m["shaders"][1]))
    calls = []

    def fake(corpus, vertex, shader, candidate, **kwargs):
        calls.append(digest(candidate))
        return {"baseline_dxbc_sha256": expected["original_sha256"],
                "candidate_dxbc_sha256": "stale" if stale else digest(candidate),
                "comparison": {"passed": True, "bitwise": True, "adapter": "fixture", "driver": "warp",
                               "tested_cases": kwargs["cases"], "compared_values": 8, "exact_values": 8}}

    monkeypatch.setattr(devices, "compare_shader", fake)
    settings = dict(selector=selector, device="warp", jobs=1)
    stale = False
    check(demo, cache, **settings)
    both = check(demo, cache, restore_order=True, **settings)["shaders"][0]
    assert calls == [expected["rebuilt_sha256"], expected["restored"]["rebuilt_sha256"]]
    assert both["devices"]["warp"]["cached"] and not both["restored_devices"]["warp"]["cached"]
    assert check(demo, cache, restore_order=True, **settings)["summary"]["devices"]["hits"] == 2
    stale = True
    with pytest.raises(ToolchainError, match="device inputs changed"):
        check(demo, cache, restore_order=True, cases=100, **settings)


@pytest.mark.skipif(not has_writer, reason="optional vkd3d-shader library unavailable")
def test_both_devices_use_the_proved_bytes_once_and_reject_stale_inputs(demo, tmp_path, monkeypatch):
    from shader_toolchain import iteration_devices as devices
    from shader_toolchain.artifacts import toolchain
    from shader_toolchain.iteration import _compile_key
    from shader_toolchain.sbc import D3DCompiler

    binary = tmp_path / "build/gpu_diff/sm-gpu-diff.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"fixture")
    monkeypatch.setattr(devices, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(devices, "_identity", lambda *args: {"id": "test-1", "adapter": "fixture"})
    monkeypatch.setattr(devices, "select_fuzz_shader", lambda m, *args: (None, m["shaders"][1]))
    cache = tmp_path / "cache.db"
    settings = dict(selector="000000000000000B", restore_order=True, jobs=2)
    raw = check(demo, cache, **settings)["shaders"][0]
    ordered = raw["restored"]
    entry = _compile_key(toolchain(False)[0], raw["source_sha256"], raw)
    calls = []

    def compare(corpus, vertex, shader, candidate, **kwargs):
        driver = "warp" if kwargs["warp"] else "hardware"
        calls.append((driver, digest(candidate)))
        return {"baseline_dxbc_sha256": raw["original_sha256"],
                "candidate_dxbc_sha256": digest(candidate),
                "comparison": {"passed": True, "bitwise": True, "adapter": "fixture", "driver": driver,
                               "tested_cases": kwargs["cases"], "compared_values": 8, "exact_values": 8}}

    monkeypatch.setattr(devices, "compare_shader", compare)
    progress = []
    with monkeypatch.context() as patch:
        def unexpected(*args, **kwargs):
            pytest.fail("the device loop repeated compilation or validation")

        patch.setattr(D3DCompiler, "compile_variant", unexpected)
        patch.setattr("shader_toolchain.proof.order.validated_output", unexpected)
        result = check(demo, cache, **settings, device="both", progress=lambda *p: progress.append(p))
    stats = result["summary"]["devices"]
    assert stats["executed"] == 4 and stats["compile_hits"] == stats["emitted"] == 1
    assert progress[-1] == ("compared on devices", 4, 4)
    assert sorted(calls) == sorted((name, r["rebuilt_sha256"]) for name in ("warp", "hardware")
                                   for r in (raw, ordered))

    # Evict only the compiler bytes. Device hits need none, a new draw needs
    # one fresh compilation, and a wrong but checksummed cache value must fail.
    store = Artifacts(cache)
    store.db.execute("DELETE FROM artifacts WHERE kind = 'fxc' AND id = ?", (entry,))
    store.close()
    warm = check(demo, cache, **settings, device="both")["summary"]["devices"]
    assert warm["hits"] == 4 and "compiled" not in warm
    cold = check(demo, cache, **settings, device="both", cases=12)["summary"]["devices"]
    assert cold["compiled"] == cold["emitted"] == 1
    assert len(calls) == 8
    store = Artifacts(cache)
    code = store.get("fxc", entry)
    store.put("fxc", entry, b"wrong bytes")
    store.close()
    with pytest.raises(ToolchainError, match="FXC bytes changed"):
        check(demo, cache, **settings, device="both", cases=13)
    assert len(calls) == 8
    with pytest.raises(ToolchainError, match="mismatched operand order"):
        list(devices._candidates({**raw, "restored": {**ordered, "original_sha256": "wrong"}}))
    with pytest.raises(ToolchainError, match="mismatched operand order"):
        devices._ordered_bytes(b"stale FXC", raw, ordered)
    with pytest.raises(ToolchainError, match="emitted bytes changed"):
        devices._ordered_bytes(code, raw, {**ordered, "rebuilt_sha256": "wrong"})
    with pytest.raises(ToolchainError, match="device source changed"):
        devices._compiler_bytes(None, None, {**raw, "source_sha256": "wrong"}, raw,
                                demo, None, None, None, {}, {})


def test_overlay_requires_complete_blocks_and_updates_every_consumer():
    from shader_toolchain.asset_overlay import substitute

    sources = {"first": "a\nx\nb\n", "second": "x\nxx\n", "third": "xx\n"}
    changed = substitute(sources, {"a.hlsl": ("x\n", "y\n")})
    assert changed == {"first": "a\ny\nb\n", "second": "y\nxx\n", "third": "xx\n"}
    assert sources["second"] == "x\nxx\n"
    with pytest.raises(ToolchainError, match="complete match"):
        substitute(sources, {"a.hlsl": ("missing", "x")})
    with pytest.raises(ToolchainError, match="overlapping"):
        substitute(sources, {"a": ("x", "y"), "b": ("a\nx", "z")})


def test_asset_preview_does_not_touch_the_corpus(demo, tmp_path, monkeypatch):
    from shader_toolchain import asset_overlay

    entry = demo / "semantic/demo.hlsl"
    original = entry.read_bytes()
    source = entry.read_text()
    old = source[source.index("#ifdef"):source.index("#endif") + 6]
    assets = tmp_path / asset_overlay.ASSETS
    assets.mkdir(parents=True)
    (assets / "demo.hlsl").write_text(old.replace("p.y * p.x", "p.y + p.x"))
    monkeypatch.setattr(asset_overlay, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(asset_overlay, "baseline", lambda commit: {"demo.hlsl": old})
    with asset_overlay.overlay(demo, "fixture") as folder:
        result = check(demo, tmp_path / "cache.db", semantic=folder, jobs=1)
        assert result["summary"]["unresolved"] == 1
        assert folder != demo / "semantic"
    assert entry.read_bytes() == original


def test_inactive_edits_preserve_specialization(demo, tmp_path):
    source = demo / "semantic/demo.hlsl"
    source.write_text("// SM_FEATURE_MODULE 1\n" + source.read_text())
    cache = tmp_path / "cache.db"
    cold = check(demo, cache, jobs=1)
    assert cold["summary"]["work"]["sliced"] == 2
    source.write_text(source.read_text().replace("p.y * p.x", "p.y + p.x"))
    changed = check(demo, cache, jobs=1)
    assert changed["summary"]["work"]["slice_hits"] == 1
    assert changed["summary"]["work"]["compiled"] == 1
    assert changed["summary"]["unresolved"] == 1
    assert changed["summary"]["statuses"] == prove_corpus(demo, jobs=1)["summary"]["statuses"]


def test_release_is_fresh_and_requires_both_devices(demo, tmp_path, monkeypatch, capsys):
    import json
    import shutil
    from shader_toolchain import release
    from shader_toolchain.cli import build_parser

    if not shutil.which("node"):
        pytest.skip("the release checker runs in Node")
    pytest.importorskip("cvc5")
    target = tmp_path / "release"
    args = build_parser().parse_args(["check", "demo", "--release", str(target),
                                     "--corpus", str(demo), "-j", "1"])
    args.quick = 1
    with pytest.raises(ToolchainError, match="complete corpus modules"):
        release.release(args)
    args.quick = None
    monkeypatch.setattr(release, "test_devices", lambda *args: {"executed": 2})
    with pytest.raises(ToolchainError, match="device comparisons"):
        release.release(args)
    assert not target.exists()

    def devices(store, corpus, manifest, rows, versions, device, *rest):
        assert store is None and device == "both"
        for row in rows:
            row["devices"] = {}
        return {"executed": 2 * len(rows)}

    monkeypatch.setattr(release, "test_devices", devices)
    assert release.release(args) == 0
    report = json.loads((target / "release.json").read_bytes())
    output = capsys.readouterr()
    assert json.loads(output.out) == report["summary"]
    assert "generated DXBC diffs 2/2" in output.err
    assert report["summary"]["matched_shared"] == len(report["shared"]) == 2
    assert report["summary"]["independent"]["checkedDisplay"] == 2
    assert (target / "sources.zip").is_file()
    assert (target / "library/index.html").is_file()

    args.program_exact = True
    args.release = tmp_path / "exact"
    with pytest.raises(ToolchainError, match="--program-exact rejected raw FXC"):
        release.release(args)
    assert not args.release.exists()
    args.program_exact = False
    args.ordered_only = True
    args.release = tmp_path / "ordered"
    with pytest.raises(ToolchainError, match="ordered-only rejected raw FXC"):
        release.release(args)
    assert not args.release.exists()
    shader = demo / "semantic/demo.hlsl"
    shader.write_text(shader.read_text().replace("p.y * p.x", "p.x * p.y"))
    assert release.release(args) == 0
    summary = json.loads((args.release / "release.json").read_bytes())["summary"]
    assert summary["ordered_only"] and not summary["restore_order"]
    assert summary["statuses"] == {"dxbc-exact": 2}
    assert not summary["changed"] and not summary["independent"]["conditional"]
    assert summary["devices"]["executed"] == 4
    proofs = json.loads((args.release / "library/proofs.json").read_bytes())
    assert "fp32" not in proofs["summary"]
    assert all(r["ordered_only"] and not r["assumptions"] for r in proofs["shaders"])

    args.program_exact, args.ordered_only = True, False
    args.release = tmp_path / "exact"
    assert release.release(args) == 0
    summary = json.loads((args.release / "release.json").read_bytes())["summary"]
    assert summary["program_exact"] and summary["independent"]["exact"] == 2
