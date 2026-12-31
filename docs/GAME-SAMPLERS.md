# Which samplers does the renderer bind?

The sampler register in DXBC tells us where the state comes from. It does
not encode filtering or addressing. The renderer sets up a common table for
the pixel, vertex and compute stages. The default synthetic fixtures also
exercise states outside this table. Keep the two experiments separate.

## Run with the recovered table

These commands use [your reconstructed cache](../README.md#read-your-own-cache)
and the [D3D11 test runner](GPU-TESTING.md#run-one-comparison).

```powershell
.\scripts\build-gpu-harness.ps1
uv run sm-shaders gpu-fuzz output --shader main_part --selector EC21452B378AE81B `
  --warp --bitwise --game-samplers trilinear --cases 64
uv run sm-shaders check main_part --quick --device both --game-samplers 8x
.\build\gpu_diff\sm-gpu-diff.exe --device-info --warp --game-samplers bilinear
```

`--game-samplers` takes the texture filtering choice for `s3`. The six
choices in renderer order are `bilinear`, `trilinear`, `2x`, `4x`, `8x`
and `16x`. They affect a single slot. The last four use anisotropic
filtering. We do not infer a player's settings from the shader.

`gpu-fuzz`, `scripts/fuzz-module-batch.py`, `check --device` and
`check --release` accept this option. Omit it to keep the original
fixtures. The [runner](../native/gpu_diff/game_samplers.h) queries the
bound states on all three stages after execution. It rejects conflicting
fixture requests, missing states or unexpected state changes. The JSON
field `samplers` describes fixture requests. `game_samplers` and
`sampler_states` record the selected mode and observed table. The
[Python check](../src/shader_toolchain/game_samplers.py) verifies the
readback, including on development cache hits.

## Recovered initial state

| Slot | Filtering | U | V | W | Depth comparison |
| --- | --- | --- | --- | --- | --- |
| 0 | Point | Wrap | Wrap | Wrap | |
| 1 | Point | Clamp | Clamp | Clamp | |
| 2 | Point | Mirror | Mirror | Wrap | |
| 3 | User choice | Wrap | Wrap | Wrap | |
| 4 | Trilinear | Wrap | Clamp | Wrap | |
| 5 | Trilinear | Wrap | Mirror | Wrap | |
| 6 | Trilinear | Clamp | Clamp | Clamp | |
| 7 | Trilinear | Clamp | Wrap | Wrap | |
| 8 | Trilinear | Clamp | Mirror | Wrap | |
| 9 | Trilinear | Mirror | Wrap | Wrap | |
| 10 | Trilinear | Mirror | Clamp | Wrap | |
| 11 | Trilinear | Mirror | Mirror | Mirror | |
| 12 | Comparison linear | Clamp | Clamp | Clamp | Greater or equal |
| 13 | Comparison point | Clamp | Clamp | Clamp | Greater or equal |
| 14–15 | Unbound | | | | |

All descriptors have a zero mip bias and use the range from zero to
`FLT_MAX`. The comparison samplers use a zero border color. The others
have a white border and their comparison field is inactive. See Microsoft's
[sampler structure](https://learn.microsoft.com/en-us/windows/win32/api/d3d11/ns-d3d11-d3d11_sampler_desc),
[filter codes](https://learn.microsoft.com/en-us/windows/win32/api/d3d11/ne-d3d11-d3d11_filter),
[address modes](https://learn.microsoft.com/en-us/windows/win32/api/d3d11/ne-d3d11-d3d11_texture_address_mode)
and [comparison functions](https://learn.microsoft.com/en-us/windows/win32/api/d3d11/ne-d3d11-d3d11_comparison_func).

The distinction matters for two tests.

* A reverse-depth comparison against a texture of values below one passes
  at reference depth one. The standard synthetic fixture uses less or
  equal and fails that same comparison. The [WARP tests](../tests/test_gpu_replay.py)
  check both comparison slots using a real draw.
* The [glass counterexample](GPU-TESTING.md#a-counterexample-on-a-game-shader)
  uses a point filter on the frame texture at `s11`. The startup table
  selects trilinear filtering there at every texture quality. This test
  caught an operand-order error in an earlier build. The current HLSL
  passes both filters. The viewer can still reproduce the difference
  using a deliberately edited copy.

With the startup table, we tested all 327 transparent glass shaders in
each cache with the six `s3` filters and two negative frame-alpha inputs.
We matched the texture and glass constant buffer hashes against the linear
control. The sampler settings changed the game's output in 72 of 3,924
draws on WARP and 54 of 3,924 on the RTX 5090 per cache compared to that
control. At each setting the recompiled program matched the corresponding
game draw in all 512 words.

## How we matched the bindings

These are image-relative offsets in two x64 builds, using image base
`0x140000000`. The installed file reported version `1.1.0.6` and SHA-256
`6d2a1997f52ebf58425e2e680bf061d7e9cb523dd43d70623e655c9c7e6eba1b`.
The other column uses the build label of the local Binary Ninja database.

| Item | Database 1.0.6.889 | Installed executable |
| --- | --- | --- |
| Create the s11 state | `0xd1cfab` | `0xd52b8b` |
| s11 descriptor | `0x19c51b8` | `0x1a31020` |
| s11 state pointer | `0x1a6b8e8` | `0x1ad8798` |
| Load the pointer into the table | `0xd1d443` | `0xd53023` |
| Set the pixel sampler table | `0xd1d467` | `0xd53047` |
| Set the vertex sampler table | `0xd1d481` | `0xd53061` |
| Set the compute sampler table | `0xd1d49e` | `0xd5307e` |

We followed each descriptor through `CreateSamplerState` to its stored
pointer, then through the pointer array supplied to the three sampler
setters. In the installed build, the array starts at the entry stack
pointer minus `0x98`. The s11 pointer is stored at minus `0x40`, eleven
eight-byte entries later. The setters all take start slot zero and count
16. Windows SDK 10.0.26100.0 gives the x64 method offsets `0xb8` on
`ID3D11Device` and `0x50`, `0xd0` and `0x230` on
`ID3D11DeviceContext` respectively.

All 19 static descriptors matched across the two executables. Only 13
enter this initial table. A separate six-entry table supplies the current
`s3` state. In the installed build the setup loop at `0xd52bf4` starts
from a wrap descriptor and selects filter codes `0x14`, `0x15` or
`0x55` with anisotropy 2, 4, 8 or 16 for the last code.

This recovers startup state. A later render pass could still replace a
binding. The tests use synthetic textures and constants. The symbolic
comparison is independent of this choice and requires the two programs
to use matching sampler slots, resource operations and operands under
the same external state.
