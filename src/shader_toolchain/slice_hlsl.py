"""Slice a feature-specialized HLSL module at its declared entry point.

Only the subset emitted by the shared recipes opts in. Keep whole declarations
in source order, including all overloads of a referenced name and the complete
layout of any referenced cbuffer. Unknown syntax leaves the module intact.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from functools import lru_cache

from .specialize_calls import LEGACY_MARKER, SPECIALIZE_MARKER, specialize_helpers

BINDINGS_BEGIN = "// SM_BINDINGS_BEGIN"
BINDINGS_END = "// SM_BINDINGS_END"
ENTRY_MARKER = "// SM_ENTRY_POINTS "
_ENTRIES = re.compile(r"^// SM_ENTRY_POINTS (\w+(?: +\w+)*)$", re.MULTILINE)
_COMMENT = re.compile(r"//[^\n]*")
_IDENTIFIER = re.compile(r"\b[A-Za-z_]\w*")
_BOUNDARY = re.compile(r"#.*|[{};]")
_RESOURCE = re.compile(
    r"(?:Sampler\w*|(?:RW)?(?:Texture\w*|StructuredBuffer))(?:<\w+>)?\s+(\w+)"
    r"\s*:\s*register\([stu]\d+\)\s*;"
)
_FIELD = re.compile(
    r"(?:struct\s+)?\w+\s+(\w+)(?:\[\d+\])?(\s*:\s*packoffset\(c\d+(?:\.\w+)?\))?"
)
_FUNCTION = re.compile(
    r"(?:\[numthreads\(\s*\w+\s*,\s*\w+\s*,\s*\w+\s*\)\]\s*)?\w+\s+(\w+)\s*\("
)
_STATIC = re.compile(
    r"static\s+(?:const\s+)?\w+\s+(\w+)(?:\[\w+\])?\s*=\s*([^;]+);"
)
_GROUP = re.compile(r"groupshared\s+\w+\s+(\w+)(?:\[[\w *+]+\])?\s*;")
_RECORD = re.compile(r"struct\s+(\w+)\s*\{.+\}\s*;", re.DOTALL)


class _Unsupported(Exception):
    pass


def _check_initializer(expression: str) -> None:
    """Keep commas inside constructors and arrays, reject extra declarators."""
    closing = {"(": ")", "[": "]", "{": "}"}
    stack = []
    for token in expression:
        if token in closing:
            stack.append(closing[token])
        elif token in ")]}":
            if not stack or stack.pop() != token:
                raise _Unsupported
        elif token == "," and not stack:
            raise _Unsupported
    if stack or not expression.strip():
        raise _Unsupported


def _declarations(source: str) -> Iterator[tuple[str, str]]:
    """Pair original text (including leading comments) with comment-free code."""
    code = _COMMENT.sub(lambda match: " " * len(match[0]), source)
    if any(token in code for token in ('"', "'", "/*", "\\", "*/")):
        raise _Unsupported
    start = depth = 0
    for match in _BOUNDARY.finditer(code):
        token = match[0]
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
            if depth < 0:
                raise _Unsupported
        elif token.startswith("#") and (depth or not re.fullmatch(r"#define\s+\w+\s+1\s*", token)):
            raise _Unsupported
        if depth:
            continue
        end = match.end()
        if token == "}" and code[end:end + 1] == ";":
            continue
        yield source[start:end].strip(), code[start:end].strip()
        start = end
    if depth or code[start:].strip():
        raise _Unsupported


@lru_cache(maxsize=512)
def _exports(declaration: str) -> frozenset[str]:
    """Recover the global names exported by one reflected resource or cbuffer."""
    resource = _RESOURCE.fullmatch(declaration)
    if resource:
        return frozenset([resource[1]])
    if record := _RECORD.fullmatch(declaration):
        return frozenset([record[1]])
    buffer = re.fullmatch(
        r"cbuffer\s+(\w+)\s*(?::\s*register\(b\d+\))?\s*\{(.*)\}", declaration, re.S
    )
    if not buffer:
        raise _Unsupported
    names = {buffer[1]}
    fields = buffer[2]
    names.update(re.findall(r"\bstruct\s+(\w+)\s*\{", fields))
    # Anonymous nested struct members are scoped to their containing object.
    while "{" in fields:
        fields = re.sub(r"\{[^{}]*\}", "", fields)
    explicit = None
    for field in fields.strip().removesuffix(";").split(";"):
        match = _FIELD.fullmatch(field.strip())
        if not match or (explicit is not None and bool(match[2]) != explicit):
            raise _Unsupported
        explicit = bool(match[2])
        names.add(match[1])
    return frozenset(names)


def _reachable(body: str, entries: set[str], *, specialize: str = "") -> tuple[str, set[str]]:
    declarations = []
    dependencies: dict[str, set[str]] = {}
    functions = set()
    for source, code in _declarations(body):
        if function := _FUNCTION.match(code):
            name = function[1]
            functions.add(name)
        elif other := re.match(r"(?:struct|#define)\s+(\w+)\b", code):
            name = other[1]
        elif alias := re.fullmatch(r"typedef\s+\w+\s+(\w+)\s*;", code):
            name = alias[1]
        elif variable := _STATIC.fullmatch(code):
            _check_initializer(variable[2])
            name = variable[1]
        elif variable := _GROUP.fullmatch(code):
            name = variable[1]
        else:
            raise _Unsupported
        declarations.append((name, source))
        dependencies.setdefault(name, set()).update(_IDENTIFIER.findall(code))

    pending = list(functions & entries)
    if len(pending) != 1:
        raise _Unsupported
    live: set[str] = set()
    while pending:
        name = pending.pop()
        if name not in live:
            live.add(name)
            pending.extend(dependencies.get(name, ()))
    kept = [(name, text) for name, text in declarations if name in live]
    source = "\n\n".join(text for _, text in kept)
    if specialize:
        simplified = specialize_helpers(kept, entries, project=specialize == SPECIALIZE_MARKER)
        if simplified != source:
            # An eliminated argument can be the last reference to a binding.
            return _reachable(simplified, entries)
    return source, live


def slice_entry_point(source: str, entry_point: str | None = None) -> str:
    """Follow transitive name references after feature selection, before hashing."""
    if ENTRY_MARKER not in source or source.count(BINDINGS_BEGIN) != 1:
        return source
    if "// SM_LIBRARY_BEGIN " in source:
        # A macro inside the library may reference a wrapper symbol by name.
        return source
    before, _, rest = source.partition(BINDINGS_BEGIN)
    header, _, body = rest.partition(BINDINGS_END)
    entries = _ENTRIES.findall(before)
    if len(entries) != 1 or not body or source.count(BINDINGS_END) != 1:
        return source
    roots = set(entries[0].split())
    if entry_point is not None:
        # A filter may have two axes with the very same compiler definitions.
        # The cache names the function FXC will use in that case.
        if entry_point not in roots:
            return source
        roots = {entry_point}
    try:
        # The preamble can contain only comments and the recipe's feature flag.
        if any(not code.startswith("#define") for _, code in _declarations(before)):
            return source
        policy = next((m for m in (SPECIALIZE_MARKER, LEGACY_MARKER) if m in before.splitlines()), "")
        body, live = _reachable(body, roots, specialize=policy)
        # A structured UAV can reference a record type which itself contains
        # other records. HLSL declares each type before use, so a backwards
        # walk finds the transitive layout even when mainCS names only the UAV.
        bindings = []
        declarations = list(_declarations(header))
        types = {match[1] for _, code in declarations if (match := _RECORD.fullmatch(code))}
        for text, code in reversed(declarations):
            if not _exports(code).isdisjoint(live):
                bindings.append(text)
                live.update(types.intersection(_IDENTIFIER.findall(code)))
    except _Unsupported:
        return source
    # Keep compiler inputs byte-identical where specialization has no effect.
    if policy:
        before = before.replace(policy + "\n", "", 1)
    header = "\n\n".join(reversed(bindings))
    return f"{before}{BINDINGS_BEGIN}\n{header}\n{BINDINGS_END}\n\n{body}\n"
