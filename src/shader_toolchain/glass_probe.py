"""Replay a glass shader at its final alpha max.

The diagnostic changes only that max. It repairs a mismatch in older lifts
or deliberately introduces one in a copy of the corrected FXC binary.
The actual compiler output and its ordered validation stay independent.
"""

from __future__ import annotations

import hashlib
import json
import struct
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from . import dxbc, operand_order
from .gpu_fuzz import invoke_harness, texture_inputs
from .material_fixture import material_vertex
from .proof.batch import prove_corpus
from .proof.glass import alpha_premise, frame_first_max
from .proof.solver import SUCCESS, Evidence, verify_bytecodes
from .proof.tokens import decode
from .publish import publish_new
from .reconstruct import ToolchainError, repository_root
from .reflect import ShaderReflector, check_stage_linkage
from .sbc import D3DCompiler


EXAMPLE = "EC21452B378AE81B"
_SEED = 0x534D5F5348415245
# Include ordinary and signed zeros, two subnormals and a positive control.
_WORDS = (0x80000000, 0, 1, 0x80000001, 0x3F000000)
_SIDES = ("original", "fxc", "isolated", "restored")
_MATERIALS = {"main_part", "main_asset", "main_character", "main_block"}


def is_transparent_glass(row: dict) -> bool:
    return (row["source_name"] in _MATERIALS and row["stage"] == "pixel"
            and {"PS_GLASS", "PS_PERM_TRANSPARANT_SURFACE"}.issubset(row["defines"]))


def archive_name(selector: str) -> str:
    if selector == "SM_SHADER_" + EXAMPLE:
        return "glass-probe.zip"
    return f"glass-probe-{selector[10:]}.zip"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _isolate(fxc: bytes, plan: list[list[int]]) -> tuple[bytes, int]:
    """Independently decode both programs and require one plain scalar swap."""
    if not plan:
        raise ToolchainError("the glass probe needs a final alpha max swap")
    offset, mask = plan[-1]
    left = decode(dxbc.parse(fxc))
    op = next((x for x in left.body if x.offset == offset), None)
    if not op or op.name != "max" or op.args[0].lanes != (3,) or mask != 8:
        raise ToolchainError("last restored instruction is not the expected scalar max")
    dst, a, b = op.args
    if dst.slot != "o0" and frame_first_max(fxc) != offset:
        following = left.body[left.body.index(op) + 1:]
        if (not following or following[0].name != "mov"
                or following[0].args[0].slot != "o0" or following[0].args[0].lanes != (3,)
                or following[0].args[1].slot != dst.slot or following[0].args[1].lanes[-1] != 3):
            raise ToolchainError("the max does not feed SV_Target0.w directly")
    changed = operand_order.apply(fxc, ((offset, mask),)).bytecode
    right = decode(dxbc.parse(changed))
    expected = replace(op, args=(dst, b, a))
    if a == b or replace(left, body=[expected if x is op else x for x in left.body]) != right:
        raise ToolchainError("diagnostic binary changed more than one max operand pair")
    return changed, offset


@dataclass(frozen=True)
class Diagnostic:
    bytecode: bytes
    offset: int
    control: Evidence | None = None

    def metadata(self) -> dict:
        if self.control is None:
            return {"format_version": 1}
        return {
            "format_version": 2,
            "control": {"before": "fxc", "after": "isolated",
                        "query_sha256": self.control.record["query_sha256"]},
        }


def diagnose(
    original: bytes, fxc: bytes, proof: Evidence, *, cross_check: bool, timeout_ms: int = 10000,
) -> Diagnostic:
    """Keep the one-swap experiment separate from the proof of the shipped output."""
    row = proof.record
    ordered = row.get("restored", row)
    if (row["status"] not in SUCCESS or ordered["status"] not in SUCCESS - {"conditional"}
            or ordered.get("assumptions")):
        raise ToolchainError("expected an ordered proof of the glass program")
    if alpha_premise(proof):
        swapped, offset = _isolate(fxc, ordered["operand_order"]["swaps"])
        return Diagnostic(swapped, offset)

    offset = frame_first_max(fxc)
    if offset is None or frame_first_max(original) is None:
        raise ToolchainError("expected both glass alphas to take max of the frame sample and opacity")
    swapped, _ = _isolate(fxc, [[offset, 8]])
    control = verify_bytecodes(fxc, swapped, cross_check=cross_check, timeout_ms=timeout_ms)
    if (control.record["status"] != "conditional" or control.record.get("symmetry_instances") != {"max": 1}
            or not alpha_premise(control)):
        raise ToolchainError("expected exactly one max premise feeding both diagnostic alpha outputs")
    return Diagnostic(swapped, offset, control)


def _glass_slot(program: bytes) -> int:
    """Character materials bind CB_COLOR before CB_GLASS."""
    abi = ShaderReflector().abi(program, include_bindings=True)
    slots = [r["bind_point"] for r in abi["resources"]
             if r["type"] == 0 and r["name"] == "CB_GLASS" and r["bind_count"] == 1]
    buffers = [cb for cb in abi["constant_buffers"] if cb["bind_point"] in slots]
    if len(slots) != 1 or len(buffers) != 1:
        raise ToolchainError("expected one reflected CB_GLASS")
    variables = buffers[0]["variables"]
    members = variables[0]["type"]["members"] if variables and variables[0]["offset"] == 0 else []
    if [(m["offset"], m["class"], m["type"]) for m in members[:2]] != [(0, 0, 3), (4, 0, 3)]:
        raise ToolchainError("expected two initial float opacity fields in CB_GLASS")
    return slots[0]


def _check_capture(
    directory: Path, report: dict, device: str, filtering: str, word: int, slot: int = 0,
) -> tuple:
    """Check all 512 words against the harness verdict, including NaN and zero bits."""
    names = (f"cb{slot}", "t15", "baseline", "candidate")
    raw = [(directory / (name + ".bin")).read_bytes() for name in names]
    constants, frame, a, b = raw
    if (len(constants) != 65536 or constants[:8] != struct.pack("<ff", -1.0, -1.0)
            or len(frame) != 8 * 8 * 16 or any(v != word for v, in struct.iter_unpack("<12xI", frame))):
        raise ToolchainError("glass constant or frame input differs from the requested bits")
    if len(a) != len(b) or len(a) != 512 * 4:
        raise ToolchainError("incomplete glass render targets")
    left, right = struct.unpack("<512I", a), struct.unpack("<512I", b)
    diff = sum(x != y for x, y in zip(left, right, strict=True))
    filters = [s["filter"] for s in report["samplers"] if s["slot"] == 11]
    buffers = [c["profile"] for c in report["constant_buffers"] if c["slot"] == slot]
    if (not report["bitwise"] or report["driver"] != device or report["stage"] != "pixel"
            or report["seed"] != _SEED or report["tested_cases"] != 1
            or (report["width"], report["height"], report["output_targets"]) != (8, 8, 2)
            or report["compared_values"] != len(left) or report["exact_values"] != len(left) - diff
            or report.get("differing_values", 0) != diff or buffers != ["material"]
            or report["passed"] != (diff == 0) or filters != [filtering]):
        raise ToolchainError("glass comparison does not match the device readback")
    if diff:
        replay = report["replay"]
        if (replay["baseline_changed_values"] or replay["candidate_changed_values"]
                or replay["pair_differing_values"] != diff):
            raise ToolchainError("glass difference did not reproduce on the same inputs")
    hashes = dict(zip(names, map(_sha, raw), strict=True))
    return hashes, left, right


def _measure(root: Path, harness: Path, execution: dict, paths: dict, name: str, slot: int) -> dict:
    for sampling in ("linear", "point"):
        samplers = [dict(s, filter=sampling) if s["slot"] == 11 else s for s in execution["samplers"]]
        for word in _WORDS:
            for side, program in paths.items():
                target = root / name / f"{sampling}-{word:08x}" / side
                target.parent.mkdir(parents=True, exist_ok=True)
                report = invoke_harness(
                    harness, root / "vertex.dxbc", paths["original"], program, cases=1, seed=_SEED,
                    width=8, height=8, dispatch_width=8, dispatch_height=8, shader_stage="pixel",
                    textures=texture_inputs(execution, 8, 8), constant_buffers=execution["constant_buffers"],
                    samplers=samplers, smooth_texture_slots=execution["smooth_texture_slots"],
                    monochrome_texture_slots=[], structured_inputs=execution["structured_inputs"],
                    structured_output_elements=0, structured_output_stride=4, structured_outputs=[],
                    output_kind="color", output_components=4, output_targets=2,
                    output_target_components=[4, 4], texture_outputs=True, thread_group=[1, 1, 1],
                    warp=name == "warp", driver_defaults=False, bitwise=True, absolute_tolerance=0,
                    relative_tolerance=0, ulp_tolerance=0, fixture="mesh-material", failure_dir=None,
                    capture_dir=target, glass_alpha_word=word,
                    **({"glass_buffer_slot": slot} if slot else {}),
                )
                (target / "report.json").write_bytes((json.dumps(report, indent=2) + "\n").encode())
    return _summarize(root, name, slot)


def _summarize(root: Path, name: str, slot: int = 0) -> dict:
    """Derive every displayed pixel and counter from the captured files."""
    device = {"cases": [], "differences": {side: 0 for side in _SIDES if side != "original"}}
    for sampling in ("linear", "point"):
        for word in _WORDS:
            case = {"filter": sampling, "frame_alpha": word, "captures": {}, "alpha": {}}
            for side in _SIDES:
                target = root / name / f"{sampling}-{word:08x}" / side
                report = json.loads((target / "report.json").read_bytes())
                hashes, left, right = _check_capture(target, report, name, sampling, word, slot)
                for key in ("adapter", "device_flags", "feature_level"):
                    if device.setdefault(key, report[key]) != report[key]:
                        raise ToolchainError("glass probe device changed between draws")
                if side == "original" and left != right:
                    raise ToolchainError("glass control draw was unstable")
                for key in (f"cb{slot}", "t15", "baseline"):
                    if case.setdefault(key, hashes[key]) != hashes[key]:
                        raise ToolchainError(f"{key} changed between glass draws")
                diff = len(left) - report["exact_values"]
                if side != "original":
                    device["differences"][side] += diff
                case["captures"][side] = {
                    "candidate_sha256": hashes["candidate"], "different": diff,
                    "alpha_different": sum(x != y for x, y in zip(left[3::4], right[3::4], strict=True)),
                }
                # Target-major order, 8×8 RGBA32F. Keep the two W channels
                # for the offline viewer. All channels remain in the archive.
                case["alpha"][side] = list(right[3::4])
            device["cases"].append(case)
    return device


def probe_glass(
    corpus: Path, *, selector: str = EXAMPLE, device: str = "both", harness: Path | None = None,
    evidence: Path | None = None, cross_check: bool = False,
) -> dict:
    if device not in ("hardware", "warp", "both"):
        raise ValueError(f"unknown D3D11 device {device}")
    harness = harness or repository_root() / "build/gpu_diff/sm-gpu-diff.exe"
    if not harness.is_file():
        raise ToolchainError(r"Build the GPU harness with .\scripts\build-gpu-harness.ps1 first")
    if evidence:
        if evidence.exists() or evidence.is_symlink() or evidence.resolve().is_relative_to(corpus.resolve()):
            raise ToolchainError("glass evidence needs a new directory outside the corpus")
        evidence.parent.mkdir(parents=True, exist_ok=True)
    key = selector.upper().removeprefix("SM_SHADER_")
    rows = json.loads((corpus / "manifest.json").read_bytes())["shaders"]
    row = next((s for s in rows if s["selector"] == "SM_SHADER_" + key), None)
    fixture = row.get("semantic_execution", {}) if row else {}
    if (not row or not is_transparent_glass(row)
            or fixture.get("fixture") != "mesh-material" or fixture.get("output_target_components") != [4, 4]
            or fixture.get("width") != 8 or fixture.get("height") != 8
            or 15 not in fixture.get("texture_slots", [])
            or not any(s["slot"] == 11 and s["filter"] == "linear" for s in fixture.get("samplers", []))):
        raise ToolchainError("glass probe requires a transparent glass material pixel shader")
    with tempfile.TemporaryDirectory(dir=evidence.parent if evidence else None) as temp:
        root = Path(temp) / "glass"
        result = prove_corpus(
            corpus, selector=key, shared=corpus / "semantic", jobs=1, cross_check=cross_check,
            restore_order=True, evidence=root / "proof",
        )
        proof = result["shaders"][0]
        source = root / "proof" / key
        ordered = source / "restored" if "restored" in proof else source
        paths = {
            "original": source / "original.dxbc", "fxc": source / "rebuilt.dxbc",
            "isolated": root / "last-max.dxbc", "restored": ordered / "rebuilt.dxbc",
        }
        if proof["status"] not in SUCCESS:
            raise ToolchainError(f"{key}: glass validation failed ({proof['status']})")
        query = (source / "query.smt2").read_bytes().decode() if proof.get("query_sha256") else ""
        diagnostic = diagnose(paths["original"].read_bytes(), paths["fxc"].read_bytes(),
                              Evidence(proof, query), cross_check=cross_check)
        paths["isolated"].write_bytes(diagnostic.bytecode)
        if diagnostic.control:
            (root / "control.smt2").write_bytes(diagnostic.control.smt2.encode())
        slot = _glass_slot(paths["original"].read_bytes())
        if {"slot": slot, "profile": "material"} not in fixture.get("constant_buffers", []):
            raise ToolchainError(f"missing material constants for CB_GLASS at b{slot}")
        vertex = material_vertex(D3DCompiler(), row["defines"], row["source_name"])
        (root / "vertex.dxbc").write_bytes(vertex)
        for file in paths.values():
            check_stage_linkage(vertex, file.read_bytes())
        devices = ("hardware", "warp") if device == "both" else (device,)
        report = {
            **diagnostic.metadata(), "selector": row["selector"], "offset": diagnostic.offset,
            "glass_buffer_slot": slot,
            "seed": hex(_SEED), "harness_sha256": _sha(harness.read_bytes()),
            "vertex_sha256": _sha(vertex), "programs": {k: _sha(f.read_bytes()) for k, f in paths.items()},
            "devices": {d: _measure(root, harness, fixture, paths, d, slot) for d in devices},
        }
        if evidence:
            (root / "glass.json").write_bytes((json.dumps(report, indent=2) + "\n").encode())
            publish_new(root, evidence)
        return report
