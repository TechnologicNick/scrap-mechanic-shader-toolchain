"""Confirm that material fixture draws observe changes to specific paths."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from shader_toolchain.gpu_fuzz import fuzz_semantic_shader
from shader_toolchain.reconstruct import ToolchainError, verify_output


# Mutate the specialized HLSL in memory. Selector IDs choose real permutations,
# and the unmodified shader has to pass first on the same adapter and seed.
WATER = "SM_SHADER_8ABE50753A1BB4A9"
GLASS = "SM_SHADER_B54EBA9AC12E4101"
REFRACTING_GLASS = "SM_SHADER_BBB9C071B5F3E290"
PROBES = [
    ("third pose", "SM_SHADER_353C0AD07B4CB6C0",
     "(vertex.posePosition2 - vertex.position) * weights.z", "float3(0, 0, 0)"),
    ("skin weights", "SM_SHADER_1442067643B60FA6",
     "SkinVertex(float4(position, 1.0), bones, vertex.weights)", "position"),
    ("laser emission", "SM_SHADER_442F82453407E722",
     "result.color.rgb += LaserEmission(position);", "result.color.rgb += 0.0;"),
    ("paint accent", "SM_SHADER_9AD3A70320CF0DE5",
     "uint accent = input.accentColor;", "uint accent = 0u;"),
    ("oriented detail", "SM_SHADER_A663DDD6F4F67D43",
     "rotated : detail", "detail : detail"),
    ("laser refraction", "SM_SHADER_2808F11190796790",
     "uv += LaserRefraction(", "uv += 0.0 * LaserRefraction("),
    ("ambient lights", WATER,
     "float3 color = (facing * intensity)", "float3 color = 16.0 + (facing * intensity)"),
    ("second light bit", WATER,
     "uint id = word * 32 + TakeBit(bits) - 256;",
     "uint id = word * 32 + TakeBit(bits) - 256; if (id == 1) lights.additive += 16.0;"),
    ("second light word", WATER,
     "uint id = word * 32 + TakeBit(bits) - 256;",
     "uint id = word * 32 + TakeBit(bits) - 256; if (id == 32) lights.additive += 16.0;"),
    ("spotlight cookie", "SM_SHADER_75EFC30A9116629D",
     "float2 uv = CookieUv(id, world);", "lights.additive += 16.0; float2 uv = CookieUv(id, world);"),
    ("fallback probe", "SM_SHADER_F4792FD6AD16BC9F",
     "blend.fallback += color * weight;", "blend.fallback += (color + 8.0) * weight;"),
    ("local probe", "SM_SHADER_F4792FD6AD16BC9F",
     "blend.local += ((weight * score) * probe.rgb) * valid;",
     "blend.local += ((weight * score) * (probe.rgb + 8.0)) * valid;"),
    *[
        (f"glass cascade {layer}", GLASS,
         "float visibility = FilterCascade(coordinate, layer, cameraFade);",
         f"float visibility = layer == {layer} ? 0.0 : FilterCascade(coordinate, layer, cameraFade);")
        for layer in range(4)
    ],
    ("glass cascade transition", GLASS,
     "lerp(adjacent, visibility, blend)", "visibility"),
    ("glass cloud shadow", GLASS,
     "visibility - CloudShadow(world)", "visibility"),
    ("glass refraction", REFRACTING_GLASS,
     "uv += offset * saturate(separation * depth);", "uv += 0.0;"),
    ("glass depth blur", REFRACTING_GLASS,
     "saturate(cb_glass.fDepthBlurRcp * separation)", "0.0"),
    ("glass indirect light", GLASS,
     "reflection += IndirectLight(input.screen.xy)", "reflection += 0.0 * IndirectLight(input.screen.xy)"),
]


def check(corpus: Path, manifest: dict, cases: int, warp: bool) -> list[dict]:
    checked = set()
    results = []
    for label, selector, original, edit in PROBES:
        options = dict(
            source_name="main_part", pixel_selector=selector, cases=cases, warp=warp,
            verify_corpus=False, manifest=manifest,
        )
        if selector not in checked:
            baseline = fuzz_semantic_shader(corpus, **options)
            if not baseline["comparison"]["passed"]:
                raise ToolchainError(f"{selector} fails before the {label} probe")
            checked.add(selector)
        report = fuzz_semantic_shader(corpus, source_replacements={original: edit}, **options)
        comparison = report["comparison"]
        reached = not comparison["passed"]
        results.append({
            "selector": selector, "path": label, "reached": reached,
            "first_case": comparison.get("failed_case"),
            "max_absolute_error": comparison["max_absolute_error"],
        })
        print(f"{'REACHED' if reached else 'MISSED '} {selector} {label}", flush=True)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--cases", type=int, default=64)
    parser.add_argument("--warp", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    verify_output(args.corpus, verify_hlsl_fingerprints=False)
    manifest = json.loads((args.corpus / "manifest.json").read_text(encoding="utf-8"))
    results = check(args.corpus, manifest, args.cases, args.warp)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 0 if all(row["reached"] for row in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
