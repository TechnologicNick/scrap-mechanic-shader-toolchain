"""Reconstruct the binding declarations used by recipes directly from SM5 reflection."""

from __future__ import annotations

import re

from .reflect import ShaderReflector


def _identifier(name: str) -> str:
    if not re.fullmatch(r"[a-zA-Z_]\w*", name, re.ASCII):
        raise ValueError(f"expected a reflected HLSL identifier, got {name!r}")
    return name


def _field(name: str, kind: dict, indent: str, offset: int | None = None) -> str:
    """Keep record members relative. Only outer variables have packoffsets."""
    suffix = f"[{kind['elements']}]" if kind["elements"] else ""
    tail = f" {_identifier(name)}{suffix}"
    if offset is not None:
        if offset % 4:
            raise ValueError(f"unaligned cbuffer field {name}")
        register, lane = divmod(offset // 4, 4)
        component = ("", ".y", ".z", ".w")[lane]
        tail += f" : packoffset(c{register}{component})"
    if kind["class"] == 5:  # D3D_SVC_STRUCT
        fields = "".join(_field(m["name"], m, indent + "  ") for m in kind["members"])
        return f"\n{indent}struct\n{indent}{{\n{fields}{indent}}}{tail};\n\n"
    if kind["class"] not in (0, 1, 2, 3):
        raise ValueError(f"unsupported cbuffer type for {name}")
    prefix = "row_major " if kind["class"] == 2 else ""
    spelling = _identifier(kind["type_name"])
    if spelling == "dword":
        spelling = "uint"
    return f"{indent}{prefix}{spelling}{tail};\n"


def _graphics_resource(resource: dict, buffers: dict[str, dict]) -> str:
    kind, slot = resource["type"], resource["bind_point"]
    # FXC prefixes entry-point uniform parameters with '$' in reflection.
    name = _identifier(resource["name"].removeprefix("$"))
    if resource["bind_count"] != 1:
        raise ValueError(f"unsupported resource array {name}")
    if kind == 3:
        sampler = "SamplerComparisonState" if resource["flags"] & 2 else "SamplerState"
        return f"{sampler} {name} : register(s{slot});\n"
    if kind == 2 and resource["return_type"] == 5:
        shape = {4: "2D", 5: "2DArray", 8: "3D", 9: "Cube", 10: "CubeArray"}
        dimension = shape.get(resource["dimension"])
        if dimension:
            # D3D_SIF_TEXTURE_COMPONENTS stores the lane count minus one.
            lanes = ("", "2", "3", "4")[(resource["flags"] >> 2) & 3]
            return f"Texture{dimension}<float{lanes}> {name} : register(t{slot});\n"
    if kind == 5 and resource["samples"] == 4 and name in buffers:
        variables = buffers[name]["variables"]
        if len(variables) == 1 and variables[0]["type"]["type"] == 19:  # D3D_SVT_UINT
            return f"StructuredBuffer<uint> {name} : register(t{slot});\n"
    raise ValueError(f"unsupported graphics resource {name}")


def recipe_declarations(reflector: ShaderReflector, code: bytes) -> str:
    """Provide the same inputs to the binding merger as a mechanical lift.

    Compute kernels declare their own SRVs and UAVs. Graphics recipes also
    need samplers, texture dimensions and structured input types.
    """
    abi = reflector.abi(code, include_bindings=True, include_buffer_names=True)
    buffers = {b["name"]: b for b in abi["constant_buffers"]}
    lines = ["// Reflected recipe inputs only. See semantic/ for executable HLSL.\n"]
    for buffer in abi["constant_buffers"]:
        if buffer["type"] != 0:
            continue
        name, slot = _identifier(buffer["name"]), buffer["bind_point"]
        if slot < 0:
            raise ValueError(f"missing binding for cbuffer {name}")
        lines.append(f"\ncbuffer {name} : register(b{slot})\n{{\n")
        for field in buffer["variables"]:
            lines.append(_field(field["name"], field["type"], "  ", field["offset"]))
        lines.append("}\n")
    if abi["version"] >> 16 != 5:  # D3D11_SHVER_COMPUTE_SHADER
        for resource in abi["resources"]:
            if resource["type"] != 0:
                lines.append(_graphics_resource(resource, buffers))
    return "".join(lines)
