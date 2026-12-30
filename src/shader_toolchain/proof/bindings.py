"""Connect per-shader proofs to an independently supplied cache or corpus."""

from __future__ import annotations

from pathlib import Path

from ..cache_artifacts import CacheImage, verify_packing
from ..reconstruct import ToolchainError
from ..sbc import D3DCompiler

SHADER_FIELDS = ("selector", "source_name", "stage", "entry_point", "defines", "bundle_index")


def _selector(shader: dict) -> str:
    return "SM_SHADER_" + shader["shader_key"][2:].upper()


class Bindings:
    """Check all dispatch metadata, then the actual blobs for each selected key."""

    def __init__(
        self, keys: set[str], manifest: dict | None, original_cache: Path | None,
        rebuilt_cache: Path | None, require_all: bool, restored_cache: Path | None = None,
    ):
        self.before = self.after = self.restored = None
        self.summary = {}
        self.packing = {}
        self.restored_packing = {}
        reference = manifest
        if original_cache or rebuilt_cache or restored_cache:
            compiler = D3DCompiler()
            if original_cache:
                self.before = CacheImage.read(original_cache, compiler)
                self.summary["original_cache_sha256"] = self.before.header["sha256"]
                if reference is not None:
                    self._check_metadata(reference, self.before, "original")
                reference = {**self.before.metadata, "summary": self.before.header}
            if rebuilt_cache:
                if reference is None:
                    raise ToolchainError("--rebuilt-cache requires --original-cache or --corpus")
                self.after = CacheImage.read(rebuilt_cache, compiler)
                self.summary["rebuilt_cache_sha256"] = self.after.header["sha256"]
                self._check_metadata(reference, self.after, "rebuilt")
            if restored_cache:
                if reference is None:
                    raise ToolchainError("--restored-cache requires --original-cache or --corpus")
                self.restored = CacheImage.read(restored_cache, compiler)
                self.summary["restored_cache_sha256"] = self.restored.header["sha256"]
                self._check_metadata(reference, self.restored, "restored")
            metadata = (self.before or self.after or self.restored).metadata
            self.records = {_selector(s): s for s in metadata["shaders"]}
            if len(self.records) != len(metadata["shaders"]):
                raise ToolchainError("duplicate shader keys in cache")
            expected = self.records.keys()
        elif manifest:
            expected = {shader["selector"] for shader in manifest["shaders"]}
            if len(expected) != len(manifest["shaders"]):
                raise ToolchainError("duplicate shader selectors in corpus")
        elif require_all:
            raise ToolchainError("--require-all needs a reference corpus or original cache")
        else:
            return

        if keys - expected:
            raise ToolchainError(f"{min(keys - expected)}: shader absent from reference")
        self.summary.update(reference_variants=len(expected), complete_selection=keys == expected)
        if require_all and keys != expected:
            raise ToolchainError(f"selected {len(keys)} of {len(expected)} reference shaders")

    @staticmethod
    def _check_metadata(reference: dict, image: CacheImage, label: str) -> None:
        differences = image.differences(reference, reference["summary"]["shader_cache_version"])
        if differences:
            raise ToolchainError(f"{label} cache metadata differs in {', '.join(differences)}")

    def check(
        self, shader: dict, original: bytes, rebuilt: bytes | None, restored: bytes | None = None,
    ) -> None:
        if not (self.before or self.after or self.restored):
            return
        key = shader["selector"]
        record = self.records[key]
        if any(shader.get(k) != record[k] for k in SHADER_FIELDS if k != "selector"):
            raise ToolchainError(f"{key}: cache shader descriptor differs")
        if self.before and original != self.before.shader(record):
            raise ToolchainError(f"{key}: original shader differs from the original cache")
        for image, provided, packing in (
            (self.after, rebuilt, self.packing),
            (self.restored, restored if restored is not None else rebuilt, self.restored_packing),
        ):
            if not image or provided is None:
                continue
            packed = image.shader(record)
            packing[key] = {
                **verify_packing(key, provided, packed),
                "packed_matches_original": packed == original,
            }

    def report(self, result: dict) -> None:
        summary = result["summary"]
        summary.update(self.summary)
        for image, packing, prefix in (
            (self.after, self.packing, ""), (self.restored, self.restored_packing, "restored_"),
        ):
            if not image:
                continue
            result[prefix + "packing"] = packing
            summary[prefix + "packed_checked"] = len(packing)
            for name in ("packed_exact", "packed_chunks_exact", "packed_matches_original"):
                summary[prefix + name] = sum(row[name] for row in packing.values())
