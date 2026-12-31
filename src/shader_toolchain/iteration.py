"""Incremental edit checks of shared semantic modules with persistent workers."""
from __future__ import annotations

import time
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

from .artifacts import Artifacts, digest, frontend, key, order_writer, toolchain
from .export import _selected_modules
from .features import specialize_features
from .hlsl import FEATURE_MARKER, SharedModule, _definition_preamble, semantic_module_variants
from .slice_hlsl import slice_entry_point
from .proof.batch import Source, _native, summarize
from .proof.diagnostic import difference_hint
from .proof.solver import SUCCESS, Evidence, verify_bytecodes
from .progress import report_progress
from .reconstruct import ToolchainError
from .sbc import PROFILES, variant_flags


def passes_check(row: dict, program_exact: bool) -> bool:
    """Keep the original proof verdict visible even under a stricter edit policy."""
    if program_exact:
        return row["status"] in ("dxbc-exact", "program-exact") and row.get("program_exact") is True
    return row["status"] in SUCCESS


def representatives(rows: list[dict], limit: int, failures: set[str]) -> list[dict]:
    """Deterministic greedy coverage of stages, positive and absent defines.

    Include previous failures even if this expands the requested budget.
    """
    rows = sorted(rows, key=lambda r: r["selector"])
    if len(rows) <= limit:
        return rows
    names = {d for r in rows for d in r["defines"]}
    # A bit for presence and another for absence at each stage. Integer
    # popcount keeps selection cheap for large material permutation sets.
    bits = {}
    features = {}
    for r in rows:
        stage = r["stage"]
        active = set(r["defines"])
        mask = 0
        for d in names:
            bit = bits.setdefault((stage, d, d in active), len(bits))
            mask |= 1 << bit
        features[r["selector"]] = mask
    covered = 0
    stages = set()
    selected = []
    remaining = []
    for r in rows:
        if r["selector"] in failures:
            selected.append(r)
            covered |= features[r["selector"]]
            stages.add(r["stage"])
        else:
            remaining.append(r)
    distances = {r["selector"]: len(bits) for r in remaining}

    def update_distances(winner):
        mask = features[winner["selector"]]
        for other in remaining:
            k = other["selector"]
            distances[k] = min(distances[k], (mask ^ features[k]).bit_count())

    if len(selected) < limit:
        for r in selected:
            update_distances(r)
    while len(selected) < limit and remaining:
        def score(row):
            k = row["selector"]
            return row["stage"] not in stages, (features[k] & ~covered).bit_count(), distances[k]

        winner = max(remaining, key=score)
        selected.append(winner)
        covered |= features[winner["selector"]]
        stages.add(winner["stage"])
        remaining.remove(winner)
        update_distances(winner)
    return selected


@cache
def _worker_store(path):
    return Artifacts(path)


def _restoration(store, entry, source, code, options, reflector, locations, stats):
    """Replay only the cached plan on the current FXC bytes and source map."""
    from .operand_order import apply
    from .proof.order import Restoration, restore
    from .proof.tokens import Unsupported

    hit = store.read("restoration", entry)
    if hit:
        record, query = hit
        plan = tuple(map(tuple, record["operand_order"]["swaps"]))
        emitted = apply(code, plan)
        if digest(emitted.bytecode) == record["rebuilt_sha256"]:
            stats["restoration_hits"] += 1
            return Restoration(emitted.bytecode, Evidence(record, query), emitted.locations(locations))
    try:
        ordered = restore(source.original, code, reflector=reflector, locations=locations,
                          timeout_ms=options["timeout_ms"], cross_check=options["cross_check"])
    except Unsupported as error:
        raise ToolchainError(f"{source.shader['selector']}: {error}") from error
    stats["restored"] += 1
    store.write("restoration", entry, [ordered.evidence.record, ordered.evidence.smt2])
    return ordered


def _compile_key(fxc, sha, shader):
    return key(fxc, sha, shader["entry_point"], PROFILES[shader["stage"]], variant_flags(shader))


def _evaluate(path, versions, source, options, store=None):
    store = store or _worker_store(path)
    fxc, validator, writer = versions
    compiler, reflector = _native()
    shader = source.shader
    stats = Counter()
    sha = digest(source.hlsl.encode())
    compile_id = _compile_key(fxc, sha, shader)
    code = store.get("fxc", compile_id)
    row = {**shader, "profile": PROFILES[shader["stage"]], "ordered_only": options["ordered_only"], "source_sha256": sha, "original_sha256": digest(source.original),
           "compiler_flags": variant_flags(shader)}
    if code is None:
        stats["compiled"] += 1
        try:
            code = compiler.compile_variant(source.hlsl, shader)
        except RuntimeError as error:
            evidence = Evidence({**row, "status": "compile-error", "reason": str(error), "assumptions": []})
            return None, evidence, None, None, stats
        store.put("fxc", compile_id, code)
    else:
        stats["compile_hits"] += 1
    proof_id = key(validator, row["original_sha256"], digest(code), options)
    cached = store.read("evidence", proof_id)
    if cached is None:
        stats["validated"] += 1
        evidence = verify_bytecodes(source.original, code, reflector=reflector, **options)
        if evidence.record["status"] in SUCCESS:
            store.write("evidence", proof_id, [evidence.record, evidence.smt2])
    else:
        stats["proof_hits"] += 1
        evidence = Evidence(*cached)
    evidence.record.update(row)
    locations = None
    if source.files:
        from .source_map import source_map

        location_id = key(digest(Path(__file__).with_name("source_map.py").read_bytes()),
                          validator, compile_id, digest(code), list(source.files.items()))
        locations = store.read("locations", location_id)
        if locations is None:
            stats["mapped"] += 1
            locations = source_map(compiler, shader, source.hlsl, code, source.files)
            if locations:
                store.write("locations", location_id, locations)
    restored = None
    if writer and evidence.record["status"] == "conditional":
        restored = _restoration(store, key(proof_id, writer), source, code,
                                options, reflector, locations, stats)
        restored.evidence.record.update(row, ordered_only=True)
        evidence.record["restored"] = restored.evidence.record
    return code, evidence, locations, restored, stats


def _run(path, versions, source, options, store=None):
    code, evidence, locations, restored, stats = _evaluate(path, versions, source, options, store)
    if source.files:
        return (code, evidence.record, evidence.smt2, evidence.witness, locations, restored), stats
    return evidence.record, stats


def _bodies(module, rows, direct, store=None, stats=None):
    if direct:
        return {r["selector"]: module.compiler_source(r["defines"]) for r in rows}
    definitions = {r["selector"]: r["defines"] for r in rows}
    if not store or FEATURE_MARKER not in module.expanded:
        return semantic_module_variants(
            module.expanded, definitions,
            entry_points={r["selector"]: r["entry_point"] for r in rows},
        )
    # Resolve guards for the whole group once. A change to an inactive branch
    # then hits even before call-graph slicing and helper specialization.
    active = specialize_features(module.expanded, definitions)
    bodies = {}
    for row in rows:
        selector = row["selector"]
        source = active.pop(selector)
        entry = key(frontend(), row["entry_point"], digest(source.encode()))
        body = store.get("slice", entry)
        if body is None:
            stats["sliced"] += 1
            body = slice_entry_point(source, row["entry_point"]).encode()
            store.put("slice", entry, body)
        else:
            stats["slice_hits"] += 1
        bodies[selector] = _definition_preamble(row["defines"]) + body.decode()
    return bodies


def check(corpus: Path, cache_path: Path, *, modules=None, shared=None, selector=None,
          quick=None, strict=False, ordered_only=False, timeout_ms=5000, jobs=4, pool=None,
          preview=None, device=None, cases=64, semantic=None, restore_order=False, game_samplers=None,
          program_exact=False, progress=None):
    """Reuse a row only after checking its full dependency snapshot and original bytes."""
    start = time.perf_counter()
    if ordered_only and restore_order:
        raise ToolchainError("--ordered-only checks raw FXC. Use --restore-order alone to check both.")
    if program_exact and restore_order:
        raise ToolchainError("--program-exact checks raw FXC and cannot be combined with --restore-order")
    if cases < 1:
        raise ToolchainError("device case count must be positive")
    if game_samplers is not None and not device:
        raise ToolchainError("--game-samplers requires --device or --release")
    if jobs < 1 or timeout_ms < 1 or (quick is not None and quick < 1):
        raise ToolchainError("jobs, quick limit and timeout must be positive")
    corpus = corpus.resolve()
    root = shared.resolve() if shared else semantic or corpus / "semantic"
    if preview and shared:
        raise ToolchainError("--preview uses the specialized semantic corpus")
    if selector:
        selector = "SM_SHADER_" + selector.upper().removeprefix("SM_SHADER_")
    records, groups = _selected_modules(corpus, modules)
    versions = (*toolchain(strict), order_writer() if restore_order else None)
    options = dict(cross_check=strict, ordered_only=ordered_only, timeout_ms=timeout_ms)
    path = cache_path.resolve()
    if path.is_relative_to(corpus) or path.is_relative_to(root):
        raise ToolchainError("put the iteration cache outside the shader inputs")
    store = Artifacts(path)
    stats = Counter()
    results = []
    pending = deque()
    owned = None
    scope = key(str(corpus), str(shared), options, restore_order)
    if program_exact:
        # A previous SSA proof is still useful for diagnostics. Reuse it,
        # but track the selectors to retry separately for this policy.
        scope = key(scope, "program-exact")
    total = 0
    selected = []

    def remember(failure_id, row):
        failed = not passes_check(row, program_exact)
        if bool(store.read("failure", failure_id)) != failed:
            store.write("failure", failure_id, failed)

    def finish():
        entry, specialized, failure_id, task = pending.popleft()
        row, metrics = task.result() if pool else task
        stats.update(metrics)
        if row["status"] in SUCCESS:
            store.write("result", entry, row)
            store.write("specialized", specialized, row)
        remember(failure_id, row)
        results.append(row)

    try:
        for name, group in groups.items():
            rows = [r for r in group if not selector or selector == r["selector"]]
            if not rows:
                continue
            total += len(rows)
            failed = {r["selector"] for r in rows if quick and
                      store.read("failure", key(scope, r["selector"]))}
            if quick:
                rows = representatives(rows, quick, failed)
            if preview:
                selected.extend(rows)
                continue
            if not shared and any(Path(r["semantic_hlsl_path"]) != Path("semantic") / f"{name}.hlsl"
                                  for r in rows):
                raise ToolchainError(f"unexpected semantic module path for {name}")
            module = SharedModule.read(root, name)
            snapshot = key(frontend(), versions, digest(module.expanded.encode()), bool(shared), options)
            missing = []
            for row in rows:
                src = Source.read(corpus, row, "")
                entry = key(snapshot, src.shader, row["dxbc_sha256"])
                failure_id = key(scope, row["selector"])
                hit = store.read("result", entry)
                if hit is None:
                    missing.append((row, src, entry, failure_id))
                else:
                    remember(failure_id, hit)
                    results.append(hit)
                    stats["result_hits"] += 1
            if not missing:
                continue
            bodies = _bodies(module, [m[0] for m in missing], bool(shared), store, stats)
            if pool is None and jobs > 1 and len(missing) > 1:
                owned = pool = ProcessPoolExecutor(max_workers=jobs)
            for row, src, entry, failure_id in missing:
                src.hlsl = bodies.pop(row["selector"])
                specialized = key(versions, options, src.shader, row["dxbc_sha256"],
                                  digest(src.hlsl.encode()))
                hit = store.read("specialized", specialized)
                if hit is not None:
                    # An inactive edit reached this module but left this FXC
                    # input intact. Avoid shipping the whole source to a worker.
                    store.write("result", entry, hit)
                    remember(failure_id, hit)
                    results.append(hit)
                    stats["specialized_hits"] += 1
                    continue
                args = path, versions, src, options
                task = pool.submit(_run, *args) if pool else _run(*args, store)
                pending.append((entry, specialized, failure_id, task))
                # Consume synchronous results before a later module can
                # create a pool. Only futures may stay in the queue.
                if not pool or len(pending) >= 3 * jobs:
                    finish()
        while pending:
            finish()
        if preview and selected:
            from .preview import render

            if not pool and jobs > 1 and len(selected) > 1:
                owned = pool = ProcessPoolExecutor(max_workers=jobs)
            results = render(preview, corpus, store, path, versions, options, records,
                             selected, pool, jobs, stats, root)
            for record in results:
                remember(key(scope, record["selector"]), record)
        if device and results:
            from .iteration_devices import test_devices

            devices = test_devices(store, corpus, {"shaders": records}, results, versions,
                                   device, cases, shared, preview, semantic, progress, game_samplers, jobs)
    finally:
        if owned:
            owned.shutdown(cancel_futures=True)
        store.close()
    if not results:
        raise ToolchainError("no shaders match this selection")
    results.sort(key=lambda r: r["selector"])
    summary = summarize(results)
    if program_exact:
        summary["program_exact_failures"] = sum(not passes_check(r, True) for r in results)
    summary.update(eligible=total, sampled=len(results) < total, strict=strict,
                   ordered_only=ordered_only, restore_order=restore_order,
                   source="shared" if shared else "assets" if semantic else "semantic",
                   work=dict(stats), seconds=round(time.perf_counter() - start, 3))
    if device:
        summary["devices"] = devices
    return {"summary": summary, "shaders": results}


def run(args):
    import json
    from contextlib import nullcontext

    if args.jobs < 1:
        raise ToolchainError("jobs must be positive")
    if args.watch and args.report:
        raise ToolchainError("use a single run to write a new report")
    if args.report and args.report.exists():
        raise ToolchainError(f"report already exists: {args.report}")
    if args.strict:
        from .proof.crosscheck import require_cvc5
        require_cvc5()

    from .asset_overlay import ASSETS, overlay, resolve_commit
    from .reconstruct import repository_root

    commit = resolve_commit(args.assets_ref) if args.assets_ref else None
    if commit and args.shared:
        raise ToolchainError("choose either --assets-ref or --shared")
    live = None
    if args.preview and args.shared:
        raise ToolchainError("--preview uses the specialized semantic corpus")
    if args.preview and args.watch:
        from .preview import LivePreview
        live = LivePreview(args.preview, args.corpus)

    def stamp():
        import os

        snapshot = {}
        manifest = args.corpus / "manifest.json"
        if manifest.is_file():
            snapshot[str(manifest)] = manifest.stat().st_mtime_ns
        pending = [args.shared or args.corpus / "semantic", args.corpus / "dxbc"]
        if commit:
            pending.append(repository_root() / ASSETS)
        while pending:
            try:
                # On Windows directory enumeration already carries the timestamps.
                with os.scandir(pending.pop()) as entries:
                    for entry in entries:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        else:
                            info = entry.stat()
                            snapshot[entry.path] = (info.st_mtime_ns, info.st_size)
            except FileNotFoundError:
                continue
        return snapshot

    with (ProcessPoolExecutor(max_workers=args.jobs)
          if args.watch and args.jobs > 1 else nullcontext()) as pool:
        while True:
            before = stamp() if args.watch else None
            try:
                preview = live.next() if live else args.preview
                with (overlay(args.corpus, commit) if commit else nullcontext()) as semantic:
                    result = check(
                        args.corpus, args.cache, modules=args.modules, shared=args.shared,
                        selector=args.selector, quick=args.quick, strict=args.strict,
                        ordered_only=args.ordered_only, timeout_ms=args.timeout_ms,
                        program_exact=args.program_exact,
                        restore_order=args.restore_order,
                        jobs=args.jobs, pool=pool, preview=preview, semantic=semantic,
                        device=args.device, cases=args.cases, game_samplers=args.game_samplers,
                        progress=report_progress,
                    )
                if commit:
                    result["summary"]["assets_ref"] = commit
                if live:
                    live.publish(preview)
                if preview:
                    print((live.page if live else preview / "index.html").resolve(), flush=True)
                if args.report:
                    args.report.parent.mkdir(parents=True, exist_ok=True)
                    with args.report.open("x", encoding="utf-8") as file:
                        json.dump(result, file, indent=2)
                summary = result["summary"]
                failures = [r for r in result["shaders"] if not passes_check(r, args.program_exact)]
                print(json.dumps({k: v for k, v in summary.items() if k != "by_module"}), flush=True)
                for row in failures[:10]:
                    reason = row.get("reason", row.get("countermodel", ""))
                    if args.program_exact and row["status"] in SUCCESS:
                        reason = "--program-exact requires identical FXC program bytes"
                    print(row["source_name"], row["selector"], row["status"], reason, flush=True)
                    if hint := difference_hint(row):
                        print("  " + hint, flush=True)
                if not args.watch:
                    return 2 if failures or summary.get("devices", {}).get("failed") else 0
            except (OSError, RuntimeError, ValueError) as error:
                if not args.watch:
                    raise
                print(error, flush=True)
            time.sleep(0.5)
            while stamp() == before:
                time.sleep(0.5)
