"""Prune private HLSL arguments after resolving a recovered feature set.

Only consider unambiguous definitions and direct calls. A removed argument
must be a read of a name, field or literal at *every* call site. Keep the
original spelling and order of all other expressions, including nested calls.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from functools import lru_cache


LEGACY_MARKER = "// SM_SPECIALIZE_HELPERS 1"
SPECIALIZE_MARKER = "// SM_SPECIALIZE_HELPERS 2"
_COMMENT = re.compile(r"//[^\n]*")
_NAME = re.compile(r"\b[A-Za-z_]\w*")
_DEFINITION = re.compile(r"\s*\w+\s+(\w+)\s*\(([^{}();]*)\)\s*(?::\s*\w+\s*)?\{")
_OPENING = re.compile(r"\s*\(")
_PARAMETER = re.compile(r"\s*(?:(in|out|inout)\s+)?\w+\s+(\w+)\s*")
_READ = re.compile(r"-?(?:[A-Za-z_]\w*(?:\.\w+)*|\d+(?:\.\d+)?[uf]?)")
_SEPARATOR = re.compile(r"[()\[\]{},;]")
_NUMERIC = r"(?:float|int|uint|bool)(?:[1-4](?:x[1-4])?)?"
_LOCAL = re.compile(
    rf"(?m)^[ \t]*(?:const[ \t]+)?{_NUMERIC}[ \t]+(\w+)[ \t]*=[ \t]*([^;{{}}\n]+);[ \t]*\n"
)
_PURE = re.compile(rf"{_NUMERIC}|normalize|mul|mad|dot|lerp|length|saturate|abs|max|min|rcp")
_CALL = re.compile(r"\b(\w+)\s*\(")
_MUTATION = re.compile(r"\+\+|--|(?<![=<>!])=(?!=)|<<=|>>=")
_VARIABLE = re.compile(r"(?<!\.)\b[A-Za-z_]\w*")
_ACCESSOR = re.compile(
    r"(\w+)\s+(\w+)\(\s*(\w+)\s+(\w+)\s*\)\s*\{\s*return\s+([^;{}\n]+);\s*\}"
)
_STRUCT = re.compile(r"struct\s+(\w+)\s*\{([^{}]+)\};", re.S)
_MEMBER = re.compile(
    r"\s*(?:nointerpolation\s+)?(\w+)\s+(\w+)\s*(?::\s*\w+)?\s*;"
)


@lru_cache(maxsize=4096)
def _code(text: str) -> str:
    return _COMMENT.sub(lambda m: " " * len(m[0]), text)


@lru_cache(maxsize=4096)
def _unused(text: str) -> tuple[int, int, frozenset[int]] | None:
    code = _code(text)
    match = _DEFINITION.match(code)
    if not match:
        return None
    used = set(_NAME.findall(code, match.end()))
    unused = set()
    params = match[2].split(",")
    for index, param in enumerate(params):
        formal = _PARAMETER.fullmatch(param)
        if not formal:
            return None  # defaults, arrays, semantics or unrecognized qualifiers
        if formal[1] in (None, "in") and formal[2] not in used:
            unused.add(index)
    return (match.start(1), len(params), frozenset(unused)) if unused else None


def _arguments(code: str, offset: int) -> list[tuple[int, int]]:
    opening = _OPENING.match(code, offset)
    if not opening:
        return []
    start = opening.end()
    spans = []
    depth = 0
    for match in _SEPARATOR.finditer(code, start):
        char = match[0]
        if char in "([":
            depth += 1
        elif char == ")" and depth == 0:
            return [*spans, (start, match.start())]
        elif char in ")]":
            depth -= 1
            if depth < 0:
                return []
        elif char == "," and depth == 0:
            spans.append((start, match.start()))
            start = match.end()
        elif char in "{};":
            return []
    return []


def _cuts(text: str, spans: list[tuple[int, int]], unused: set[int]):
    """Remove whole runs together with exactly one adjacent separator."""
    start = 0
    for index in range(len(spans) + 1):
        if index in unused:
            continue
        if start < index:
            if start:
                yield spans[start][0] - 1, spans[index - 1][1]
            elif index == len(spans):
                yield spans[0][0], spans[-1][1]
            else:
                first, next_arg = spans[0][0], spans[index][0]
                yield first, next_arg + len(text[next_arg:]) - len(text[next_arg:].lstrip())
        start = index + 1


def _prune_calls(declarations: list[tuple[str, str]], entries: set[str]) -> list[tuple[str, str]]:
    counts = Counter(name for name, _ in declarations)
    definitions = {}
    unused = {}
    for i, (name, text) in enumerate(declarations):
        if name in entries or counts[name] != 1:
            continue
        if info := _unused(text):
            start, arity, dead = info
            definitions[name] = (i, start, arity)
            unused[name] = set(dead)
    if not unused:
        return declarations

    sites = defaultdict(list)
    for i, (_, text) in enumerate(declarations):
        code = _code(text)
        for ref in _NAME.finditer(code):
            name = ref[0]
            if not unused.get(name):
                continue
            definition, offset, arity = definitions[name]
            spans = _arguments(code, ref.end())
            if (
                len(spans) != arity or code[:ref.start()].rstrip().endswith((".", "::"))
                or "//" in text[ref.start():spans[-1][1]]
            ):
                unused[name].clear()
                continue
            if (i, ref.start()) != (definition, offset):
                unused[name].intersection_update(
                    n for n, (a, b) in enumerate(spans) if _READ.fullmatch(text[a:b].strip())
                )
            sites[name].append((i, spans))

    edits = defaultdict(list)
    for name, positions in sites.items():
        if unused[name]:
            for i, spans in positions:
                edits[i].extend(_cuts(declarations[i][1], spans, unused[name]))
    result = declarations.copy()
    for i, cuts in edits.items():
        name, text = result[i]
        for a, b in sorted(cuts, reverse=True):
            text = text[:a] + text[b:]
        result[i] = name, text
    return result


@lru_cache(maxsize=4096)
def _prune_locals(text: str) -> str:
    """Drop unread local values initialized with pure arithmetic."""
    code = _code(text)
    candidates = list(_LOCAL.finditer(code))
    if not candidates or not _DEFINITION.match(code):
        return text
    counts = Counter(_VARIABLE.findall(code))
    for match in reversed(candidates):
        if counts[match[1]] != 1 or "//" in text[match.start():match.end()]:
            continue
        expr = match[2]
        # A second declarator, a write or a function with possible side
        # effects makes the entire statement live. Keep method calls too.
        if _MUTATION.search(expr) or any(
            not _PURE.fullmatch(call[1]) or expr[:call.start()].rstrip().endswith(".")
            for call in _CALL.finditer(expr)
        ):
            continue
        if _arguments("(" + expr + ")", 0) != [(1, len(expr) + 1)]:
            continue
        # A declaration following an unbraced control statement must stay.
        if code[:match.start()].rstrip().endswith(("{", ";", "}")):
            text = text[:match.start()] + text[match.end():]
    return text


def _project_accessors(
    declarations: list[tuple[str, str]], entries: set[str],
) -> list[tuple[str, str]]:
    """Expose the actual fields read by wrappers left after feature selection.

    Only substitute a caller's own identically named, typed record argument.
    A float3 returning a float4 field, for instance, performs an implicit
    conversion. It is not a transparent accessor. Never propagate a write
    through the by-value copy or move an expression into another scope.
    """
    counts = Counter(name for name, _ in declarations)
    unique = {name: _code(text) for name, text in declarations if counts[name] == 1}
    fields = {}
    for name, code in unique.items():
        if record := _STRUCT.fullmatch(code.strip()):
            fields[name] = {m[2]: m[1] for m in _MEMBER.finditer(record[2])}

    replacements = {}
    for name, text in declarations:
        if name in entries or name not in unique:
            continue
        # Retain documented helpers even if their implementation is trivial.
        match = _ACCESSOR.fullmatch(text)
        if not match or match[3] not in fields:
            continue
        return_type, _, record, arg, expr = match.groups()
        if field := re.fullmatch(rf"{arg}\.(\w+)", expr):
            if fields[record].get(field[1]) != return_type:
                continue
        elif call := re.fullmatch(r"(\w+)\((.+)\)", expr):
            callee = unique.get(call[1], "").strip()
            target = _DEFINITION.match(callee)
            if not target or target[1] == name or callee.split()[0] != return_type:
                continue
            params = target[2].split(",")
            args = call[2].split(",")
            if len(params) != len(args) or any(
                not re.fullmatch(r"\s*(?:in\s+)?\w+\s+\w+\s*", param)
                or not re.fullmatch(rf"\s*{arg}(?:\.\w+)*\s*", value)
                for param, value in zip(params, args)
            ):
                continue
        else:
            continue
        replacements[name] = (record, arg, expr)
    if not replacements:
        return declarations

    result = []
    for name, text in declarations:
        code = _code(text)
        definition = _DEFINITION.match(code)
        if definition and name not in replacements:
            params = {tuple(p.strip().split()) for p in definition[2].split(",")}
            for helper, (record, arg, expr) in replacements.items():
                if (record, arg) not in params or helper not in code:
                    continue
                # Do not substitute inside a nested scope that shadows the parameter.
                if re.search(rf"\b\w+\s+{arg}\b\s*(?:[=;,]|\[)", code[definition.end():]):
                    continue
                pattern = rf"\b{helper}\(\s*{arg}\s*\)"
                for site in reversed(list(re.finditer(pattern, code))):
                    if code[:site.start()].rstrip().endswith((".", "::")):
                        continue
                    if "//" in text[site.start():site.end()]:
                        continue
                    text = text[:site.start()] + expr + text[site.end():]
                code = _code(text)
        result.append((name, text))
    return result


def specialize_helpers(
    declarations: list[tuple[str, str]], entries: set[str], *, project: bool = False,
) -> str:
    """Propagate unused arguments back through chains of small wrappers."""
    can_prune_locals = not any(_PURE.fullmatch(name) for name, _ in declarations)
    while True:
        updated = _prune_calls(declarations, entries)
        if can_prune_locals:
            updated = [(name, _prune_locals(text)) for name, text in updated]
        if updated == declarations:
            if project:
                updated = _project_accessors(updated, entries)
            return "\n\n".join(text for _, text in updated)
        declarations = updated
