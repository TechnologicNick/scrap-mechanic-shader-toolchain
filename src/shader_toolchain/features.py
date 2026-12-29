"""Specialize boolean and integer feature guards in a shared HLSL module.

Operate on sets of selectors, not on the cross product of feature switches.
This preserves the original comments, layout, and spelling of every active
line. Unrecognized preprocessor syntax is left to the HLSL compiler.
"""

from __future__ import annotations

import operator
import re
from collections import defaultdict


class _Unsupported(Exception):
    pass


_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_TOKEN = re.compile(r"\w+|&&|\|\||==|!=|>=|<=|\S")
_DECIMAL = re.compile(r"0|[1-9][0-9]{0,8}")
_COMPARISONS = {
    "==": operator.eq, "!=": operator.ne, ">=": operator.ge,
    "<=": operator.le, ">": operator.gt, "<": operator.lt,
}
LIBRARY_BLOCK = re.compile(
    r"^// SM_LIBRARY_BEGIN ([A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:h|hlsl))\n"
    r"(.*?)^// SM_LIBRARY_END$", re.MULTILINE | re.DOTALL,
)


def _mask_libraries(source: str) -> tuple[str, list[str]]:
    """Keep opted-in third-party code opaque while selecting its wrapper.

    Vendor headers use full preprocessor syntax. Preserve their bytes and
    order for FXC, even when their feature guards use a different grammar.
    If they change any guard in the wrapper, let FXC evaluate the entire unit.
    """
    libraries: list[str] = []

    def mask(match: re.Match[str]) -> str:
        libraries.append(match[0])
        return f"\0{len(libraries) - 1}\0"

    if "\0" in source:
        raise _Unsupported
    wrapper = LIBRARY_BLOCK.sub(mask, source)
    if len(libraries) != source.count("// SM_LIBRARY_BEGIN") or (
        len(libraries) != source.count("// SM_LIBRARY_END")
    ):
        raise _Unsupported
    guards = set()
    for expr in re.findall(r"(?m)^[ \t]*#(?:if|ifdef|ifndef|elif)\b(.*)", wrapper):
        guards.update(_NAME.findall(expr))
    for lib in libraries:
        written = re.findall(r"(?m)^[ \t]*#[ \t]*(?:define|undef)\s+(\w+)", lib)
        if not guards.isdisjoint(written):
            raise _Unsupported
    return wrapper, libraries


def _condition(
    expression: str,
    flags: dict[str, set[str]],
    integers: dict[str, dict[str, int]],
    domain: set[str],
) -> set[str]:
    """Evaluate logical operators, defined(NAME) and NAME compared to a decimal."""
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

    def primary(*, comparison: bool = True) -> set[str]:
        if accept("!"):
            # ! binds more tightly than ==. Leave !A == 2 to the compiler.
            return domain - primary(comparison=False)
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
        defined = flags.get(name, set()) & domain
        if wrapped:
            require(")")
            return defined
        if comparison and token in _COMPARISONS:
            compare = _COMPARISONS[token]
            require(token)
            if not _DECIMAL.fullmatch(token):
                raise _Unsupported
            right = int(token)
            require(token)
        elif name not in integers:
            return defined
        else:
            compare, right = operator.ne, 0
        # Undefined identifiers evaluate to zero. A macro with value zero
        # still counts as present for defined(), #ifdef and #ifndef.
        values = integers.get(name, {})
        result = domain - defined if compare(0, right) else set()
        result.update(s for s in defined if compare(values.get(s, 1), right))
        return result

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
    integers: dict[str, dict[str, int]] = defaultdict(dict)
    for selector, tokens in definitions.items():
        for token in tokens:
            name, _, value = token.partition("=")
            flags[name].add(selector)
            if value:
                integers[name][selector] = int(value)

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
                expr = ("!" if kind == "ifndef" else "") + f"defined({expr})"
            branch = _condition(expr, flags, integers, active)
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
                active = _condition(expr, flags, integers, available)
                stack.append((parent, available - active))
        elif kind == "define" and re.fullmatch(r"[a-zA-Z_]\w*\s+1", expr):
            name = expr.split()[0]
            flags[name].update(active)
            if name in integers:
                integers[name].update(dict.fromkeys(active, 1))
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
    """Leave other value syntax, such as hex, octal and expressions, to FXC."""
    def supported(token: str) -> bool:
        name, sep, value = token.partition("=")
        return bool(_NAME.fullmatch(name) and (not sep or _DECIMAL.fullmatch(value)))

    supported_definitions = {
        key: tokens for key, tokens in definitions.items()
        if all(supported(token) for token in tokens)
    }
    try:
        if "// SM_LIBRARY_BEGIN" in source:
            wrapper, libraries = _mask_libraries(source)
            active = _specialize(wrapper, supported_definitions)
            active = {
                key: re.sub(r"\0(\d+)\0", lambda m: libraries[int(m[1])], text)
                for key, text in active.items()
            }
        else:
            active = _specialize(source, supported_definitions)
    except _Unsupported:
        return dict.fromkeys(definitions, source)
    return {key: active.get(key, source) for key in definitions}
