"""Recover a single, stage-aware binding header from mechanical declarations.

The entry point slicer prunes unreferenced resources. We can therefore share a declaration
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

from ..features import specialize_features
from ..hlsl import BINDINGS_BEGIN, BINDINGS_END, FEATURE_MARKER, hlsl_tokens, module_variants
from ..specialize_calls import SPECIALIZE_MARKER
from ..slice_hlsl import ENTRY_MARKER
from .abi_names import ReflectedNames
from .common import asset, ensure_asset_include, write_recovered_cbuffer

_DECLARATION = re.compile(
    r"^(?:cbuffer\s+(\w+)(?:\s*:\s*register\(b(\d+)\))?\s*\{.*?^\}"
    r"|(?:Sampler\w*|Texture\w*|StructuredBuffer)(?:<\w+>)?\s+(\w+)"
    r"\s*:\s*register\(([st])(\d+)\);)",
    re.MULTILINE | re.DOTALL,
)
_MATERIAL_SLOT = re.compile(r"\s*:\s*register\(b[012]\)")

# Graphics passes use these bindings. A compute dispatch can bind the
# same cluster layout at another slot selected by its feature flags.
_SHARED_BUFFERS = {
    ("CB_AO_SETTINGS", "0"): "ao_settings_abi.hlsl",
    ("CB_PROJECTION", "5"): "projection_abi.hlsl",
    ("Cluster", "6"): "cluster_abi.hlsl",
    ("CB_VISUALIZATION_COLOR", "6"): "visualization_color_abi.hlsl",
    ("LightProps", "8"): "light_props_abi.hlsl",
    ("cb_hdr_settings", "9"): "auto_hdr_abi.hlsl",
    ("CB_REFLECTIONS", "11"): "reflections_abi.hlsl",
    ("CB_PERFRAME", "12"): "perframe_abi.hlsl",
}


def _layout_guard(name: str, declaration: str) -> str:
    """Only overloaded names require a choice before resolving references."""
    if name == "CB_GLASS":
        return "PS_GLASS_OPAQUE" if "fAoMultiplier" in declaration else "PS_GLASS"
    if name == "tCutoff":
        return "PS_DISSOLVE_3D" if "Texture3D" in declaration else "PS_DISSOLVE_UV0 || PS_DISSOLVE_UV1"
    if name == "tAo":
        return "PS_AO_TEX" if "<float4>" in declaration else "PS_TEMPORAL_AO_CASCADE"
    # The denoiser stores one channel per screen-space shadow. Other passes
    # use a fixed four-channel texture with the same name at t10 or t11.
    if name == "tSSS" and (match := re.fullmatch(
        r"Texture2D<float([234]?)> tSSS : register\(t4\);", declaration
    )):
        return f"PS_SSS_COUNT == {match[1] or '1'}"
    return ""


def _buffer_groups(
    names: list[str], implicit: dict[str, set[str]],
    layouts: list[tuple[tuple[str, ...], list[str]]],
) -> list[tuple[str, ...]]:
    """Reconstruct declaration order from partial RDEF lists.

    The resource binding table is sorted by register. RDEF's *definitions*
    instead preserve the source order, which also affects FXC's ordering
    of products of two constants. Every permutation can omit different
    buffers, so use a partial order rather than picking a representative.
    """
    projection, frame = "CB_PROJECTION", "CB_PERFRAME"
    views = {
        (order.index(projection) < order.index(frame), "PS_PERM_TRANSPARANT_BEHIND" in flags)
        for order, flags in layouts if projection in order and frame in order
    }
    # The transparent-behind pass includes the two camera headers in the
    # opposite order. Keep the pair adjacent only where both orders occur.
    pair = views == {(True, True), (False, False)}
    groups = {
        name: (projection, frame) if pair and name in (projection, frame) else (name,)
        for name in names
    }
    order = TopologicalSorter()
    for name in names:
        order.add(groups[name], *(groups[p] for p in sorted(implicit.get(name, ()))))
    for layout in sorted({layout for layout, _ in layouts}):
        chain = [groups[name] for name in layout if name in groups]
        for before, after in zip(chain, chain[1:]):
            if before != after:
                order.add(after, before)
    return list(order.static_order())


def stage_bindings(
    sources: Iterable[str], *, layouts: list[tuple[tuple[str, ...], list[str]]] | None = None,
) -> str:
    """Merge declarations while preserving slot assignments and RDEF order."""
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
                # Only the merged header may omit b0..b2. The individual
                # lifts must still tell us how FXC allocated each slot.
                if slot is None:
                    raise ValueError(f"missing binding slot for {buffer}")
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

    declarations = defaultdict(list)
    for name, guard in sorted(bodies, key=lambda key: (locations[key[0]], key)):
        lines = declarations[name]
        if guard:
            lines.append(f"#if {guard}")
        lines.append(bodies[name, guard])
        if guard:
            lines.append("#endif")
        if locations[name][0] == "b":
            lines.append("")
    lines = []
    buffers = [name for name in declarations if locations[name][0] == "b"]
    implicit = {name: predecessors[name] for name in buffers if locations[name][1] == -1}
    for group in _buffer_groups(buffers, implicit, layouts or []):
        if len(group) == 1:
            lines.extend(declarations[group[0]])
        else:
            projection, frame = (declarations[name] for name in group)
            lines.extend([
                "#if PS_PERM_TRANSPARANT_BEHIND",
                *projection, *frame, "#else", *frame, *projection, "#endif", "",
            ])
    for name, block in declarations.items():
        if locations[name][0] != "b":
            lines.extend(block)
    return "\n".join(lines).strip()


def material_bindings(
    raw_module: str, definitions: dict[str, list[str]], names: ReflectedNames | None = None,
) -> str:
    """Use only the ABI from the mechanical lift. No executable lines survive."""
    variants = module_variants(raw_module, definitions)
    lines = [
        BINDINGS_BEGIN,
        "// Recovered layouts. FXC assigns unbound material slots in declaration order.",
    ]
    for stage in ("VERTEX_SHADER", "PIXEL_SHADER"):
        keys = [key for key, flags in definitions.items() if stage in flags]
        layouts = [(names.buffers.get(key, ()), definitions[key]) for key in keys] if names else []
        declarations = stage_bindings((variants[key] for key in keys), layouts=layouts)
        if declarations:
            lines.extend([f"#if {stage}", declarations, "#endif"])
    lines.append(BINDINGS_END)
    return "\n".join(lines) + "\n"


def share_binding_layouts(
    staging: Path, header: str, names: ReflectedNames | None = None,
) -> str:
    """Keep pass-local slots and stage guards around shared ABI includes."""
    def replace(match: re.Match[str]) -> str:
        buffer, _, resource, kind, slot = match.groups()
        if names and kind == "s":
            sampler = names.sampler(resource, int(slot))
            return re.sub(rf"\b{resource}\b", sampler, match[0])
        declaration = names.buffer(match[0]) if names and buffer else match[0]
        filename = _SHARED_BUFFERS.get((match[1], match[2]))
        if not filename:
            return declaration
        if filename == "cluster_abi.hlsl" and names:
            graphics = specialize_features(asset(filename), {"graphics": []})["graphics"]
            if hlsl_tokens(declaration) != hlsl_tokens(graphics):
                return declaration
            ensure_asset_include(staging, filename)
        elif filename == "projection_abi.hlsl":
            # Some passes declare a shorter projection buffer at the same
            # slot. Leave it local, regardless of which pass was seen first.
            if hlsl_tokens(declaration) != hlsl_tokens(asset(filename)):
                return declaration
            ensure_asset_include(staging, filename)
        else:
            write_recovered_cbuffer(staging, filename, declaration)
        return f'#include "{filename}"'

    return _DECLARATION.sub(replace, header)


def feature_header(
    staging: Path, source_name: str, definitions: dict[str, list[str]], *,
    flag: str = "", entries: tuple[str, ...] = ("mainPS",), names: ReflectedNames | None = None,
) -> list[str]:
    """Write the recovered ABI once and start a shared, feature-specialized module."""
    root = staging / "semantic" / "include"
    root.mkdir(parents=True, exist_ok=True)
    raw = (staging / "hlsl" / f"{source_name}.hlsl").read_text(encoding="utf-8")
    header = f"{source_name}_bindings.hlsl"
    declarations = material_bindings(raw, definitions, names)
    (root / header).write_text(
        share_binding_layouts(staging, declarations, names), encoding="utf-8", newline="\n"
    )
    lines = [FEATURE_MARKER, ENTRY_MARKER + " ".join(entries), SPECIALIZE_MARKER]
    if flag:
        lines.append(f"#define {flag} 1")
    return [*lines, f'#include "include/{header}"']
