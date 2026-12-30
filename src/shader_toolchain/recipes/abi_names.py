"""Restore HLSL record and sampler names retained in FXC reflection.

3DMigoto flattens named types into nested anonymous structs. Top-level
declarations make these records usable as parameter types and permit the
same layout to describe a constant buffer and a structured resource.
"""

from __future__ import annotations

import re
import struct
import textwrap
from dataclasses import dataclass, field
from functools import lru_cache

from ..dxbc import parse
from ..reflect import ShaderReflector
from ..sbc import D3DCompiler


_BUFFER = re.compile(r"^// cbuffer (\w+)\s*$")
_RECORD = re.compile(r"^// +struct (\S+)\s*$")
_INSTANCE = re.compile(r"^// +} +(\w+)")
_SAMPLER = re.compile(r"^// (\w+)\s+sampler(?:_c)?\s+\S+\s+\S+\s+s(\d+)\b")
_INLINE = re.compile(r"^([ \t]*)struct\s*\{([^{}]*)}\s+(\w+)", re.MULTILINE)
_PLACEMENT = re.compile(r"[ \t]*:[ \t]*packoffset\(c\d+(?:\.[xyzw])?\)")
_MEMBER = re.compile(r"(\w+)(\[\d+\])?\s*:\s*packoffset\(")


@lru_cache(maxsize=256)
def natural_layout(declaration: str) -> str:
    """Omit redundant offsets only when FXC confirms the complete layout.

    Explicit packoffset can change instruction operand order even if the
    requested offsets are natural. Reading one field retains the entire
    buffer in RDEF, including all unused fields and nested record layouts.
    Compare the complete compiled probe to catch any packing differences.
    """
    field = _MEMBER.search(declaration)
    if not field:
        return declaration
    candidate = _PLACEMENT.sub("", declaration)
    value = field[1] + ("[0]" if field[2] else "")
    probe = f"\nfloat readLayout() : SV_Target {{ return (float){value}; }}\n"
    compiler = D3DCompiler()
    try:
        explicit, automatic = (
            compiler.compile(source + probe, "readLayout", "ps_5_0", release=True)
            for source in (declaration, candidate)
        )
    except RuntimeError:
        # A type that cannot be cast to a scalar still has a safe layout.
        return declaration
    if explicit == automatic:
        rdef = parse(explicit).chunks.get("RDEF", b"")
        if len(rdef) >= 4 and struct.unpack_from("<I", rdef)[0] == 1:
            return candidate
    return declaration


@dataclass
class ReflectedNames:
    records: dict[tuple[str, str], str] = field(default_factory=dict)
    samplers: set[tuple[str, int]] = field(default_factory=set)
    buffers: dict[str, tuple[str, ...]] = field(default_factory=dict)
    automatic: set[str] = field(default_factory=set)

    def collect(self, listing: str) -> tuple[str, ...]:
        buffer = ""
        stack = []
        order = []
        for line in listing.splitlines():
            if not line.startswith("//"):
                if line.strip():
                    break
                continue
            if match := _BUFFER.match(line):
                buffer = match[1]
                order.append(buffer)
                stack.clear()
            elif match := _SAMPLER.match(line):
                self.samplers.add((match[1], int(match[2])))
            elif buffer and (match := _RECORD.match(line)):
                stack.append(match[1])
            elif stack and (match := _INSTANCE.match(line)):
                name = stack.pop()
                if re.fullmatch(r"[a-zA-Z_]\w*", name):
                    key = (buffer, match[1])
                    if self.records.setdefault(key, name) != name:
                        # Ambiguous field in different parent types or variants.
                        self.records[key] = ""
            elif line == "// }":
                buffer = ""
                stack.clear()
        return tuple(order)

    @classmethod
    def read(cls, records: list[dict], blobs: list[bytes], compiler: D3DCompiler) -> ReflectedNames:
        result = cls()
        reflector = ShaderReflector()
        explicit = set()
        for shader in records:
            blob = blobs[shader["bundle_index"]]
            listing = compiler.to_assembly(blob)
            order = result.collect(listing.decode("utf-8", errors="replace"))
            # D3D_SIF_USERPACKED records an explicit register annotation.
            # Even a stable b0 may have been assigned by FXC automatically.
            for binding in reflector.abi(blob, include_bindings=True)["resources"]:
                if binding["type"] == 0:
                    target = explicit if binding["flags"] & 1 else result.automatic
                    target.add(binding["name"])
            if "selector" in shader:
                result.buffers[shader["selector"]] = order
        result.automatic.difference_update(explicit)
        return result

    def buffer(self, declaration: str) -> str:
        """Hoist named records in dependency order, preserving the byte layout."""
        match = re.match(r"cbuffer\s+(\w+)", declaration)
        if not match:
            return declaration
        buffer = match[1]
        if buffer in self.automatic:
            declaration = re.sub(r"[ \t]*:[ \t]*register\(b\d+\)", "", declaration, count=1)
        definitions = {}

        def hoist(member: re.Match[str]) -> str:
            indent, body, field = member.groups()
            name = self.records.get((buffer, field))
            if not name:
                return member[0]
            body = textwrap.indent(textwrap.dedent(body).strip(), "    ")
            record = f"struct {name}\n{{\n{body}\n}};\n\n"
            if definitions.setdefault(name, record) != record:
                raise ValueError(f"conflicting reflected type {name} in {buffer}")
            return f"{indent}{name} {field}"

        while True:
            result = _INLINE.sub(hoist, declaration)
            if result == declaration:
                return natural_layout("".join(definitions.values()) + result)
            declaration = result

    def sampler(self, name: str, slot: int) -> str:
        original = name.removesuffix("_s")
        if (original, slot) in self.samplers and (name, slot) not in self.samplers:
            return original
        return name
