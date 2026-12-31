# Reading the recovered shaders

You can follow this tour directly in the repository. Open
[MaterialAlbedo](../src/shader_toolchain/recipes/assets/material_surface.hlsl)
and look for the blend with `diffuse.a`. At zero, a painted part gets
its color from the incoming tint. At one, it gets the texture color.
Other branches of this same function cover different materials.

To see only the branches active for this part, [generate a preview](../README.md#read-your-own-cache)
or open the [shader library](SHADER-LIBRARY.md) and search for
`9DDDCDCF5761B059`. The library gives you three views.

| View | Where to look | What you can learn |
| --- | --- | --- |
| One variant | **HLSL** or `sm-shaders materialize` | Which functions and values reach this entry point |
| Whole family | **Shared** in a verified export, or `output/semantic/` | How the same code handles different features |
| Compiled program | **DXBC** and **DXBC diff** | Which instructions FXC emitted and whether they match the original |

The *vertex shader* moves points on a mesh into position and sends values
such as color and texture coordinates to the *pixel shader*. The GPU
interpolates these values across each triangle. A *G-buffer* stores the
surface properties at each pixel so lighting can use them in a later pass.

## Follow a painted part

Start at [the vertex entry point](../src/shader_toolchain/recipes/assets/main_part_vertex.hlsl).
The full-transform path receives three affine rows. The packed path
decodes two axes from `grid.w`, forms the forward axis with a cross product
and converts the grid coordinates to an origin. Both paths construct
`placement`. The low ten bits of `instance.y` select the parent transform
on the paths that use it. For a morph, the shader adds the weighted
difference between each pose and the same rest mesh.

The vertex shader passes [material varyings](../src/shader_toolchain/recipes/assets/material_varyings.hlsl)
to the pixel shader. In the painted G-buffer example, follow these values.

1. [ReadSurface](../src/shader_toolchain/recipes/assets/material_surface.hlsl)
   collects the normal, albedo, coverage, thickness and material response.
   The diffuse texture's alpha mixes the incoming paint with its own RGB.
   The ASG channels supply coverage, gloss, glow and specular intensity.
2. [MaterialNormal](../src/shader_toolchain/recipes/assets/material_normals.hlsl)
   decodes the two normal-map channels, reconstructs the third component
   and transforms the result using the interpolated tangent frame.
3. [WriteGBuffer](../src/shader_toolchain/recipes/assets/material_gbuffer.hlsl)
   writes the albedo and glow, the encoded view normal and a material
   record to three render targets. The [tag encoding](../src/shader_toolchain/recipes/assets/material_tags.hlsl)
   reserves the low three bits for the lighting model and the other five
   for a profile.

For the glass path, start with [ShadeGlass](../src/shader_toolchain/recipes/assets/material_glass.hlsl).
Follow the two operands of the final `max` from the frame texture and
computed opacity. FXC can choose an operand order that differs from the
source spelling. This is why the [glass test](GPU-TESTING.md#a-counterexample-on-a-game-shader)
looks at actual instruction operands and checks signed-zero results.

## Follow indirect lighting into the upscaler

[Indirect light](../src/shader_toolchain/recipes/assets/indirect_light_pixel.hlsl)
has one `mainPS` for 375 variants. It reads a half-resolution depth,
skips the far background and prepares the surface and material. Depending
on the active features, it computes horizon visibility, screen-space
shadows, probe reflections and screen-space GI. RGB carries the
environment contribution and alpha carries ambient visibility. The
shadow channel count depends on `PS_SSS_COUNT`.

[Cascade upscale](../src/shader_toolchain/recipes/assets/indirect_cascade_upscale_pixel.hlsl)
has one `mainPS` for 163 variants. It reads full-resolution depth.
[FilterCross](../src/shader_toolchain/recipes/assets/indirect_upscale_spatial.hlsl)
compares the four depths in each gathered footprint. Full coverage enters
the primary weighted sum. Partial coverage provides a fallback near
geometry edges. The pass can also evaluate sun visibility and reproject
history before writing the active targets.

Both passes use the [AO depth encoding](../src/shader_toolchain/recipes/assets/ao_depth.hlsl)
and [shared response functions](../src/shader_toolchain/recipes/assets/indirect_common.hlsl).
For example, the decoded depth is `encoded * encoded * 499.9 + 0.1`.
Changing the range changes which surfaces pass the filter. The coverage
tests exercise this exact edit.

## Inspect a match

Each of the following shaders now reproduces the original instruction
bytes. Open the shader's **DXBC diff**, then click a line number in
the FXC column to jump to the corresponding HLSL.

| Shader ID | What to look for |
| --- | --- |
| `9DDDCDCF5761B059` | Compare the painted shader's bytes under **Evidence**. |
| `03E1ED1BD34697B5` | Follow the sampled ASG components through the dissolve test into `PrepareGlassResponse`. |
| `17ADC700D0659794` | Trace the placement translation through the unoptimized part vertex transform. |
| `150263A38D6A98F1` | Find the Z write to `o6` before the billboard axes are adjusted in `OrientParticleLight`. |
| `F58063BE2BA112C2` | Look for the two face masks in `SlantUv` and the direct stretch multiply. |
| `6572AB2328561F6E` | In a cache-bound viewer, open **Packing changes** to see empty signatures added to the FSR shader. |

The [architecture guide](ARCHITECTURE.md) shows how the tool generates
these views. The [validation guide](TRANSLATION-VALIDATION.md) explains how the
ordered SSA checks work. See the [coverage report](SEMANTIC-COVERAGE.md)
for totals, the proof boundary and the device tests.
