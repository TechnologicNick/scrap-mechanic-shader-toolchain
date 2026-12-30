"""Specialize fullscreen passes and derive their D3D11 inputs from the original shader."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..reflect import ShaderReflector
from .abi_names import ReflectedNames
from .common import asset, emit_validated_module, ensure_asset_include
from .material_bindings import feature_header

_TEXTURE_KIND = {4: "2d", 5: "2darray", 8: "3d", 9: "cube", 10: "cubearray"}


@dataclass(frozen=True)
class FullscreenPass:
    """Describe the data a test draw needs beyond what reflection can tell us."""

    fixture: str
    constants: dict[int, str]
    size: tuple[int, int] | None = (16, 12)
    mips: dict[str, int] = field(default_factory=dict)
    smooth: bool = True
    structured: dict[int, tuple[int, str]] = field(default_factory=dict)
    texture_sizes: dict[str, tuple[int, int]] = field(default_factory=dict)
    vertex_harness: str = "fullscreen_uv"

    def execution(self, blob: bytes, *, vertex: bytes | None = None) -> dict[str, Any]:
        reflector = ShaderReflector()
        resources = reflector.abi(blob, include_bindings=True)["resources"]
        textures = [r for r in resources if r["type"] == 2]
        slots = [r["bind_point"] for r in textures]
        structured = []
        samplers = []
        constant_slots = set()
        if vertex is not None:
            # The runner binds the same constants to VS and PS. A vertex-only
            # transform (e.g. cube face UV scaling) still needs its own buffer.
            for resource in reflector.abi(vertex, include_bindings=True)["resources"]:
                if resource["type"] != 0:
                    raise ValueError(f"unsupported fullscreen vertex input {resource['name']}")
                constant_slots.add(resource["bind_point"])
        for resource in resources:
            slot = resource["bind_point"]
            if resource["type"] == 0:
                constant_slots.add(slot)
            elif resource["type"] == 3:
                samplers.append({
                    "slot": slot,
                    "filter": "point" if "Point" in resource["name"] else "linear",
                    "comparison": bool(resource["flags"] & 2),
                })
            elif resource["type"] == 5:
                elements, profile = self.structured[slot]
                structured.append({
                    "slot": slot, "elements": elements, "stride": 4, "profile": profile,
                })
            elif resource["type"] != 2:
                raise ValueError(f"{self.fixture}: unsupported resource {resource['name']}")
        execution = {
            "kind": "fullscreen_uv",
            "fixture": self.fixture,
            **({"vertex_harness": self.vertex_harness} if vertex is None else {}),
            "texture_slots": slots,
            "texture_kinds": [_TEXTURE_KIND[r["dimension"]] for r in textures],
            "texture_mips": [self.mips.get(r["name"], 1) for r in textures],
            "smooth_texture_slots": slots if self.smooth else [],
            "structured_inputs": structured,
            "samplers": samplers,
            "constant_buffers": [
                {"slot": slot, "profile": self.constants[slot]} for slot in sorted(constant_slots)
            ],
        }
        if self.size is not None:
            execution["width"], execution["height"] = self.size
        if self.texture_sizes:
            if self.size is None:
                raise ValueError("per-texture dimensions require a fixed viewport")
            execution["texture_sizes"] = [
                list(self.texture_sizes.get(r["name"], self.size)) for r in textures
            ]
        return execution


def pixel_source(
    staging: Path, includes: tuple[str, ...], pixel_asset: str,
) -> str:
    """Keep the entry point in the module, alongside one include per shared phase."""
    lines = []
    for helper in includes:
        ensure_asset_include(staging, f"{helper}.hlsl")
        lines.append(f'#include "include/{helper}.hlsl"')
    return "\n".join([*lines, "", asset(pixel_asset + ".hlsl").rstrip()])


def apply_fullscreen_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
    *,
    name: str,
    draw: FullscreenPass | Callable[[list[str]], FullscreenPass],
    includes: tuple[str, ...] = (),
    triangle: bool = False,
    pixel_asset: str = "",
    flag: str = "",
) -> dict[str, Any] | None:
    shaders = [s for s in records if s["source_name"] == name]
    expected = {("pixel", "mainPS")}
    if triangle:
        expected.add(("vertex", "triangleVS"))
    if {(s["stage"], s["entry_point"]) for s in shaders} != expected:
        return None
    vertices = [s for s in shaders if s["stage"] == "vertex"]
    if len(vertices) != int(triangle):
        return None
    vertex = blobs[vertices[0]["bundle_index"]] if vertices else None
    definitions = {s["selector"]: s["defines"] for s in shaders}
    if len(definitions) != len(shaders) or any(
        f'{s["stage"].upper()}_SHADER' not in s["defines"] for s in shaders
    ):
        return None

    entries = ("triangleVS", "mainPS") if triangle else ("mainPS",)
    lines = feature_header(
        staging, name, definitions, flag=flag, entries=entries,
        names=ReflectedNames.read(shaders, blobs, compiler),
    )
    if triangle:
        ensure_asset_include(staging, "fullscreen_triangle.hlsl")
        lines.extend([
            "", "#if VERTEX_SHADER", '#include "include/fullscreen_triangle.hlsl"', "",
            asset(f"{name}_vertex.hlsl").rstrip(), "", "#elif PIXEL_SHADER",
        ])
    lines.append(pixel_source(staging, includes, pixel_asset or f"{name}_pixel"))
    if triangle:
        lines.append("#endif")
    executions = {
        s["selector"]: (draw(s["defines"]) if callable(draw) else draw).execution(
            blobs[s["bundle_index"]], vertex=vertex,
        )
        for s in shaders if s["stage"] == "pixel"
    }
    return emit_validated_module(
        staging, shaders, blobs, compiler,
        recipe_name=name, shared_source="\n".join(lines),
        executions=executions,
    )
