"""Incremental edit checks of shared semantic modules with persistent workers."""
from __future__ import annotations

import time
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

from .artifacts import Artifacts, digest, key, toolchain
from .export import _selected_modules
from .hlsl import SharedModule, semantic_module_variants
from .proof.batch import Source, _native, summarize
from .proof.solver import SUCCESS, verify_bytecodes
from .reconstruct import ToolchainError
from .sbc import PROFILES, variant_flags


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


def _run(path, versions, source, options, store=None):
    store = store or _worker_store(path)
    fxc, validator = versions
    compiler, reflector = _native()
    shader = source.shader
    stats = Counter()
    sha = digest(source.hlsl.encode())
    compile_id = key(fxc, sha, shader["entry_point"], PROFILES[shader["stage"]], variant_flags(shader))
    code = store.get("fxc", compile_id)
    row = {**shader, "source_sha256": sha, "original_sha256": digest(source.original),
           "compiler_flags": variant_flags(shader)}
    if code is None:
        stats["compiled"] += 1
        try:
            code = compiler.compile_variant(source.hlsl, shader)
        except RuntimeError as error:
            return {**row, "status": "compile-error", "reason": str(error), "assumptions": []}, stats
        store.put("fxc", compile_id, code)
    else:
        stats["compile_hits"] += 1
    proof_id = key(validator, row["original_sha256"], digest(code), options)
    record = store.read("proof", proof_id)
    if record is None:
        stats["validated"] += 1
        record = verify_bytecodes(source.original, code, reflector=reflector, **options).record
        if record["status"] in SUCCESS:
            store.write("proof", proof_id, record)
    else:
        stats["proof_hits"] += 1
    return {**row, **record}, stats


def _bodies(module, rows, direct):
    if direct:
        return {r["selector"]: module.compiler_source(r["defines"]) for r in rows}
    return semantic_module_variants(
        module.expanded, {r["selector"]: r["defines"] for r in rows},
        entry_points={r["selector"]: r["entry_point"] for r in rows},
    )


def check(corpus: Path, cache_path: Path, *, modules=None, shared=None, selector=None,
          quick=None, strict=False, ordered_only=False, timeout_ms=5000, jobs=4, pool=None):
    """Reuse a row only after checking its full dependency snapshot and original bytes."""
    start = time.perf_counter()
    if jobs < 1 or timeout_ms < 1 or (quick is not None and quick < 1):
        raise ToolchainError("jobs, quick limit and timeout must be positive")
    corpus = corpus.resolve()
    root = shared.resolve() if shared else corpus / "semantic"
    if selector:
        selector = "SM_SHADER_" + selector.upper().removeprefix("SM_SHADER_")
    _, groups = _selected_modules(corpus, modules)
    versions = toolchain(strict)
    options = dict(cross_check=strict, ordered_only=ordered_only, timeout_ms=timeout_ms)
    path = cache_path.resolve()
    if path.is_relative_to(corpus) or path.is_relative_to(root):
        raise ToolchainError("put the iteration cache outside the shader inputs")
    store = Artifacts(path)
    stats = Counter()
    results = []
    pending = deque()
    owned = None
    scope = key(str(corpus), str(root), options)
    total = 0

    def finish():
        entry, failure_id, task = pending.popleft()
        row, metrics = task.result() if pool else task
        stats.update(metrics)
        if row["status"] in SUCCESS:
            store.write("result", entry, row)
        store.write("failure", failure_id, row["status"] not in SUCCESS)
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
            if not shared and any(Path(r["semantic_hlsl_path"]) != Path("semantic") / f"{name}.hlsl"
                                  for r in rows):
                raise ToolchainError(f"unexpected semantic module path for {name}")
            module = SharedModule.read(root, name)
            snapshot = key(versions, digest(module.expanded.encode()), bool(shared), options)
            missing = []
            for row in rows:
                src = Source.read(corpus, row, "")
                entry = key(snapshot, src.shader, row["dxbc_sha256"])
                failure_id = key(scope, row["selector"])
                hit = store.read("result", entry)
                if hit is None:
                    missing.append((row, src, entry, failure_id))
                else:
                    if store.read("failure", failure_id):
                        store.write("failure", failure_id, False)
                    results.append(hit)
                    stats["result_hits"] += 1
            if not missing:
                continue
            bodies = _bodies(module, [m[0] for m in missing], bool(shared))
            if pool is None and jobs > 1 and len(missing) > 1:
                owned = pool = ProcessPoolExecutor(max_workers=jobs)
            for row, src, entry, failure_id in missing:
                src.hlsl = bodies.pop(row["selector"])
                args = path, versions, src, options
                task = pool.submit(_run, *args) if pool else _run(*args, store)
                pending.append((entry, failure_id, task))
                if len(pending) >= 3 * jobs:
                    finish()
        while pending:
            finish()
    finally:
        if owned:
            owned.shutdown(cancel_futures=True)
        store.close()
    if not results:
        raise ToolchainError("no shaders match this selection")
    results.sort(key=lambda r: r["selector"])
    summary = summarize(results)
    summary.update(eligible=total, sampled=len(results) < total, strict=strict,
                   ordered_only=ordered_only, source="shared" if shared else "semantic",
                   work=dict(stats), seconds=round(time.perf_counter() - start, 3))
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

    def stamp():
        root = args.shared or args.corpus / "semantic"
        paths = [args.corpus / "manifest.json", *root.rglob("*"), *(args.corpus / "dxbc").rglob("*")]
        snapshot = {}
        for path in paths:
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            snapshot[path] = (info.st_mtime_ns, info.st_size)
        return snapshot

    with (ProcessPoolExecutor(max_workers=args.jobs)
          if args.watch and args.jobs > 1 else nullcontext()) as pool:
        while True:
            before = stamp() if args.watch else None
            try:
                result = check(args.corpus, args.cache, modules=args.modules, shared=args.shared,
                               selector=args.selector, quick=args.quick, strict=args.strict,
                               ordered_only=args.ordered_only, timeout_ms=args.timeout_ms,
                               jobs=args.jobs, pool=pool)
                if args.report:
                    args.report.parent.mkdir(parents=True, exist_ok=True)
                    with args.report.open("x", encoding="utf-8") as file:
                        json.dump(result, file, indent=2)
                summary = result["summary"]
                failures = [r for r in result["shaders"] if r["status"] not in SUCCESS]
                print(json.dumps({k: v for k, v in summary.items() if k != "by_module"}), flush=True)
                for row in failures[:10]:
                    print(row["source_name"], row["selector"], row["status"],
                          row.get("reason", row.get("countermodel", "")), flush=True)
                if not args.watch:
                    return 2 if failures else 0
            except (OSError, RuntimeError, ValueError) as error:
                if not args.watch:
                    raise
                print(error, flush=True)
            time.sleep(0.5)
            while stamp() == before:
                time.sleep(0.5)
