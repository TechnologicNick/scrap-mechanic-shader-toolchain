"""Specialize compute kernels and derive the dispatch ABI from the original DXBC."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..hlsl import FEATURE_MARKER
from ..reflect import ShaderReflector
from ..slice_hlsl import ENTRY_MARKER
from .abi_names import ReflectedNames
from .common import (
    asset, emit_validated_module, ensure_asset_include, ensure_recovered_cbuffer_include,
)


@dataclass(frozen=True)
class ComputePass:
    """Supply the working set, launch grid and initial data absent from reflection.

    Size is in pixels, groups in thread groups. With only a size we cover the
    image. With only groups we allocate a word or pixel grid at dispatch size.
    Structured buffer profiles are (element count, initialization pattern).
    """

    fixture: str = ""
    size: tuple[int, int] | None = None
    groups: tuple[int, int] | None = None
    constants: dict[int, str] = field(default_factory=dict)
    inputs: dict[int, tuple[int, str]] = field(default_factory=dict)
    outputs: dict[int, tuple[int, str]] = field(default_factory=dict)

    def execution(self, abi: dict[str, Any]) -> dict[str, Any]:
        group = abi["thread_group"]
        if group[2] != 1:
            raise ValueError(f"{self.fixture}: expected a two-dimensional dispatch")
        if self.groups:
            dispatch = (group[0] * self.groups[0], group[1] * self.groups[1])
        else:
            dispatch = self.size or (group[0], group[1])
        width, height = self.size or dispatch
        if min(width, height, *dispatch) < 1:
            raise ValueError("invalid dispatch or image size")

        constants, samplers, textures, inputs, outputs = [], [], [], [], []
        channels = []
        for resource in abi["resources"]:
            slot, kind = resource["bind_point"], resource["type"]
            if resource["bind_count"] != 1:
                raise ValueError(f"unsupported binding array {resource['name']}")
            if kind == 0:
                constants.append({"slot": slot, "profile": self.constants[slot]})
            elif kind == 2 and resource["dimension"] == 4:
                textures.append(slot)
            elif kind == 3:
                samplers.append({
                    "slot": slot, "filter": "point" if "Point" in resource["name"] else "linear",
                    "comparison": bool(resource["flags"] & 2),
                })
            elif kind == 4 and resource["dimension"] == 4 and resource["return_type"] == 5:
                if slot != len(channels):
                    raise ValueError("typed UAV textures must occupy consecutive slots from u0")
                # D3D_SIF_TEXTURE_COMPONENTS encodes the number of lanes minus one.
                channels.append(1 + ((resource["flags"] & 0xC) >> 2))
            elif kind in (5, 6):
                elements, profile = (self.inputs if kind == 5 else self.outputs)[slot]
                # SM5 structured resources expose their byte stride in NumSamples.
                stride = resource["samples"]
                if not 4 <= stride <= 2048 or stride % 4 or elements < 1:
                    raise ValueError(f"invalid structured layout for {resource['name']}")
                (inputs if kind == 5 else outputs).append({
                    "slot": slot, "elements": elements, "stride": stride, "profile": profile,
                })
            else:
                raise ValueError(f"{self.fixture}: unsupported resource {resource['name']}")
        if not (outputs or channels):
            raise ValueError(f"{self.fixture}: no writable resources")

        return {
            "kind": "compute", "fixture": self.fixture,
            "width": width, "height": height,
            "dispatch_width": dispatch[0], "dispatch_height": dispatch[1],
            "thread_group": group,
            "texture_slots": textures, "texture_kinds": ["2d"] * len(textures),
            "constant_buffers": constants, "samplers": samplers,
            "structured_inputs": inputs, "structured_outputs": outputs,
            "output": "color", "texture_outputs": bool(channels),
            "output_components": max(channels, default=1),
            "output_targets": len(channels) or 1,
            "output_target_components": channels or [1],
        }


def apply_compute_recipe(
    staging: Path,
    records: list[dict[str, Any]],
    blobs: list[bytes],
    compiler: Any,
    *,
    name: str,
    dispatch: ComputePass | Callable[[list[str], list[int]], ComputePass],
    includes: tuple[str, ...] = (),
    recovered: tuple[tuple[str, str], ...] = (),
    kernel: str = "",
) -> dict[str, Any] | None:
    shaders = [s for s in records if s["source_name"] == name]
    if not shaders or any(
        s["stage"] != "compute" or s["entry_point"] != "mainCS"
        or "COMPUTE_SHADER" not in s["defines"] for s in shaders
    ):
        return None
    if len({s["selector"] for s in shaders}) != len(shaders):
        return None

    for helper in includes:
        ensure_asset_include(staging, helper + ".hlsl")
    if recovered:
        names = ReflectedNames.read(shaders, blobs, compiler)
        for buffer, header in recovered:
            ensure_recovered_cbuffer_include(staging, name, buffer, header + ".hlsl", names)
    body = asset((kernel or name) + ".hlsl")
    source = f"{FEATURE_MARKER}\n{ENTRY_MARKER}mainCS\n{body}"
    reflector = ShaderReflector()
    executions = {}
    for shader in shaders:
        abi = reflector.abi(blobs[shader["bundle_index"]], include_bindings=True)
        setup = dispatch(shader["defines"], abi["thread_group"]) if callable(dispatch) else dispatch
        executions[shader["selector"]] = setup.execution(abi)

    return emit_validated_module(
        staging, shaders, blobs, compiler,
        recipe_name=name, shared_source=source, executions=executions,
    )
