"""Recover a single, stage-aware binding header from mechanical declarations.

The compiler prunes unused resources. We can therefore share a declaration
across the entire stage, provided the same name always means the same type.
Only a few overloaded names require a choice of layouts. In stages where the
low material slots shift, FXC allocates them after it drops unused buffers.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from graphlib import TopologicalSorter
from pathlib import Path

from ..hlsl import BINDINGS_BEGIN, BINDINGS_END, FEATURE_MARKER, module_variants

_DECLARATION = re.compile(
    r"^(?:cbuffer\s+(\w+)\s*:\s*register\(b(\d+)\)\s*\{.*?^\}"
    r"|(?:Sampler\w*|Texture\w*|StructuredBuffer)(?:<\w+>)?\s+(\w+)"
    r"\s*:\s*register\(([st])(\d+)\);)",
    re.MULTILINE | re.DOTALL,
)
_MATERIAL_SLOT = re.compile(r"\s*:\s*register\(b[012]\)")

# Hide optional declarations in the single-permutation view. A guard may be
# broader than actual usage since some calculations compile away completely.
_GUARD = {
    "CB_BONES": "VS_SKEL_ANIM",
    "CB_VOXEL_TERRAIN": "VS_LOD || VS_TESS",
    "CB_CHUNK": "VERTEX_SHADER || MAX_MATERIAL_COUNT > 1",
    "CB_PICKING": "VS_PICKING_BUFFER",
    "CB_LASER_DISPLACEMENT": "VS_LASER_DISPLACEMENT",
    "CB_PAINT_PALETTE": "TRANSFER_ACCENT_COLOR",
    "CB_UVFRAME": "VS_UV_ANIM",
    "CB_UV_PLANAR_WORLD_SPACE": "VS_UV0_PLANAR_WORLD_SPACE",
    "CB_UV_SCROLL": "VS_UV0_SCROLL || VS_UV1_SCROLL",
    "CB_UV_STEP": "VS_UV0_STEP || VS_UV1_STEP",
    "CB_WAVE": "VS_WAVE || VS_WAVE_NO_SCALE",
    "CB_TILING": "PS_CUSTOM_TILING",
    "CB_GRUNGE": "PS_GRUNGE && !PS_SHADER_QUALITY_LOW",
    "CB_IMPOSTORS_INFO": "PS_PERM_IMPOSTOR",
    "CB_PASS": "PS_PERM_CHARACTER_ICON",
    "CB_TEXTURE_ARRAY_INDICES": "PS_TEXTURE_ARRAYS && !INDEX_IN_UV0",
    "CB_VISUALIZATION_COLOR": "PS_PERM_VISUALIZATION",
    "CB_REFLECTIONS": "PS_REFLECTION_MULTI",
    "CB_DISSOLVE": "TRANSFER_CUTOFF && !PS_PERM_PICKING && !PS_PERM_VISUALIZATION",
    "CB_LASER": "PS_LASER",
    "CB_LIGHT_CONE": "LIGHT_CONE",
    "CB_TRANSLUCENT": "PS_MATERIAL_TRANSLUCENT",
    "CB_SCROLL_MAP": "PS_SCROLL_MAP_UV0 || PS_SCROLL_MAP_UV1",
    "CB_FLOW_MAP": "PS_FLOW_MAP_UV0 && !TERRAIN_WATER",
    "CB_PARALLAX_PLANE": "PARALLAX_PLANE",
    "CB_OFFSET_PARAMS": "PS_SET_PARAMS",
    "CB_EFFECT_PARAMS": "PS_EFFECT_PARAMS",
    "Cluster": "!PS_PERM_VISUALIZATION",
    "LightProps": "!PS_PERM_VISUALIZATION",
    "tFlowMap": "PS_FLOW_MAP_UV0 && !TERRAIN_WATER",
    "tGrunge1": "PS_GRUNGE && !PS_SHADER_QUALITY_LOW",
    "tGrunge2": "PS_GRUNGE && !PS_SHADER_QUALITY_LOW",
    "tGrunge3": "PS_GRUNGE && !PS_SHADER_QUALITY_LOW && !PS_SHADER_QUALITY_MEDIUM",
    "tDitherNoise": "TRANSFER_DITHER || TRANSFER_FILTER",
    "tWaterNormal": "TERRAIN_WATER",
    "tHeight": "VS_WATER",
    "tPushMap": "VS_PUSH || VS_PUSH_PER_VERTEX",
    "tLightMap": "PS_LIGHT_MAP",
    "tScrollMap": "PS_SCROLL_MAP_UV0 || PS_SCROLL_MAP_UV1",
    "tNorD": "PS_NOR_D_TEX",
    "tLaser": "PS_LASER",
    "tLaserMask": "PS_LASER_MASK",
    "tLaserRefraction": "PS_LASER_REFRACTION_TEXTURE",
    "tLaserFog": "PS_LASER_FOG",
    "taDif": "PS_TEXTURE_ARRAYS || SM_PARTICLES",
    "taHeight": "PARALLAX",
    "taAsg": "PS_TEXTURE_ARRAYS",
    "taNor": "PS_TEXTURE_ARRAYS",
    "tDir": "PS_DIRECTIONAL_MAP",
    "tAgs": "PS_AGS_TEX",
    "tGbufferNormal": "PS_BEND_GBUFFER_NORMAL",
    "tParallaxPlane": "PARALLAX_PLANE",
    "taCookiesFlow": "PS_FLOW_COOKIE",
    "tSSS": "PS_SSS",
    "tShadowAtlas": "!PS_SHADOW_QUALITY_OFF",
}


def _layout_guard(name: str, declaration: str) -> str:
    if name == "CB_GLASS":
        return "PS_GLASS_OPAQUE" if "fAoMultiplier" in declaration else "PS_GLASS"
    if name == "tCutoff":
        return "PS_DISSOLVE_3D" if "Texture3D" in declaration else "PS_DISSOLVE_UV0 || PS_DISSOLVE_UV1"
    if name == "tAo":
        return "PS_AO_TEX" if "<float4>" in declaration else "PS_TEMPORAL_AO_CASCADE"
    return _GUARD.get(name, "")


def stage_bindings(sources: Iterable[str]) -> str:
    """Merge identical declarations, preserving every observed b0..b2 order."""
    bodies: dict[tuple[str, str], str] = {}
    locations: dict[str, tuple[str, int]] = {}
    predecessors: dict[str, set[str]] = defaultdict(set)
    low_slots: dict[tuple[str, int], dict[tuple[str, str], str]] = defaultdict(dict)
    for source in sources:
        header = source.partition("// 3Dmigoto declarations")[0]
        implicit = {}
        for match in _DECLARATION.finditer(header):
            buffer, slot, resource, kind, index = match.groups()
            declaration = match[0]
            if buffer:
                name, kind, index = buffer, "b", int(slot)
                if index < 3:
                    guard = _layout_guard(name, declaration)
                    low_slots[name, index][name, guard] = declaration
                    implicit[index] = name
                    declaration = _MATERIAL_SLOT.sub("", declaration, count=1)
                    index = -1
            else:
                name, index = resource, int(index)
            guard = _layout_guard(name, declaration)
            key = name, guard
            if bodies.setdefault(key, declaration) != declaration:
                raise ValueError(f"unrecognized alternative declaration for {name}")
            if locations.setdefault(name, (kind, index)) != (kind, index) and not guard:
                raise ValueError(f"conflicting binding slots for {name}")
        previous = []
        for slot in sorted(implicit):
            name = implicit[slot]
            predecessors[name].update(previous)
            previous.append(name)

    # A stable one-to-one mapping can contain holes (e.g. voxel chunks
    # always occupy b2, even in a depth shader without b0 or b1).
    if len({s for _, s in low_slots}) == len(low_slots) == len(predecessors):
        for (name, slot), declarations in low_slots.items():
            locations[name] = "b", slot
            bodies.update(declarations)

    order = TopologicalSorter()
    for name in sorted(predecessors):
        order.add(name, *sorted(predecessors[name]))
    dynamic = list(order.static_order())

    def position(key: tuple[str, str]) -> tuple[str, int, str, str]:
        name, guard = key
        kind, slot = locations[name]
        if slot == -1:
            slot = dynamic.index(name) - len(dynamic)
        return kind, slot, name, guard

    lines = []
    for name, guard in sorted(bodies, key=position):
        if guard:
            lines.append(f"#if {guard}")
        lines.append(bodies[name, guard])
        if guard:
            lines.append("#endif")
        if locations[name][0] == "b":
            lines.append("")
    return "\n".join(lines).strip()


def material_bindings(raw_module: str, definitions: dict[str, list[str]]) -> str:
    """Use only the ABI from the mechanical lift. No executable lines survive."""
    variants = module_variants(raw_module, definitions)
    lines = [
        BINDINGS_BEGIN,
        "// Recovered layouts. FXC assigns unbound material slots in declaration order.",
    ]
    for stage in ("VERTEX_SHADER", "PIXEL_SHADER"):
        declarations = stage_bindings(
            variants[key] for key, flags in definitions.items() if stage in flags
        )
        if declarations:
            lines.extend([f"#if {stage}", declarations, "#endif"])
    lines.append(BINDINGS_END)
    return "\n".join(lines) + "\n"


def feature_header(
    staging: Path, source_name: str, definitions: dict[str, list[str]], *, flag: str = ""
) -> list[str]:
    """Write the recovered ABI once and start a shared, feature-specialized module."""
    root = staging / "semantic" / "include"
    root.mkdir(parents=True, exist_ok=True)
    raw = (staging / "hlsl" / f"{source_name}.hlsl").read_text(encoding="utf-8")
    header = f"{source_name}_bindings.hlsl"
    (root / header).write_text(
        material_bindings(raw, definitions), encoding="utf-8", newline="\n"
    )
    lines = [FEATURE_MARKER]
    if flag:
        lines.append(f"#define {flag} 1")
    return [*lines, f'#include "include/{header}"']
