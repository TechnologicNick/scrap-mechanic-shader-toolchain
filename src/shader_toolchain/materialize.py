"""Produce standalone semantic HLSL from recovered permutations."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .features import LIBRARY_BLOCK
from .hlsl import FEATURE_MARKER, load_semantic_variants, render_shared_module
from .reconstruct import ToolchainError
from .sbc import PROFILES, skip_variant_optimization
from .slice_hlsl import BINDINGS_BEGIN, BINDINGS_END, ENTRY_MARKER
from .specialize_calls import LEGACY_MARKER, SPECIALIZE_MARKER


def semantic_records(corpus: Path, source_name: str) -> list[dict[str, Any]]:
    manifest_path = corpus / "manifest.json"
    if not manifest_path.is_file():
        raise ToolchainError(f"not a reconstructed shader corpus: {corpus}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = [
        shader
        for shader in manifest.get("shaders", [])
        if shader["source_name"] == source_name
        and shader.get("semantic_hlsl_path")
    ]
    if not records:
        raise ToolchainError(f"no semantic shader module named {source_name}")
    return sorted(records, key=lambda item: item["selector"])


def filter_semantic_records(
    records: list[dict[str, Any]],
    *,
    selector: str | None = None,
    required_defines: list[str] | None = None,
    excluded_defines: list[str] | None = None,
    stage: str | None = None,
) -> list[dict[str, Any]]:
    """Use the same predicates for discovery and exporting a unique variant."""
    required = set(required_defines or ())
    excluded = set(excluded_defines or ())
    return [
        record for record in records
        if (selector is None or record["selector"] == selector)
        and (stage is None or record["stage"] == stage)
        and required.issubset(record["defines"]) and excluded.isdisjoint(record["defines"])
    ]


def select_semantic_record(
    records: list[dict[str, Any]],
    *,
    selector: str | None = None,
    required_defines: list[str] | None = None,
    excluded_defines: list[str] | None = None,
    stage: str | None = None,
) -> dict[str, Any]:
    matches = filter_semantic_records(
        records, selector=selector, required_defines=required_defines,
        excluded_defines=excluded_defines, stage=stage,
    )
    if len(matches) != 1:
        raise ToolchainError(
            f"semantic variant selection matched {len(matches)} shaders; "
            "use --list to inspect selectors and recovered definitions"
        )
    return matches[0]


def expand_semantic_records(
    corpus: Path, records: list[dict[str, Any]], *, selector: str | None = None
) -> dict[str, str]:
    relative_paths = {record["semantic_hlsl_path"] for record in records}
    if len(relative_paths) != 1:
        raise ToolchainError("semantic records do not share one source module")
    module_path = corpus / next(iter(relative_paths))
    return load_semantic_variants(
        module_path, corpus / "semantic",
        {record["selector"]: record["defines"] for record in records},
        selector=selector,
    )


def materialize_semantic_variant(
    corpus: Path,
    source_name: str,
    output: Path,
    *,
    selector: str | None = None,
    required_defines: list[str] | None = None,
    excluded_defines: list[str] | None = None,
    stage: str | None = None,
    split_bindings: bool = False,
) -> dict[str, Any]:
    records = semantic_records(corpus, source_name)
    record = select_semantic_record(
        records, selector=selector, required_defines=required_defines,
        excluded_defines=excluded_defines, stage=stage,
    )
    variants = expand_semantic_records(corpus, records, selector=record["selector"])
    return write_semantic_source(
        record, variants[record["selector"]], output, split_bindings=split_bindings,
    )


def write_semantic_source(
    record: dict[str, Any], body: str, output: Path, *, split_bindings: bool
) -> dict[str, Any]:
    """Write one expanded variant, whether selected interactively or in a batch."""
    source_name = record["source_name"]
    if FEATURE_MARKER in body:
        # Drop the template metadata. Keep all recovered compile definitions.
        body = body.replace(render_shared_module(source_name, FEATURE_MARKER), "\n", 1)
        body = body.replace(FEATURE_MARKER + "\n", "", 1)
        body = body.replace(SPECIALIZE_MARKER + "\n", "", 1)
        body = body.replace(LEGACY_MARKER + "\n", "", 1)
        body = re.sub(rf"(?m)^{re.escape(ENTRY_MARKER)}[^\n]*\n", "", body, count=1)
    result = {
        "source_name": source_name,
        "selector": record["selector"],
        "stage": record["stage"],
        "entry_point": record["entry_point"],
        "defines": record["defines"],
        "output": str(output),
    }
    files = {}
    if split_bindings:
        def extract_library(match: re.Match[str]) -> str:
            library = output.with_name(f"{output.stem}.lib.{match[1]}")
            if library in files:
                raise ToolchainError(f"{source_name} repeats library {match[1]}")
            files[library] = match[2]
            result.setdefault("libraries", []).append(str(library))
            return f'#include "{library.name}"'

        body = LIBRARY_BLOCK.sub(extract_library, body)
        if body.count(BINDINGS_BEGIN) != 1 or body.count(BINDINGS_END) != 1:
            raise ToolchainError(f"{source_name} does not have a separate binding section")
        before, _, rest = body.partition(BINDINGS_BEGIN)
        bindings, marker, after = rest.partition(BINDINGS_END)
        if not marker:
            raise ToolchainError(f"{source_name} has an invalid binding section")
        include = output.with_name(output.stem + ".bindings.hlsl")
        files[include] = bindings.strip() + "\n"
        result["bindings"] = str(include)
        body = before + f'#include "{include.name}"\n\n' + after.lstrip()
    flags = "/Ges /Od" if skip_variant_optimization(record) else "/Ges"
    files[output] = (
        f"// Materialized {source_name} {record['selector']}\n"
        f"// fxc /T {PROFILES[record['stage']]} /E {record['entry_point']} {flags}"
        f' "{output.name}"\n\n'
        + body
    )
    for path in files:
        if path.exists():
            raise ToolchainError(f"output path already exists: {path}")
    output.parent.mkdir(parents=True, exist_ok=True)
    for path, source in files.items():
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(source)
    return result
