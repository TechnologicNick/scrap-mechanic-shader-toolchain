"""Export readable HLSL in batches and check each file against the compiled input."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from .hlsl import SharedModule, hlsl_token_sha256, resolve_local_includes, semantic_module_variants
from .materialize import expand_semantic_records, filter_semantic_records, write_semantic_source
from .progress import Progress
from .publish import publish_new
from .reconstruct import ToolchainError
from .sbc import PROFILES

# Use original spellings for defines. Directory and display names may expand
# abbreviations or correct spelling without changing shader inputs.
_GROUPS = (
    ("VS_LASER_DISPLACEMENT", "laser"), ("VS_SKEL_ANIM", "skinning"),
    ("VS_POSE_0_ANIM", "morph"), ("VS_WAVE", "wave"), ("VS_WIND", "wind"),
    ("VS_TYPE_SPRITE", "sprite"), ("VS_TYPE_AXIAL_SELF", "axial"),
    ("VS_FULL_TRANSFORM", "full_transform"), ("GBUFFER", "gbuffer"),
    ("DEPTH", "depth"), ("FORWARD", "forward"), ("PREVIEW", "preview"),
    ("PS_SSGI", "ssgi"), ("PS_CASCADE", "cascade"),
)
_DETAILS = (
    ("PS_GLASS", "glass"), ("PS_WATER", "water"), ("PS_REFRACTION", "refraction"),
    ("PS_MATERIAL_METAL", "metal"), ("TRANSFER_ACCENT_COLOR", "accent"),
    ("PS_NOR_TEX", "normal_map"), ("PS_ALPHA_CUTOFF", "cutout"),
    ("VS_INPUT_TANGENTS", "tangents"), ("VS_UV_ANIM", "animated_uv"),
    ("PS_PROBE_GI", "probes"), ("PS_REFLECTION", "reflection"),
    ("PS_DIRECTIONAL_LIGHT", "sun"), ("PS_SHADER_QUALITY_HIGH", "high"),
    ("PS_SHADER_QUALITY_MEDIUM", "medium"), ("PS_SHADER_QUALITY_LOW", "low"),
    ("ORTHO", "ortho"),
)


def _group(record: dict[str, Any]) -> str:
    flags = record["defines"]
    for flag in flags:
        if flag.startswith("PS_PERM_"):
            return flag[8:].lower().replace("transparant", "transparent")
    for flag, group in _GROUPS:
        if flag in flags:
            return group
    if record["source_name"] == "main_part" and record["stage"] == "vertex":
        return "packed"
    return record["entry_point"]


def _filename(record: dict[str, Any], group: str) -> str:
    stage = PROFILES[record["stage"]][:2]
    details = [tag for flag, tag in _DETAILS if flag in record["defines"]]
    name = "_".join([stage, group, *details[:2]])
    name = re.sub("[^a-z0-9_]", "_", name.lower())[:52]
    return f"{name}_{record['selector'][10:].lower()}.hlsl"


def _export_one(root: Path, record: dict[str, Any], body: str) -> dict[str, Any]:
    module = record["source_name"]
    selector = record["selector"]
    if not re.fullmatch(r"SM_SHADER_[0-9A-F]{16}", selector):
        raise ToolchainError(f"invalid selector {selector!r}")
    group = _group(record)
    file = root / module / record["stage"] / _filename(record, group)
    written = write_semantic_source(record, body, file, split_bindings=True)
    # Check the on-disk files, including their resolved binding and vendor
    # includes. Exporting an edited shader should faithfully preserve the edit.
    expanded = resolve_local_includes(file.read_text(encoding="utf-8"), file, file.parent)
    digest = hlsl_token_sha256(body)
    if hlsl_token_sha256(expanded) != digest:
        raise ToolchainError(f"export changed HLSL tokens in {module} {selector}")

    original = record.get("semantic_hlsl_token_sha256")
    row = {
        "source_name": module,
        "stage": record["stage"],
        "entry_point": record["entry_point"],
        "selector": selector,
        "defines": record["defines"],
        "group": group,
        "source": file.relative_to(root).as_posix(),
        "bindings": Path(written["bindings"]).relative_to(root).as_posix(),
        "libraries": [
            Path(path).relative_to(root).as_posix() for path in written.get("libraries", ())
        ],
        "hlsl_token_sha256": digest,
        "state": "unknown" if not original else "unchanged" if original == digest else "edited",
    }
    if "bundle_index" in record:
        row["bundle_index"] = record["bundle_index"]
    if "dxbc_sha256" in record:
        row["dxbc_sha256"] = record["dxbc_sha256"]
    if original and original != digest:
        row["semantic_hlsl_token_sha256"] = original
    if row["state"] == "unchanged":
        for key in ("semantic_traced_outputs", "semantic_traced_loops"):
            if key in record:
                row[key] = record[key]
    return row


def _selected_modules(
    corpus: Path, modules: list[str] | None,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    by_module = defaultdict(list)
    for record in manifest["shaders"]:
        if record.get("semantic_hlsl_path"):
            by_module[record["source_name"]].append(record)
    requested = set(modules or by_module)
    missing = requested - by_module.keys()
    if missing:
        raise ToolchainError(f"unknown semantic modules: {', '.join(sorted(missing))}")
    if not requested:
        raise ToolchainError("no semantic modules to export")
    for name in requested:
        if not re.fullmatch(r"[a-zA-Z0-9_]+", name):
            raise ToolchainError(f"invalid semantic module name: {name!r}")
    return manifest["shaders"], {name: by_module[name] for name in sorted(requested)}


def export_library(
    corpus: Path,
    output: Path,
    *,
    modules: list[str] | None = None,
    stage: str | None = None,
    required_defines: list[str] | None = None,
    excluded_defines: list[str] | None = None,
    viewer: bool = False,
    jobs: int | None = None,
    cross_check: bool = False,
    fp32: bool = False,
    probe_device: str | None = None, restore_order: bool = False, ordered_only: bool = False,
    glass_device: str | None = None, harness: Path | None = None,
    original_cache: Path | None = None, rebuilt_cache: Path | None = None,
    restored_cache: Path | None = None, require_all: bool = False, verify_shared: bool = False,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Publish a new, self-contained source library only after all checks pass."""
    if cross_check and not viewer:
        raise ToolchainError("--cvc5 requires --viewer when exporting")
    if fp32 and not viewer:
        raise ToolchainError("--fp32 requires --viewer when exporting")
    if probe_device and not viewer:
        raise ToolchainError("--probe-fp32 requires --viewer when exporting")
    if ordered_only and restore_order:
        raise ToolchainError("--ordered-only cannot be combined with --restore-order")
    if ordered_only and not viewer:
        raise ToolchainError("--ordered-only requires --viewer when exporting")
    if glass_device and not (viewer and (restore_order or ordered_only)):
        raise ToolchainError("--probe-glass requires --viewer and either --ordered-only or --restore-order")
    if harness and not (probe_device or glass_device):
        raise ToolchainError("--harness requires --probe-fp32 or --probe-glass")
    if restore_order and not viewer:
        raise ToolchainError("--restore-order requires --viewer when exporting")
    if verify_shared and not viewer:
        raise ToolchainError("--verify-shared requires --viewer when exporting")
    bind = bool(original_cache or rebuilt_cache or restored_cache or require_all)
    if bind and not viewer:
        raise ToolchainError("cache checks require --viewer when exporting")
    if restored_cache and not restore_order:
        raise ToolchainError("--restored-cache requires --restore-order")
    corpus = corpus.resolve()
    if output.exists() or output.is_symlink():
        raise ToolchainError(f"output path already exists: {output}")
    output = output.resolve()
    if output.is_relative_to(corpus):
        raise ToolchainError("export to a separate directory outside the reconstructed corpus")
    shaders, selected = _selected_modules(corpus, modules)

    rows = []
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".export-") as directory:
        root = Path(directory) / "library"
        for name, records in selected.items():
            module = (corpus / records[0]["semantic_hlsl_path"]).resolve()
            if not module.is_relative_to(corpus / "semantic"):
                raise ToolchainError(f"module outside semantic directory: {module}")
            matches = filter_semantic_records(
                records, stage=stage, required_defines=required_defines,
                excluded_defines=excluded_defines,
            )
            if not matches:
                continue
            # Expand once with the complete original selector set. Factored
            # modules depend on this set even for a filtered export.
            sources = expand_semantic_records(corpus, records)
            for record in sorted(matches, key=lambda s: s["selector"]):
                rows.append(_export_one(root, record, sources[record["selector"]]))
        if not rows:
            raise ToolchainError("no semantic variants match the export filters")
        if len({s["selector"] for s in rows}) != len(rows):
            raise ToolchainError("duplicate shader selectors in export")
        index = {"format_version": 1, "shaders": rows}
        (root / "index.json").write_text(
            json.dumps(index, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        if viewer:
            from .viewer import write_viewer

            bindings = None
            if bind:
                from .proof.bindings import Bindings

                manifest = json.loads((corpus / "manifest.json").read_bytes())
                if manifest["shaders"] != shaders:
                    raise ToolchainError("manifest changed during export")
                bindings = Bindings(
                    {s["selector"] for s in rows}, manifest, original_cache, rebuilt_cache,
                    require_all, restored_cache,
                )
            proofs = write_viewer(
                corpus, root, shaders, rows, jobs=jobs, cross_check=cross_check, fp32=fp32,
                probe_device=probe_device, restore_order=restore_order, ordered_only=ordered_only,
                bindings=bindings, verify_shared=verify_shared,
                progress=progress, glass_device=glass_device, harness=harness,
            )
        publish_new(root, output)
    return {
        "output": str(output), "index": str(output / "index.json"),
        "modules": len({s["source_name"] for s in rows}), "variants": len(rows),
        "edited": sum(s["state"] == "edited" for s in rows),
        **({
            "viewer": str(output / "index.html"),
            "report": str(output / "proofs.json"),
            "statuses": proofs["statuses"],
            "cross_checked": proofs["cross_checked"],
            **({"ordered_only": True} if ordered_only else {}),
            **({"matched_shared": proofs["matched_shared"]} if verify_shared else {}),
            **{k: v for k, v in proofs.items() if "packed_" in k or k.endswith("_cache_sha256")},
            **({"restored": proofs["restored"]} if "restored" in proofs else {}),
            **({"fp32": proofs["fp32"]} if fp32 else {}),
            "unresolved": proofs["unresolved"],
        } if viewer else {}),
    }


def archive_sources(
    corpus: Path, output: Path, *, modules: list[str] | None = None, standalone: bool = False,
) -> dict[str, Any]:
    """Write a reproducible source-only ZIP, following only local shader includes."""
    corpus = corpus.resolve()
    if output.exists() or output.is_symlink():
        raise ToolchainError(f"output path already exists: {output}")
    output = output.resolve()
    if output.is_relative_to(corpus):
        raise ToolchainError("write the archive outside the reconstructed corpus")
    _, selected = _selected_modules(corpus, modules)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".archive-") as directory:
        work = Path(directory)
        shared: dict[str, str] = {}
        variants: dict[str, Path] = {}
        for name, records in selected.items():
            module = SharedModule.read(corpus / "semantic", name)
            for path, source in module.files.items():
                if shared.setdefault("shared/" + path, source) != source:
                    raise ToolchainError(f"shared file changed during export: {path}")
            if not standalone:
                continue
            # Use exactly the snapshot in the ZIP even if a helper is being edited.
            bodies = semantic_module_variants(
                module.expanded, {s["selector"]: s["defines"] for s in records},
                entry_points={s["selector"]: s["entry_point"] for s in records},
            )
            for record in sorted(records, key=lambda s: s["selector"]):
                row = _export_one(work, record, bodies[record["selector"]])
                for path in (row["source"], row["bindings"], *row["libraries"]):
                    variants["standalone/" + path] = work / path

        paths = sorted(shared.keys() | variants.keys())
        if len(set(p.casefold() for p in paths)) != len(paths):
            raise ToolchainError("archive filenames differ only in case")
        archive = work / "sources.zip"
        with zipfile.ZipFile(archive, "x") as bundle:
            for path in paths:
                data = shared[path].encode("utf-8") if path in shared else variants[path].read_bytes()
                info = zipfile.ZipInfo(path)  # Fixed timestamp, independent of the working tree.
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                bundle.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=7)
        with zipfile.ZipFile(archive) as check:
            if check.namelist() != paths or check.testzip() is not None:
                raise ToolchainError("archive failed verification")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        publish_new(archive, output)
    return {
        "output": str(output), "sha256": digest, "modules": len(selected),
        "variants": sum(map(len, selected.values())),
        "shared_files": len(shared), "standalone_files": len(variants),
    }
