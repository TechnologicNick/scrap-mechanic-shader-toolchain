"""Serialize FXC chunks with the public vkd3d-shader API (1.7 or later)."""

from __future__ import annotations

import ctypes as C
import os
from functools import cache
from pathlib import Path

from .dxbc import parse
from .reconstruct import ToolchainError, repository_root


class _Code(C.Structure):
    _fields_ = [("data", C.c_void_p), ("size", C.c_size_t)]


class _Section(C.Structure):
    _fields_ = [("tag", C.c_uint32), ("data", _Code)]


def library_path() -> Path:
    configured = os.environ.get("SM_VKD3D_SHADER")
    return Path(configured) if configured else repository_root() / "build/vkd3d/libvkd3d-shader-1.dll"


@cache
def _library() -> C.CDLL:
    path = library_path()
    try:
        lib = C.CDLL(str(path.resolve(strict=True)))
        lib.vkd3d_shader_serialize_dxbc.argtypes = [
            C.c_size_t, C.POINTER(_Section), C.POINTER(_Code), C.c_void_p,
        ]
        lib.vkd3d_shader_serialize_dxbc.restype = C.c_int
        lib.vkd3d_shader_free_shader_code.argtypes = [C.POINTER(_Code)]
        lib.vkd3d_shader_free_shader_code.restype = None
    except (OSError, AttributeError) as error:
        raise ToolchainError(
            f"Cannot load vkd3d-shader from {path}. Run scripts/get-dxbc-writer.ps1 "
            "or set SM_VKD3D_SHADER to a vkd3d-shader 1.7+ library."
        ) from error
    return lib


def serialize(chunks: dict[str, bytes]) -> bytes:
    """Preserve section order, including all reflection and signature data."""
    lib = _library()
    sections = (_Section * len(chunks))(*(
        _Section(int.from_bytes(name.encode("ascii"), "little"), _Code(C.cast(data, C.c_void_p), len(data)))
        for name, data in chunks.items()
    ))
    result = _Code()
    status = lib.vkd3d_shader_serialize_dxbc(len(sections), sections, C.byref(result), None)
    if status < 0:
        raise ToolchainError(f"vkd3d-shader could not serialize the DXBC sections ({status})")
    try:
        bytecode = C.string_at(result.data, result.size)
    finally:
        lib.vkd3d_shader_free_shader_code(C.byref(result))
    if list(parse(bytecode).chunks.items()) != list(chunks.items()):
        raise ToolchainError("DXBC serializer changed the supplied sections")
    return bytecode
