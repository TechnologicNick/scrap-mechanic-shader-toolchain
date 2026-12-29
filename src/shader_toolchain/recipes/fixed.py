"""Lift small passes whose bindings are named directly in the HLSL assets.

The stage and entry point are part of the original shader key. Some passes
use several entry points with identical feature flags, e.g. the two axes of
a filter. Keep those entry points distinct when extracting their call graphs.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..hlsl import FEATURE_MARKER, LOCAL_INCLUDE
from ..slice_hlsl import ENTRY_MARKER
from .common import asset, emit_validated_module, ensure_asset_include, ensure_recovered_cbuffer_include
from .fullscreen import FullscreenPass


def _stage_includes(staging: Path, name: str, bodies: list[str]) -> None:
    """Follow the includes used by the assets, including nested filter helpers."""
    pending = bodies.copy()
    copied = set()
    while pending:
        for path in LOCAL_INCLUDE.findall(pending.pop()):
            filename = path.removeprefix("include/")
            if filename in copied:
                continue
            copied.add(filename)
            if filename == "perframe_abi.hlsl":
                ensure_recovered_cbuffer_include(staging, name, "CB_PERFRAME", filename)
            else:
                ensure_asset_include(staging, filename)
                pending.append(asset(filename))


_CONSTANTS = {0: "random", 5: "projection", 9: "hdr", 12: "random"}
_SCREEN = FullscreenPass("", _CONSTANTS, size=None, smooth=False)
_SCALED = replace(_SCREEN, fixture="scaled-copy")
_GUI = FullscreenPass("", _CONSTANTS, size=None, smooth=False, vertex_harness="fullscreen_gui")
_VOLUME = FullscreenPass("", _CONSTANTS, size=None, smooth=False, mips={"tHzb": 4})


@dataclass(frozen=True)
class FixedPass:
    name: str
    draw: FullscreenPass = _SCREEN
    pixels: dict[str, str] | None = None
    vertex_entry: str = ""
    vertex_asset: str = ""
    paired: bool = False
    vertex_flag: str = ""

    def __call__(
        self, staging: Path, records: list[dict[str, Any]], blobs: list[bytes], compiler: Any
    ) -> dict[str, Any] | None:
        shaders = [s for s in records if s["source_name"] == self.name]
        pixels = self.pixels or {"mainPS": f"{self.name}_pixel"}
        expected = {("pixel", entry) for entry in pixels}
        if self.vertex_entry:
            expected.add(("vertex", self.vertex_entry))
        if {(s["stage"], s["entry_point"]) for s in shaders} != expected:
            return None
        if any(f'{s["stage"].upper()}_SHADER' not in s["defines"] for s in shaders):
            return None
        vertices = [s for s in shaders if s["stage"] == "vertex"]
        if len(vertices) != int(bool(self.vertex_entry)) or (self.paired and not vertices):
            return None

        sources = {entry: asset(f"{stem}.hlsl") for entry, stem in pixels.items()}
        if self.vertex_entry:
            vertex = asset((self.vertex_asset or f"{self.name}_vertex") + ".hlsl")
            if self.vertex_flag:
                vertex = f"#define {self.vertex_flag} 1\n" + vertex
            sources[self.vertex_entry] = vertex
        _stage_includes(staging, self.name, list(sources.values()))

        vertex_blob = blobs[vertices[0]["bundle_index"]] if self.paired else None
        executions = {
            s["selector"]: self.draw.execution(blobs[s["bundle_index"]], vertex=vertex_blob)
            for s in shaders if s["stage"] == "pixel"
        }
        shared = None
        bodies = None
        header = f"{FEATURE_MARKER}\n{ENTRY_MARKER}"
        if len(pixels) == 1:
            pixel = sources[next(iter(pixels))]
            if self.vertex_entry:
                pixel = (
                    f"#if VERTEX_SHADER\n{sources[self.vertex_entry]}"
                    f"#elif PIXEL_SHADER\n{pixel}#endif\n"
                )
            shared = header + " ".join(sources) + "\n\n" + pixel
        else:
            bodies = {
                s["selector"]: f"{header}{s['entry_point']}\n\n{sources[s['entry_point']]}"
                for s in shaders
            }
        return emit_validated_module(
            staging, shaders, blobs, compiler, recipe_name=self.name,
            bodies=bodies, shared_source=shared, executions=executions,
        )


# Only describe choices that cannot be read from reflection, such as which
# passes use a real fullscreen vertex shader and how to populate a mip chain.
FIXED_PASSES = (
    FixedPass("bloom_downres"),
    FixedPass("bloom_first_downres", FullscreenPass(
        "", {**_CONSTANTS, 12: "bloom"}, size=(64, 64), smooth=False, mips={"tHzb": 4},
    )),
    FixedPass("bloom_last_upres"),
    FixedPass("bloom_upres"),
    FixedPass("bloom_upres_depth", FullscreenPass(
        "", _CONSTANTS, size=None, smooth=False, mips={"tHzb": 3},
    )),
    FixedPass("blur_down_res"),
    FixedPass("blur_pushmap_a"),
    FixedPass("blur_pushmap_b"),
    FixedPass("blur_vol_a", _VOLUME),
    FixedPass("blur_vol_b", _VOLUME),
    FixedPass("compiling_shaders"),
    FixedPass("copy_auto_hdr"),
    FixedPass("copy_blend"),
    FixedPass("copy_clouds"),
    FixedPass("copy_depth"),
    FixedPass("copy_depth_rect_to_color", FullscreenPass("", {0: "rect"}, size=None, smooth=False)),
    FixedPass("copy_downscale"),
    FixedPass("copy_rgba", _SCALED),
    FixedPass("copy_to_shadow_atlas", vertex_entry="mainVS"),
    FixedPass("cube_map_blend", _SCALED, vertex_entry="triangleVS", paired=True),
    FixedPass(
        "cube_map_composition", _SCALED, vertex_entry="triangleVS", vertex_asset="cube_map_blend_vertex",
        paired=True, vertex_flag="SM_CUBE_COMPOSITION",
    ),
    FixedPass("cube_map_face_composition"),
    FixedPass("cube_map_face_present"),
    FixedPass("gen_gi_ao_probe", FullscreenPass("probe", _CONSTANTS, size=(8, 8), smooth=False)),
    FixedPass("gen_reflection_probe", FullscreenPass("probe", {0: "index"}, size=(8, 8))),
    FixedPass("gui", _GUI, vertex_entry="mainVS_Untextured", vertex_asset="gui_untextured_vertex",
              pixels={
                  "mainPS_Untextured": "gui_untextured_pixel",
                  "mainPS_Textured": "gui_textured_pixel",
                  "mainPS_TexturedL8": "gui_textured_l8_pixel",
                  "mainPS_TexturedL8A8": "gui_textured_l8a8_pixel",
                  "mainPS_TexturedBackground": "gui_textured_background_pixel",
              }),
    FixedPass("gui_blurry_background", replace(_GUI, fixture="gui-background"), vertex_entry="mainVS"),
    FixedPass("gui_silhouette", _GUI, vertex_entry="mainVS"),
    FixedPass("gui_texture_3d", _GUI),
    FixedPass("gui_texture_box_array", replace(_GUI, fixture="gui-array")),
    FixedPass("post_blur", vertex_entry="triangleVS", paired=True, pixels={
        "mainHorizontalPS": "post_blur_horizontal", "mainVerticalPS": "post_blur_vertical",
    }),
    FixedPass("post_depth_to_pushmap", FullscreenPass("push-map", _CONSTANTS, size=None, smooth=False)),
    FixedPass("post_dof", pixels={
        "mainHorizontalPS": "post_dof_pixel", "mainVerticalPS": "post_dof_pixel",
    }),
    FixedPass("post_downsample", pixels={
        "mainDownsamplePS": "post_downsample_pixel",
        "mainHorizontalPS": "post_downsample_horizontal",
        "mainVerticalPS": "post_downsample_vertical",
    }),
    FixedPass("post_fxaa", vertex_entry="mainVS", paired=True),
    FixedPass("post_resolve_transparency"),
    FixedPass("save_paused"),
    FixedPass("ssgi_prepass"),
    FixedPass("upres_clouds", replace(_SCREEN, fixture="cloud-upsample")),
)
