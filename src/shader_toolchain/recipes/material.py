"""One typed mesh pipeline shared by recovered vertex formats and render passes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..material_fixture import material_execution
from .abi_names import ReflectedNames
from .common import asset, emit_validated_module, ensure_asset_include
from .material_bindings import feature_header

GBUFFER_HELPERS = ("material_tags", "material_targets")
CLUSTER_HELPERS = ("cluster_bits", "material_cluster")

PIXEL_PASSES = (
    "material_paint",
    "material_features",
    "material_fog",
    "material_coverage",
    "material_ground_normal",
    "material_normals",
    "material_waves",
    "material_visualization",
    "material_grunge",
    "material_surface",
    *GBUFFER_HELPERS,
    "material_gbuffer",
    "material_impostor",
    "shadow_filter", "material_shadows",
    "directional_light",
    "material_lighting",
    "probe_uv",
    "material_preview",
    "material_forward",
    "material_laser",
    "material_effects",
    *CLUSTER_HELPERS,
    "material_probes",
    "material_local_lights",
    "material_water",
    "material_refraction",
    "material_terrain_water",
    "material_glass",
    "material_pixel",
)
CLUTTER_PASSES = (
    "material_features", "material_normals", *GBUFFER_HELPERS, "main_clutter_pixel",
)


@dataclass(frozen=True)
class MeshPipeline:
    """The last pass in each stage contains its entry point."""

    varyings: str
    vertex: tuple[str, ...]
    pixel: tuple[str, ...]
    pixel_entry: str = "mainPS"


def _material_pipeline(source_name: str, features: set[str]) -> MeshPipeline:
    vertex = ["material_fog", "material_paint", "material_vertex"]
    if source_name == "main_block":
        vertex.append("material_tint")
    if source_name == "main_clutter":
        vertex.extend(("material_ground_normal", "material_clutter"))
    if features & {"VS_WIND_BASE", "VS_WIND", "VS_LASER_DISPLACEMENT"}:
        vertex.append("material_noise")
    # Parts can carry VS_PUSH even though only plants read the contact map.
    if source_name in {"main_asset", "main_clutter"} and features & {"VS_PUSH", "VS_PUSH_PER_VERTEX"}:
        vertex.append("material_push")
    if "VS_WIND_BASE" in features:
        vertex.append("material_wind")
    if "VS_LASER_DISPLACEMENT" in features:
        vertex.append("material_laser_displacement")
    vertex.append(f"{source_name}_vertex")
    return MeshPipeline(
        "material_varyings", tuple(vertex),
        CLUTTER_PASSES if source_name == "main_clutter" else PIXEL_PASSES,
        "commonPS",
    )


def material_source(
    staging: Path,
    source_name: str,
    definitions: dict[str, list[str]],
    pipeline: MeshPipeline | None = None,
    names: ReflectedNames | None = None,
) -> str:
    """Keep both entry points in the module, with reusable helpers in include/."""
    def include(name: str) -> str:
        ensure_asset_include(staging, name + ".hlsl")
        return f'#include "include/{name}.hlsl"'

    flag = "" if source_name == "main_part" else f"SM_{source_name.removeprefix('main_').upper()}"
    if pipeline is None:
        features = {name for flags in definitions.values() for name in flags}
        pipeline = _material_pipeline(source_name, features)
    lines = feature_header(
        staging, source_name, definitions, flag=flag, entries=("mainVS", pipeline.pixel_entry),
        names=names,
    )
    lines.append(include(pipeline.varyings))
    for condition, passes in (
        ("#if VERTEX_SHADER", pipeline.vertex), ("#elif PIXEL_SHADER", pipeline.pixel)
    ):
        lines.extend(["", condition])
        lines.extend(include(name) for name in passes[:-1])
        lines.extend(["", asset(f"{passes[-1]}.hlsl").rstrip()])
    lines.append("#endif")
    return "\n".join(lines)


def apply_material_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
    *,
    source_name: str,
    pipeline: MeshPipeline | None = None,
) -> dict[str, Any] | None:
    """Recognize the stage pair, then check every permutation against its DXBC.

    The number of variants can change when materials are added to the cache.
    Selector counts alone cannot establish that the generated math is valid.
    """
    shaders = [s for s in records if s["source_name"] == source_name]
    expected = {("vertex", "mainVS"), ("pixel", pipeline.pixel_entry if pipeline else "commonPS")}
    if {(s["stage"], s["entry_point"]) for s in shaders} != expected:
        return None
    definitions = {s["selector"]: s["defines"] for s in shaders}
    if len(definitions) != len(shaders) or any(
        f'{s["stage"].upper()}_SHADER' not in s["defines"] for s in shaders
    ):
        return None
    source = material_source(
        staging, source_name, definitions, pipeline, ReflectedNames.read(shaders, blobs, compiler)
    )
    executions = {
        s["selector"]: material_execution(s, blobs[s["bundle_index"]]) for s in shaders
    }
    return emit_validated_module(
        staging, shaders, blobs, compiler,
        recipe_name=source_name, shared_source=source, executions=executions,
    )
