"""Specialize the boolean feature guards in a shared HLSL module.

Operate on sets of selectors, not on the cross product of feature switches.
This preserves the original comments, layout, and spelling of every active
line. Unrecognized preprocessor syntax is left to the HLSL compiler.
"""

from __future__ import annotations

import re
from collections import defaultdict


class _Unsupported(Exception):
    pass


_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_TOKEN = re.compile(r"\w+|&&|\|\||\S")


def _condition(expression: str, flags: dict[str, set[str]], domain: set[str]) -> set[str]:
    """Evaluate !, && and || over defined(NAME) and boolean feature names."""
    tokens = iter(_TOKEN.findall(expression))
    token = next(tokens, "")

    def accept(expected: str) -> bool:
        nonlocal token
        if token != expected:
            return False
        token = next(tokens, "")
        return True

    def require(expected: str) -> None:
        if not accept(expected):
            raise _Unsupported

    def primary() -> set[str]:
        if accept("!"):
            return domain - primary()
        if accept("("):
            value = disjunction()
            require(")")
            return value
        wrapped = accept("defined")
        if wrapped:
            require("(")
        name = token
        if not _NAME.fullmatch(name) or name.startswith("__"):
            raise _Unsupported
        require(name)
        if wrapped:
            require(")")
        return flags.get(name, set()) & domain

    def conjunction() -> set[str]:
        value = primary()
        while accept("&&"):
            value &= primary()
        return value

    def disjunction() -> set[str]:
        value = conjunction()
        while accept("||"):
            value |= conjunction()
        return value

    result = disjunction()
    if token:
        raise _Unsupported
    return result


def _specialize(source: str, definitions: dict[str, list[str]]) -> dict[str, str]:
    flags: dict[str, set[str]] = defaultdict(set)
    for selector, tokens in definitions.items():
        for name in tokens:
            flags[name].add(selector)

    # Keep multi-line comments and line splicing under the real preprocessor
    # if they could hide directives.
    if "/*" in source or "\\\n" in source:
        raise _Unsupported
    result: dict[str, list[str]] = {key: [] for key in definitions}
    active = set(definitions)
    stack: list[tuple[set[str], set[str] | None]] = []
    start = 0

    def emit(chunk: str) -> None:
        if chunk:
            for selector in active:
                result[selector].append(chunk)

    for match in re.finditer(r"(?m)^[ \t]*#([^\n]*)(?:\n|$)", source):
        emit(source[start : match.start()])
        start = match.end()
        fields = match[1].partition("//")[0].strip().split(maxsplit=1)
        if not fields:
            raise _Unsupported
        kind = fields[0]
        expr = fields[1] if len(fields) == 2 else ""
        if kind in ("if", "ifdef", "ifndef"):
            if kind != "if":
                if not _NAME.fullmatch(expr):
                    raise _Unsupported
                expr = ("!" if kind == "ifndef" else "") + expr
            branch = _condition(expr, flags, active)
            stack.append((active, active - branch))
            active = branch
        elif kind in ("elif", "else", "endif") and stack:
            parent, available = stack.pop()
            if kind != "elif" and expr:
                raise _Unsupported
            if kind == "endif":
                active = parent
            elif available is None:
                raise _Unsupported
            elif kind == "else":
                active = available
                stack.append((parent, None))
            else:
                active = _condition(expr, flags, available)
                stack.append((parent, available - active))
        elif kind == "define" and re.fullmatch(r"[a-zA-Z_]\w*\s+1", expr):
            flags[expr.split()[0]].update(active)
            emit(match[0])
        else:
            raise _Unsupported
    if stack:
        raise _Unsupported
    emit(source[start:])
    return {
        key: re.sub(r"\n{3,}", "\n\n", "".join(chunks)).strip() + "\n"
        for key, chunks in result.items()
    }


def specialize_features(source: str, definitions: dict[str, list[str]]) -> dict[str, str]:
    """Keep valued permutations intact, including in a single-selector build."""
    boolean = {
        key: tokens for key, tokens in definitions.items()
        if all(_NAME.fullmatch(name) for name in tokens)
    }
    try:
        active = _specialize(source, boolean)
    except _Unsupported:
        return dict.fromkeys(definitions, source)
    return {key: active.get(key, source) for key in definitions}
