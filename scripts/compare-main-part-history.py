"""Repeat the source vs compiler experiment in docs/HOW-WE-LIFTED-THE-SHADERS.md."""

import argparse
import csv
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import local

from shader_toolchain.dxbc import binary_comparison
from shader_toolchain.hlsl import load_semantic_records
from shader_toolchain.reconstruct import verify_output
from shader_toolchain.reflect import ShaderReflector
from shader_toolchain.sbc import PROFILES, D3DCompiler, skip_variant_optimization

PROJECT = "709369b9072ea016b2cae449c3097f2a4d1c972b7c3b7161569f15e7d410d9b9"
SNAPSHOTS = {
    "july": "c25c82fd0eba76b145d8088c9470804af777cdb7",
    "shared": "cccb2156b7dbaffee0a2f902acb86a2cfd84373c",
}


def historical_sources(corpus, records, blobs, snapshot, stage):
    """Run the pinned recipe in a private package so the checker stays constant."""
    revision = SNAPSHOTS[snapshot]
    archive = subprocess.check_output(
        ["git", "archive", "--format=zip", "--prefix=_snapshot/", revision + ":src/shader_toolchain"],
        cwd=Path(__file__).resolve().parents[1],
    )
    with zipfile.ZipFile(io.BytesIO(archive)) as files:
        files.extractall(stage)
    sys.path.insert(0, str(stage))
    from _snapshot import hlsl, sbc
    from _snapshot.recipes.main_part import apply_main_part_recipe

    (stage / "hlsl").mkdir()
    shutil.copyfile(corpus / "hlsl/main_part.hlsl", stage / "hlsl/main_part.hlsl")
    rows = [{k: v for k, v in r.items() if not k.startswith("semantic_")} for r in records]
    result = apply_main_part_recipe(stage, rows, blobs, sbc.D3DCompiler())
    print(f"{revision} historical assembly matches = {result['assembly_exact_count']}")
    root = stage / "semantic"
    path = root / "main_part.hlsl"
    definitions = {r["selector"]: r["defines"] for r in rows}
    if snapshot == "july":
        variants = hlsl.semantic_module_variants(path.read_text(encoding="utf-8"), definitions)
        sources = {k: hlsl.resolve_local_includes(v, path, root) for k, v in variants.items()}
    else:
        sources = hlsl.load_semantic_variants(path, root, definitions)
    for row in rows:
        key = row["selector"]
        if hlsl.hlsl_token_sha256(sources[key]) != row["semantic_hlsl_token_sha256"]:
            raise RuntimeError(f"{key} did not reproduce the recipe's compiler input")
    return sources


def classify(compiler, reflector, shader, text, original, release):
    try:
        if release:
            candidate = compiler.compile_variant(text, shader)
        else:
            candidate = compiler.compile(text, shader["entry_point"], PROFILES[shader["stage"]])
    except RuntimeError as error:
        if "D3DCompile failed" not in str(error):
            raise
        return "compile-error"
    comparison = binary_comparison(original, candidate)
    if comparison["dxbc_exact"]:
        return "dxbc-exact"
    differences = reflector.runtime_differences(original, candidate)
    if "SFI0" in comparison["changed_chunks"]:
        differences.append("feature-flags")
    if differences:
        return "changed-" + "+".join(differences)
    return "program-exact" if comparison["program_exact"] else "interface-only"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path, help="directory produced by sm-shaders reconstruct")
    parser.add_argument("source", choices=[*SNAPSHOTS, "current"],
                        help="July recipe, first shared recipe, or the corpus's own readable HLSL")
    parser.add_argument("--csv", type=Path, help="write one row per key to a new file")
    parser.add_argument("-j", "--jobs", type=int, default=8)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("use at least one worker")
    if args.csv and (args.csv.exists() or args.csv.is_symlink()):
        parser.error(f"choose a new CSV path, {args.csv} already exists")
    corpus = args.corpus
    if not (corpus / "manifest.json").is_file():
        parser.error(f"no shader manifest in {corpus}")
    manifest = json.loads((corpus / "manifest.json").read_bytes())
    records = [r for r in manifest["shaders"] if r["source_name"] == "main_part"]
    if args.source in SNAPSHOTS and (
        manifest["summary"]["sha256"] != PROJECT or len(records) != 1812
        or any(r["backend"] != "3dmigoto" for r in records)
    ):
        parser.error("historical recipes need the 4,213-shader project corpus with 3Dmigoto output")
    verify_output(corpus)
    print(f"{args.source} on {manifest['summary']['sha256']} ({len(records)} main_part shaders)")
    blobs = [None] * len(manifest["shaders"])
    for row in records:
        blobs[row["bundle_index"]] = (corpus / row["dxbc_path"]).read_bytes()

    if args.source in SNAPSHOTS:
        os.environ["SM_SHADERS_JOBS"] = str(args.jobs)
        with tempfile.TemporaryDirectory() as work:
            sources = historical_sources(corpus, records, blobs, args.source, Path(work))
    else:
        root = corpus / "semantic"
        sources = load_semantic_records(root / "main_part.hlsl", root, records)

    worker = local()

    def compare(row):
        if not hasattr(worker, "compiler"):
            worker.compiler = D3DCompiler()
            worker.reflector = ShaderReflector()
        key = row["selector"]
        original = blobs[row["bundle_index"]]
        pair = [classify(worker.compiler, worker.reflector, row, sources[key], original, release)
                for release in (False, True)]
        return key, row["stage"], skip_variant_optimization(row), *pair

    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(compare, records))
    columns = ["selector", "stage", "skip_optimization", "july_flags", "release_flags"]
    for index in (3, 4):
        counts = Counter(r[index] for r in results)
        matches = counts["dxbc-exact"] + counts["program-exact"]
        print(f"{columns[index]} program matches = {matches}/{len(results)}  {dict(counts)}")
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(columns)
            writer.writerows(results)


if __name__ == "__main__":
    main()
