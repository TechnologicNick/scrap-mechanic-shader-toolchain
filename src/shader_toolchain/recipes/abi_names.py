"""Restore HLSL record and sampler names retained in FXC reflection.

3DMigoto flattens named types into nested anonymous structs. Top-level
declarations make these records usable as parameter types and permit the
same layout to describe a constant buffer and a structured resource.
"""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass, field

from ..sbc import D3DCompiler


_BUFFER = re.compile(r"^// cbuffer (\w+)\s*$")
_RECORD = re.compile(r"^// +struct (\S+)\s*$")
_INSTANCE = re.compile(r"^// +} +(\w+)")
_SAMPLER = re.compile(r"^// (\w+)\s+sampler(?:_c)?\s+\S+\s+\S+\s+s(\d+)\b")
_INLINE = re.compile(r"^([ \t]*)struct\s*\{([^{}]*)}\s+(\w+)", re.MULTILINE)


@dataclass
class ReflectedNames:
    records: dict[tuple[str, str], str] = field(default_factory=dict)
    samplers: set[tuple[str, int]] = field(default_factory=set)
    buffers: dict[str, tuple[str, ...]] = field(default_factory=dict)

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
        for shader in records:
            listing = compiler.to_assembly(blobs[shader["bundle_index"]])
            order = result.collect(listing.decode("utf-8", errors="replace"))
            if "selector" in shader:
                result.buffers[shader["selector"]] = order
        return result

    def buffer(self, declaration: str) -> str:
        """Hoist named records in dependency order, preserving packoffsets."""
        match = re.match(r"cbuffer\s+(\w+)", declaration)
        if not match:
            return declaration
        buffer = match[1]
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
                return "".join(definitions.values()) + result
            declaration = result

    def sampler(self, name: str, slot: int) -> str:
        original = name.removesuffix("_s")
        if (original, slot) in self.samplers and (name, slot) not in self.samplers:
            return original
        return name
