"""Pair the three SMAA passes by phase and search radius."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..hlsl import FEATURE_MARKER
from ..slice_hlsl import ENTRY_MARKER
from .common import asset, emit_validated_module, ensure_asset_include
from .fullscreen import FullscreenPass


_PHASES = {
    "EDGE_DETECTION": "smaa-edges",
    "BLENDING_WEIGHTS": "smaa-weights",
    "NEIGHBORHOOD_BLENDING": "smaa-blend",
}


def _key(flags: list[str]) -> tuple[str, str] | None:
    phases = _PHASES.keys() & set(flags)
    presets = [flag for flag in flags if flag.startswith("SMAA_PRESET_")]
    if len(phases) != 1 or len(presets) != 1:
        return None
    phase = phases.pop()
    # Only the weight pass uses the preset to compute vertex offsets.
    return phase, presets[0] if phase == "BLENDING_WEIGHTS" else ""


def _stage_library(staging: Path) -> None:
    repository = Path(__file__).resolve().parents[3]
    destination = staging / "semantic" / "include" / "SMAA.hlsl"
    destination.write_text(
        (repository / "third_party" / "SMAA" / "SMAA.hlsl").read_text(encoding="cp1252"),
        encoding="utf-8", newline="\n",
    )


def apply_post_smaa_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
) -> dict[str, Any] | None:
    shaders = [s for s in records if s["source_name"] == "post_smaa"]
    vertices = {}
    pixels = []
    for shader in shaders:
        key = _key(shader["defines"])
        if key is None or f'{shader["stage"].upper()}_SHADER' not in shader["defines"]:
            return None
        stage = shader["stage"], shader["entry_point"]
        if stage == ("vertex", "mainVS") and key not in vertices:
            vertices[key] = shader
        elif stage == ("pixel", "mainPS"):
            pixels.append((key, shader))
        else:
            return None
    # A vertex variant may be shipped without its corresponding pixel pass.
    if not pixels or any(key not in vertices for key, _ in pixels):
        return None

    ensure_asset_include(staging, "fullscreen_triangle.hlsl")
    ensure_asset_include(staging, "projection_abi.hlsl")
    _stage_library(staging)
    source = "\n".join([
        FEATURE_MARKER, ENTRY_MARKER + "mainVS mainPS", asset("post_smaa_bindings.hlsl"),
        "#if VERTEX_SHADER", asset("post_smaa_vertex.hlsl"),
        "#elif PIXEL_SHADER", asset("post_smaa_pixel.hlsl"), "#endif",
    ])
    executions = {}
    for key, pixel in pixels:
        vertex = vertices[key]
        draw = FullscreenPass(
            _PHASES[key[0]], {0: "random", 5: "projection"}, size=(80, 48), smooth=False,
            texture_sizes={"tArea": (160, 560), "tSearch": (64, 16)},
        )
        executions[pixel["selector"]] = {
            "vertex_selector": vertex["selector"],
            **draw.execution(blobs[pixel["bundle_index"]], vertex=blobs[vertex["bundle_index"]]),
        }
    return emit_validated_module(
        staging, shaders, blobs, compiler,
        recipe_name="post_smaa", shared_source=source, executions=executions,
    )
