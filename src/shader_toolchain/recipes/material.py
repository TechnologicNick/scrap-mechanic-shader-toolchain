"""One typed mesh pipeline shared by recovered vertex formats and render passes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..hlsl import FEATURE_MARKER
from ..material_fixture import material_execution
from .common import asset, emit_validated_module, ensure_asset_include
from .material_bindings import material_bindings

PIXEL_PASSES = (
    "material_features",
    "material_fog",
    "material_coverage",
    "material_normals",
    "material_waves",
    "material_visualization",
    "material_grunge",
    "material_surface",
    "material_targets",
    "material_gbuffer",
    "material_impostor",
    "material_shadows",
    "material_lighting",
    "material_preview",
    "material_forward",
    "material_laser",
    "material_effects",
    "material_cluster",
    "material_probes",
    "material_local_lights",
    "material_water",
    "material_refraction",
    "material_terrain_water",
    "material_glass",
    "material_pixel",
)
CLUTTER_PASSES = (
    "material_features", "material_normals", "material_targets", "main_clutter_pixel",
)


def material_source(staging: Path, source_name: str, definitions: dict[str, list[str]]) -> str:
    """Keep both entry points in the module, with reusable helpers in include/."""
    root = staging / "semantic" / "include"
    root.mkdir(parents=True, exist_ok=True)
    raw = (staging / "hlsl" / f"{source_name}.hlsl").read_text(encoding="utf-8")
    header = f"{source_name}_bindings.hlsl"
    (root / header).write_text(
        material_bindings(raw, definitions), encoding="utf-8", newline="\n"
    )

    def include(name: str) -> str:
        ensure_asset_include(staging, name + ".hlsl")
        return f'#include "include/{name}.hlsl"'

    lines = [FEATURE_MARKER]
    if source_name != "main_part":
        lines.append(f"#define SM_{source_name.removeprefix('main_').upper()} 1")
    lines.extend([
        f'#include "include/{header}"',
        include("material_varyings"),
        "",
        "#if VERTEX_SHADER",
        include("material_fog"),
        include("material_vertex"),
    ])
    features = {flag for flags in definitions.values() for flag in flags}
    if features & {"VS_WIND_BASE", "VS_WIND", "VS_LASER_DISPLACEMENT"}:
        lines.extend([
            "#if VS_WIND_BASE || VS_WIND || VS_LASER_DISPLACEMENT || (SM_CLUTTER && TRANSFER_COLOR)",
            include("material_noise"),
            "#endif",
        ])
    if "VS_WIND_BASE" in features:
        lines.append(include("material_wind"))
    if "VS_LASER_DISPLACEMENT" in features:
        lines.extend([
            "#if VS_LASER_DISPLACEMENT",
            include("material_laser_displacement"),
            "#endif",
        ])
    lines.extend(["", asset(f"{source_name}_vertex.hlsl").rstrip(), "", "#elif PIXEL_SHADER"])
    passes = CLUTTER_PASSES if source_name == "main_clutter" else PIXEL_PASSES
    lines.extend(include(name) for name in passes[:-1])
    lines.extend(["", asset(f"{passes[-1]}.hlsl").rstrip(), "#endif"])
    return "\n".join(lines)


def apply_material_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
    *,
    source_name: str,
) -> dict[str, Any] | None:
    """Recognize the stage pair, then check every permutation against its DXBC.

    The number of variants can change when materials are added to the cache.
    Selector counts alone cannot establish that the generated math is valid.
    """
    shaders = [s for s in records if s["source_name"] == source_name]
    expected = {("vertex", "mainVS"), ("pixel", "commonPS")}
    if {(s["stage"], s["entry_point"]) for s in shaders} != expected:
        return None
    definitions = {s["selector"]: s["defines"] for s in shaders}
    if len(definitions) != len(shaders) or any(
        f'{s["stage"].upper()}_SHADER' not in s["defines"] for s in shaders
    ):
        return None
    source = material_source(staging, source_name, definitions)
    executions = {
        s["selector"]: material_execution(s, blobs[s["bundle_index"]]) for s in shaders
    }
    return emit_validated_module(
        staging, shaders, blobs, compiler,
        recipe_name=source_name, shared_source=source, executions=executions, check_traces=True,
    )
