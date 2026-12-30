"""Bind a shader to the job table and the DXBC actually extracted from a cache."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .dxbc import parse
from .reconstruct import ToolchainError
from .sbc import D3DCompiler, parse_cache, parse_payload

# Raw fields serialized by serialize_payload. A manifest also has derived
# data (including decompiler paths) that isn't part of the cache.
_SHADER_FIELDS = ("shader_key", "bundle_index", "stage_value", "descriptor", "resource_id_indices")
_EMPTY_SIGNATURE = bytes.fromhex("00000000 08000000")


def metadata_differences(reference: dict, candidate: dict) -> list[str]:
    differences = [
        field for field in ("jobs", "resource_ids") if reference[field] != candidate[field]
    ]
    if len(reference["shaders"]) != len(candidate["shaders"]):
        differences.append("shader_count")
    else:
        for index, (left, right) in enumerate(zip(reference["shaders"], candidate["shaders"])):
            changes = [field for field in _SHADER_FIELDS if left[field] != right[field]]
            if changes:
                differences.append(f"shader {index} ({', '.join(changes)})")
                break
    return differences


@dataclass
class CacheImage:
    header: dict
    metadata: dict
    blobs: list[bytes]

    @classmethod
    def read(cls, path: Path, compiler: D3DCompiler) -> CacheImage:
        header, payload = parse_cache(path)
        metadata, bundle = parse_payload(payload)
        return cls(header, metadata, compiler.extract(bundle, metadata["shader_count"]))

    def shader(self, record: dict) -> bytes:
        return self.blobs[record["bundle_index"]]

    def differences(self, reference: dict, version: int) -> list[str]:
        differences = metadata_differences(reference, self.metadata)
        if self.header["shader_cache_version"] != version:
            differences.insert(0, "shader_cache_version")
        return differences


def verify_packing(selector: str, supplied: bytes, extracted: bytes) -> dict:
    """Require every supplied chunk to survive D3DCompressShaders byte for byte.

    The compressor can change directory order and the outer checksum. For
    min-precision compute shaders with empty ISG1 and OSG1 it also synthesizes
    the two empty legacy signatures. No other change is accepted.
    """
    left, right = parse(supplied), parse(extracted)
    changed = sorted(
        tag for tag in left.chunks.keys() | right.chunks.keys()
        if left.chunks.get(tag) != right.chunks.get(tag)
    )
    if changed and not (
        changed == ["ISGN", "OSGN"]
        and int.from_bytes(left.program[2:4], "little") == 5  # compute
        and not {"ISGN", "OSGN"} & left.chunks.keys()
        and all(right.chunks.get(tag) == _EMPTY_SIGNATURE for tag in ("ISGN", "OSGN", "ISG1", "OSG1"))
    ):
        raise ToolchainError(f"{selector}: cache packing changed DXBC chunks {', '.join(changed)}")
    return {
        "pack_input_sha256": hashlib.sha256(supplied).hexdigest(),
        "packed_dxbc_sha256": hashlib.sha256(extracted).hexdigest(),
        "packed_exact": supplied == extracted,
        "packed_chunks_exact": not changed,
        "packed_added_signatures": changed,
    }
