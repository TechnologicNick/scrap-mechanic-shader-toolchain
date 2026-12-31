# Testing shaders on Direct3D 11

What happens if the compiler swaps the two inputs of `max`? In a
transparent glass shader we found a case where **the sign of zero
changed**. A numeric comparison reported equality. Reading the bits
back from the device exposed the difference.

The [native runner](../native/gpu_diff/main.cpp) executes the original
program and freshly compiled HLSL with the same synthetic inputs and
pipeline state. Hardware runs use the graphics driver. **WARP** is
Microsoft's software renderer and uses the CPU. Both can take significant
resources. See the [coverage report](SEMANTIC-COVERAGE.md#exercise-the-fixtures)
for completed measurements and [translation validation](TRANSLATION-VALIDATION.md)
for the reasoning that applies beyond those inputs.

## Run one comparison

Start with a [reconstructed cache](../README.md#read-your-own-cache) and
the [C++ build tools](../WORKFLOW.md#optional-native-tools). The first
example tests the full-screen antialiasing pass on WARP. The second runs
a painted part on hardware. The test runner works with both forms of
reconstruction.

```powershell
.\scripts\build-gpu-harness.ps1
uv run sm-shaders gpu-fuzz output --shader post_fxaa --warp --bitwise --prove `
  --cases 256 --width 64 --height 64 --seed 0x534D465841413031
uv run sm-shaders gpu-fuzz output --shader main_part --selector 9DDDCDCF5761B059 `
  --bitwise --prove --cases 64 --report build\part-device.json
```

* The runner compares the original against itself first. A failed
  control makes the comparison unreliable.
* `--bitwise` requires identical 32-bit words. Numeric comparison at
  zero tolerance accepts opposite signs of zero and pairs of NaNs.
  Integer fields always compare as words.
* `--prove` also validates the exact pair sent to the device.
  `--game-samplers trilinear` uses the [recovered startup table](GAME-SAMPLERS.md)
  in place of the fixture's samplers.
* A failed comparison saves inputs, outputs, binaries and the candidate
  HLSL under `gpu-fuzz-failure\` by default. Choose a separate
  `--failure-dir` for each experiment you want to keep.

### How we tested the tester

Our first FXAA experiment on July 27, 2026 drew a full-screen triangle
with pixel shader `5098D83798AA5E07` and vertex shader `AD271D5DDB1D1DF2`.
It held the input texture at `t0`, linear clamp sampler at `s6` and
projection buffer at `b5` fixed. The render scale was one, the pixel size
the reciprocal of the dimensions and the UV limit the final texel center.

At 64×64, 31×17 and 127×71 the RTX 5090 matched 9,080,832 output
components over 512 images. WARP matched another 1,048,576 at 64×64.
These were numeric comparisons. Temporarily changing `FXAA_SPAN_MAX`
from 8 to 7 produced 372 differing components across 124 pixels on
case 5, a checkerboard. That gave us a simple way to ask whether a
particular path was actually exercised. We now use
[deliberate edits across all 80 modules](../scripts/check-shader-coverage.py).

## Exercise a whole family

The following example tests all indirect-light pixels on hardware,
then on WARP. For the other stages use `--stage vertex` with `--cases 4099`
and `--stage compute` with `--cases 1024` on their respective modules.

```powershell
uv run python scripts\fuzz-module-batch.py output indirect_light --all `
  --stage pixel --jobs 4 --cases 1024 --seed 0x534D5F5348415245 --bitwise --prove
uv run python scripts\fuzz-module-batch.py output indirect_light --all `
  --stage pixel --jobs 4 --cases 1024 --seed 0x534D5F5348415245 --bitwise --prove --warp
uv run python scripts\check-shader-coverage.py output --check-markers
uv run python scripts\check-shader-coverage.py output --warp --cases 64 --prove --bitwise `
  --report build\mutations.json
```

The marker check specializes just the selected shaders and reports missing
or ambiguous mutation sites together. It does not need a device. Every
mutation run also performs that check before drawing. The JSON report
records the original and replacement text and the SHA-256 of both FXC
inputs. Each edit is applied to the specialized source in memory. The shared
HLSL stays unchanged.

Add `--game-samplers trilinear` to the two batch commands for the game
sampler campaign. To test the optional operand restoration pass, replace
`--prove` with `--restore-order`. The tool checks the original and emitted
shader hashes against the proof and tests that exact pair. To retain each
proof result and device comparison, add `--report build\module-results.json`
with a different filename for each command.

A mutation test needs an observable device change. The proof checker
must withhold equivalence for any observed change. It can do so for
several reasons, including an unsupported instruction pattern. Only a
solver countermodel supplies an assignment violating an obligation.
Check [how to read one](TRANSLATION-VALIDATION.md#7-check-a-counterexample)
before treating it as an executable device input.

Device coverage is finite and uses synthetic resources and constants. Some
sample and derivative fixtures restrict spatial arrangements. The SSGI
cascade uses spatially varying 8×8 inputs to make Gather ordering observable.
Volumetrics use coherent light-mask records, cone and sphere data, cookie
textures and shadow resources. These fixtures complement the proof model.
They do not recreate every draw call, sampler configuration or game frame.

## Test the assumptions on real devices

```powershell
uv run --extra cvc5 sm-shaders probe-fp32 --device both --cvc5 --evidence build\float-probes
```

This small [device experiment](../src/shader_toolchain/fp_probe.py) isolates
a single operand swap in two compute programs. It decodes the compiled
operands, since FXC can reverse them, checks that the pair differs only in
that swap, and proves the corresponding conditional theorem. Each program
echoes its input words and writes the result bits to a `uint4` buffer.
The harness checks all echoes, reads the result words back and repeats
differences with the same resources. The generated folder contains HLSL,
DXBC, SMT-LIB, JSON and the raw captures. `probe-fp32` returns success when
the measurements complete, including when a device violates a hypothesis.

The 18 inputs include both zeros, signed subnormal extremes, the smallest
normal magnitudes, ±1, the largest finite magnitudes, both infinities and
four NaN encodings. Each binary operation covers 324 ordered pairs. MAD
covers 5,832 triples and swaps only the factors. One run with the Windows
D3D11 harness gave the following counts of *different output words*.

| Operation | Cases | RTX 5090 | WARP | Differences observed on WARP |
| --- | ---: | ---: | ---: | --- |
| add | 324 | 0 | 12 | NaN bits |
| mul | 324 | 0 | 12 | NaN bits |
| mad | 5,832 | 0 | 216 | NaN bits |
| min | 324 | 0 | 62 | 18 zero signs, 32 subnormal vs zero, 12 NaN encodings |
| max | 324 | 0 | 62 | 18 zero signs, 32 subnormal vs zero, 12 NaN encodings |

For example, the WARP `min` with DXBC operands `0x80000000` and `0x00000000`
returned +0 and the reverse order returned −0. This rules out universal bit
symmetry on that device. The result is consistent with the
[Direct3D 11.3 rules on min/max and denormals](https://microsoft.github.io/DirectX-Specs/d3d/archive/D3D11_3_FunctionalSpec.htm).
The experiment leaves open whether a particular shader can reach such
inputs and propagate a difference to an output. A clean run on hardware
only covers the tested instructions and inputs. It does not strengthen a
proof. For differential tests of actual shaders, `gpu-fuzz --bitwise --prove`
checks both the saved program pair and its readback words.

Add `--probe-fp32 both` to `export --viewer` to include these observations
in the library. **Proof summary → Device probes** shows every measured result
word. Select a grid cell or set x, y and the MAD addend by hand. A conditional
variant's **Evidence** panel also lists the measured operations it uses. The
separate `fp32-probes.zip` holds all the probes. Generating the viewer without
this option needs no D3D11 device.

## A counterexample on a game shader

The game's `main_part` / `EC21452B378AE81B` pixel shader uses
`max(frame.a, alpha)` for the alpha of two render targets. An earlier
lift (commit `967c6e2`) put the opacity first in the compiled code at
program DWORD 5589. Reversing the arguments in HLSL alone left all 327
transparent glass binaries unchanged. FXC chooses the order as part of
optimization.

Recovering the order in which the shader prepares the view, lighting and
glass response fixed this in `118ee18`. Both alpha outputs now use the
game's operand order in all 327 variants. For `EC21452B378AE81B` the
entire raw FXC binary matches the project bytecode, including its headers.

The [glass probe](../src/shader_toolchain/glass_probe.py) runs the game
shader against itself, raw FXC, a copy of FXC with **only this max**
reversed, and the ordered program on the same 8×8 draw. The diagnostic
pair must decode identically except for those two operands. For the
corrected HLSL the edit deliberately reintroduces the earlier error.
Only the separate comparison between FXC and the edited copy uses
`control.smt2`. The unmodified shader keeps its own validation result.
For older captures the edit repairs the observed difference.

The fixture sets both face transparency constants in `CB_GLASS` to −1.
That makes some saturated opacities +0. The base mip of `tFrame` has the
same alpha word at every texel. We test the usual linear mirror sampler at
`s11`, then use a point mirror sampler so a signed zero can survive sampling.
The [Direct3D floating-point rules](https://microsoft.github.io/DirectX-Specs/d3d/archive/D3D11_3_FunctionalSpec.htm)
allow implementation-dependent handling of these inputs.

On WARP the point samples with alpha `0x80000000` and `0x80000001`
each produced **eight different words** in the earlier raw FXC binary.
The game returned +0 and the earlier lift returned −0 at pixels (7,5),
(7,6), (6,7) and (7,7) in the W channels of both targets. Changing
only that last `max` eliminated the differences. Fully restored DXBC
also matched.
The other three alpha inputs (+0, the smallest positive subnormal and
0.5), the linear sampler runs and the RTX 5090 runs all matched.
This refutes bitwise equivalence of the earlier pair across all sampler
states on that device. The inputs are synthetic. The test makes no
claim about visible errors in the game.

We traced the [sampler setup in two executables](GAME-SAMPLERS.md).
Both bind trilinear mirror sampling to `s11` during initialization.
The six texture filtering settings select the sampler at `s3`.

```powershell
.\scripts\get-dxbc-writer.ps1
uv run --extra cvc5 sm-shaders probe-glass output --cvc5 --evidence build\glass
uv run --extra cvc5 sm-shaders replay build\glass\proof --corpus output --cvc5
```

`glass.json` includes the bytecode hashes and both 8×8 alpha planes.
Each draw also saves the actual constant and texture inputs, the two full
RGBA32F render targets and the runner's verdict. Captures are target-major,
then row-major, with little-endian 32-bit words. The probe checks every
word and requires a stable repeat of each difference. The command exits
2 for differences on the ordered program. Raw and diagnostic differences are
measurements, so their presence alone does not fail this test.

For an offline demonstration add `--probe-glass both` to an
`export --viewer --ordered-only` or an `export --viewer --restore-order`.
The export follows both alpha outputs
through SSA copies to the same `max` with the frame sample first in the
game and the saturated opacity second. It needs at least one such shader.
In both caches this selects ten shaders across
`main_part`, `main_asset` and `main_character`. The probe reflects the
slot of `CB_GLASS`. For example, the character shaders use `b1` because
`b0` holds `CB_COLOR`. Use `probe-glass --selector 11CD0E4DA8818F6E`
with the corpus argument to run one of these directly.

Open `#EC21452B378AE81B/diff/glass` or **Proof summary → Glass alpha**.
Choose a variant, sampler, input alpha and target, then select a pixel.
**Compare game to** changes which program the grid highlights. Switch
between **Raw FXC** and **Deliberate swap** to see the effect on WARP.
**Open max** jumps to the actual FXC instruction. **Trace swap** only
appears when the swap belongs to the original comparison. The exporter
checks each program and its proof queries against the captured draw.
The download follows the selected variant. `glass-probe.zip` holds the
default example and `glass-probe-<ID>.zip` holds each additional one.
The `checks/` directory in each ZIP includes three solver queries and
their results. Expand the explanation above the sampler controls to
inspect the selected shader's obligations.

Before the fix, a control experiment repeated both filters and the two negative alpha
inputs on **all 327 transparent glass shaders** in each cache. On WARP,
the 160 differing words in each cache came from these same ten shaders.
All 317 other shaders matched. Both sets matched on the RTX 5090. The
flags, inputs and readback words agreed across caches, although the two
original cache files arrange their DXBC chunks differently. These are
counts for 1,308 draws per device per cache, separate from the standard
randomized checks.

After the fix, all 327 shaders matched the original in both caches with
both filters and the two negative inputs. The ten frame-first probes also
matched for all five input words. The deliberately reversed copies
reproduced all 160 differences per cache on WARP. Each comparison covers
both render targets and all four channels at all 64 pixels.

We repeated the two negative inputs on all 327 shaders with the recovered
startup samplers and all six texture quality settings. That adds 3,924
draws per device per cache. The original and rebuilt results matched at
every setting. The [sampler guide](GAME-SAMPLERS.md) describes the exact
states and how they were identified.

### Verify the displayed captures without a GPU

Use the [capture checker](../src/shader_toolchain/probe_replay.py) on
the whole viewer to check every displayed variant. It also accepts
one probe ZIP or the original capture directory. The glass check
requires FXC and the DXBC writer. No D3D11 draw or dispatch takes place.
For these examples, create a [viewer](SHADER-LIBRARY.md#create-a-library)
at `build\probes` with both `--probe-glass both` and `--probe-fp32 both`.

```powershell
uv run --extra cvc5 sm-shaders check-probes build\probes --corpus output --cvc5 --evidence build\probe-checks
uv run --extra cvc5 sm-shaders check-probes build\probes\glass-probe.zip --cvc5
uv run --extra cvc5 sm-shaders check-probes build\probes\fp32-probes.zip --cvc5
```

The checker recompiles the sources, regenerates the swap plan and proof
queries, and verifies the isolated program. It reconstructs the device
tables from all the captured words and compares them with the viewer.
`--corpus` also checks the game bytecode, descriptor and shared HLSL
against the local corpus. This establishes consistency of the saved
measurements. The captures themselves cannot authenticate which driver
produced them. As with `probe-glass`, the command exits 2 if the fully
restored shader differs in a capture.

The [glass analysis](../src/shader_toolchain/proof/glass.py) removes
the symmetry equation for the final alpha `max` from a freshly generated
query and retains the instruction definition. In the deliberate swap
test this is the only symmetry equation. Earlier evidence for this
shader compared the game and raw FXC under 19 additional equations.
For the deliberate swap on `EC21452B378AE81B`, Z3 and cvc5 give
the following results.

| Saved query | Result | Meaning |
|---|---|---|
| `other-goals.smt2` | UNSAT | The other 112 obligations hold. Both programs also agree on the sampled frame alpha and saturated opacity entering the last `max`. |
| `signed-zero.smt2` | UNSAT | Given frame alpha −0, opacity +0 and a second-operand tie for these two input orders, FXC must produce +0 and the edited copy must produce −0 on both alpha lanes. |
| `witness.smt2` | SAT | One concrete assignment to every input and opaque function satisfies the remaining equations and violates the original output comparison. All 114 obligations are present. |

The last check rules out a vacuous implication from contradictory
assumptions. Its abstract operators deliberately use simple total
functions. The WARP experiment separately demonstrates a real device
difference. The signed-zero hypotheses play no part in validating
the shader used to build the cache.
