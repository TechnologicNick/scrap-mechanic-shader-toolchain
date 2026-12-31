# Scrap Mechanic Shader Toolchain

This Windows tool reconstructs Scrap Mechanic 1.0.x `shaders.sbc` files as
**80 shared HLSL modules**. Start in `output/semantic/` for readable source.
The project cache has 4,213 programs. The separately tested installed release
has 4,232. Each retains its own original DXBC, flags and job mappings.

Fresh HLSL builds of both releases match **every program, every packed
DXBC and the complete compressed cache**. Run `build --byte-exact` to
enforce all three checks. The local HTML library shows source, bytes and
evidence. For edits that change instructions, the tool can also prove
equivalence using SSA.
The [source walkthrough](docs/READING-THE-SHADERS.md) follows a painted
part, glass and the two indirect lighting passes through their shared code.
See the [validation guide](docs/TRANSLATION-VALIDATION.md) for proof scope,
research and examples, the [coverage report](docs/SEMANTIC-COVERAGE.md)
for results, and the [cache format](docs/SHADERS-SBC-FORMAT.md) for what
can be recovered. The cache contains optimized bytecode. HLSL names and
structure absent from reflection are reconstructed.

For a fast edit loop, run `uv run sm-shaders check main_part --quick`.
Add `--program-exact` to catch any return to symbolic comparisons.
See [Faster shader iteration](docs/ITERATION.md) for the local cache, live
DXBC previews, tracked recipe edits and fresh release checks.

## Prerequisites

- Windows 10 or 11
- Git and [uv](https://docs.astral.sh/uv/)
- Visual Studio 2022 with the Desktop development with C++ workload
- The .NET SDK for the decompiler tools

`d3dcompiler_47.dll`, included with Windows, supplies Microsoft's compile,
disassemble, reflection and BSCD compression/decompression functions.

## Set up

Clone with the pinned decompiler submodules and build them:

```powershell
git clone --recurse-submodules <repository-url>
Set-Location scrap-mechanic-shader-toolchain
uv sync
.\scripts\build-third-party.ps1
```

For an existing clone, initialize dependencies with:

```powershell
git submodule update --init --recursive
```

The repository pins 3DMigoto 1.4.9 and DXDecompiler by Git commit. Generated
build products are ignored.

## Reconstruct a cache

```powershell
uv run sm-shaders reconstruct `
  "C:\Program Files (x86)\Steam\steamapps\common\Scrap Mechanic\Cache\Shaders\Release\shaders.sbc" `
  output
```

Semantic compilation and reflection use all logical CPUs by default and show a
per-module `tqdm` progress bar. To cap CPU and memory use, set
`SM_SHADERS_JOBS` before reconstruction, for example:

```powershell
$env:SM_SHADERS_JOBS = 16
```

The output path must not already exist. This prevents an old or partial corpus
from being mistaken for the result of the current input. A successful run
creates:

```text
output/
|-- dxbc/
|   `-- ... exact fallback bytecode by shader key ...
|-- hlsl/
|   |-- bloom_downres.hlsl
|   |-- ... exactly 80 module files ...
|   `-- upres_clouds.hlsl
|-- semantic/
|   |-- include/
|   |   `-- ... shared helpers and reflected layouts ...
|   |-- main_part.hlsl
|   |-- indirect_light.hlsl
|   `-- ... one shared implementation per module ...
|-- metadata/
|   `-- semantic-variants/
`-- manifest.json
```

The mechanical files under `hlsl/` use a nested preprocessor decision tree.
Define one `SM_SHADER_<key>` selector to recover the corresponding flags.
The readable files under `semantic/` use ordinary feature conditions such as
`TRANSFER_NORMAL`. The tool supplies variant definitions from sidecars.
`manifest.json` records every cache job, shader key, original descriptor and
define set, stage, entry point, resource-ID association, DXBC hash, lift backend,
and lift status. It also records a comment/whitespace-insensitive token
fingerprint for each branch. The `dxbc/` directory retains the exact executable
programs as the lossless baseline.

The raw layer is useful for instruction-level investigation. Inspect
`lift_status` for incomplete decompiler output. For example, some compute
programs require fallback disassembly. Independent semantic recipes cover
all 80 modules in both reference caches.

## Read and compare the HLSL

```powershell
# See the recovered flags and stages, then specialize a painted pixel shader.
uv run sm-shaders materialize output main_part --list
uv run sm-shaders materialize output main_part build\painted.hlsl `
  --selector SM_SHADER_9DDDCDCF5761B059

# Export a searchable offline browser and the HLSL it displays.
uv run sm-shaders export output build\library --viewer --verify-shared --fp32 -j 8
Start-Process .\build\library\index.html
```

Open **Proof summary** to filter by module, result, stage or arithmetic rule.
Try `#F58063BE2BA112C2/diff` for the two face tests in `main_slant`.
In a [cache-bound library](docs/TRANSLATION-VALIDATION.md#inspect-the-actual-packed-bytes),
open `#summary/packed` to see the full DXBC matches. If an edit needs
symbolic proof, **Code changes** explains the differences and **Operand
swaps** links any arithmetic assumptions to their proof equations.
**DXBC diff** shows original and recompiled instructions, exact literal bits,
token words, SSA expressions, reflection and bytes. Choose **Named operands**
to see which inputs, outputs, resources and constant-buffer fields occupy
the registers. Use **Find** to search those names. **Trace SSA** follows
matching operands through both programs. Click an **L** number to
inspect the HLSL line and register names reported by FXC. In the source
view, select a line number and **DXBC** to find its instructions.
Click the result for evidence downloads. **Compare bytes locally** checks
exact matches in the browser. For symbolic proofs, **Check proof locally**
decodes both binaries, matches the formula to their behavior and checks
the proof with the selected arithmetic rules.
Run `node src/shader_toolchain/reader/check-library.js build/library`
to check a whole export without FXC. For a cache-bound viewer, append
`--byte-exact --corpus output --require-all` to require matching program
and packed DXBC bytes for every shader. You can limit the export with
`-m main_part` or `--stage pixel`.

For a stable **standings page**, run this once after exporting the viewer.
Append `--library Installed build\installed-library` to include an existing
second export. Select a count, then a shader ID to open that comparison.

```powershell
uv run sm-shaders standings build\standings --library Project build\library
Start-Process .\build\standings\index.html
```

The page reads the selected viewer's catalog each time you open it. Its
links are relative when the directories share a drive. After replacing a
viewer at the same path, reload the page to see the new results. For a
cache-bound library, use `build/standings/index.html#view=packed` to start
on the extracted DXBC comparisons. Bookmark
`build/standings/index.html#q=main_part&stage=pixel` for a specific selection.
The page shows the exported results without rerunning the proof checker.

`--verify-shared` puts a readable `shared/` tree beside the standalone
files and requires both forms to compile to the same DXBC. In **Evidence**
open **Shared HLSL** to download the direct FXC input or a separate replay
bundle for the shared entry point. Native replay checks both forms of a
verified library. To compare a separate source ZIP, unpack it and add
`--shared path/to/shared` to `replay`.

Shared modules contain no per-selector dispatch. `main_part` combines material
helpers with a common vertex and pixel pipeline. `indirect_light` and
`indirect_cascade_upscale` each use a single pixel entry point across all
their variants. Edit the reconstructed files to try a change locally. For
persistent generator changes, edit the [recipe assets](src/shader_toolchain/recipes/assets)
and regenerate the relevant modules.

To share just the HLSL, produce a source archive. `--standalone` additionally
includes every specialized variant and its bindings. To check changes made
in an unpacked ZIP, pass `--shared` with its `shared` directory to `prove`,
`build` or `gpu-fuzz`. Use `--library` for an exported standalone tree.

```powershell
uv run sm-shaders archive output build\shared.zip
uv run sm-shaders archive output build\all.zip --standalone
uv run sm-shaders archive output build\indirect.zip -m indirect_cascade_upscale -m indirect_light
```

## Prove the compiled HLSL against original DXBC

```powershell
uv run sm-shaders prove output --selector 9DDDCDCF5761B059
uv run --extra cvc5 sm-shaders prove output --selector 6499CBF6AC5FDE82 `
  --cvc5 --fp32 --evidence build\proof --proof-tree
uv run --extra cvc5 sm-shaders replay build\proof --corpus output --cvc5
uv run sm-shaders prove output --require-all --fp32 -j 8 --report build\proofs.json
```

`prove` always uses fresh FXC output. It checks full byte identity, then
binary program identity with a compatible interface. For different programs,
it decodes both byte streams, builds scalar SSA and proves matching outputs,
events and loop invariants. Z3 must return a refutation. `--cvc5` requests a
second independent solver and strict checking for the shader refutations.

`proved` assumes shared deterministic operation semantics. `conditional`
also lists arithmetic operand symmetries. `--fp32` separately verifies these
laws under an explicit binary32 policy. `--ordered-only` disallows those
extra assumptions. Read the [validation guide](docs/TRANSLATION-VALIDATION.md)
before interpreting the results as claims about a particular driver. GPU
testing remains a separate check.

To require byte identity, build with `--byte-exact`. This compiles every
shader, compares the raw FXC program bytes, then extracts the rebuilt cache
and compares every complete DXBC file to the corresponding original.
It also requires the entire compressed SBC to match the SHA-256 recorded
at extraction. A difference stops publication. The check forbids fallback,
ABI exceptions and operand restoration.

```powershell
uv run sm-shaders build output build\exact.sbc --shared output\semantic --byte-exact -j 8
```

The build report counts exact raw programs, exact raw containers and exact
packed containers separately. Cache packing can change chunk order and add
empty signatures. Check `cache_matches_original` for whole-file identity.
Use `--ordered-only` when an ordered SSA proof is also
acceptable for programs with different instructions.

```powershell
uv run sm-shaders build output build\checked.sbc --ordered-only -j 8
uv run --extra cvc5 sm-shaders export output build\checked-library `
  --viewer --ordered-only --verify-shared --cvc5 -j 8
uv run --extra cvc5 sm-shaders check main_slant --ordered-only --release build\slant-check
```

### Restore operand order when it matters

The optional `--restore-order` backend preserves the HLSL and adds a second
result for each conditional FXC program. It can exchange two source operands
or split a vector operation into disjoint lanes. Each output must pass a new
proof without arithmetic swap assumptions. Plain FXC remains the default.

```powershell
.\scripts\get-dxbc-writer.ps1
uv run --extra cvc5 sm-shaders prove output --selector 02B6320EEE89A166 `
  --restore-order --cvc5 --evidence build\ordered-part
uv run sm-shaders build output build\ordered.sbc --restore-order --jobs 8
uv run --extra cvc5 sm-shaders export output build\ordered-library `
  --viewer --restore-order --fp32 --cvc5 -j 8
node src/shader_toolchain/reader/check-library.js --restored build/ordered-library
```

When the backend changes a shader, switch between **Raw FXC** and
**Restored order** in **DXBC diff**.
Open **Evidence** to see the individual edits and verify them locally.
Read [how the backend works](docs/TRANSLATION-VALIDATION.md#restoring-operand-order)
for dependencies, replay and checks on the packed cache.

To reproduce the [glass signed-zero regression](docs/TRANSLATION-VALIDATION.md#a-counterexample-on-a-game-shader), add `--probe-glass both` and
`--probe-fp32 both` to the viewer export after building the GPU harness.
In **Proof summary → Glass alpha**, compare the game to **Raw FXC** and
then **Deliberate swap**. The second choice reverses one `max` in a
separate diagnostic copy. The [probe checks](docs/TRANSLATION-VALIDATION.md#verify-the-displayed-captures-without-a-gpu)
work without a GPU. They accept a viewer directory or a downloaded probe ZIP.

```powershell
uv run --extra cvc5 sm-shaders check-probes build\ordered-library --corpus output --cvc5 --evidence build\checked-probes
```

### GPU differential fuzzing

Build the native D3D11 runner together with the decompiler dependencies, or by
itself:

```powershell
.\scripts\build-third-party.ps1
# or
.\scripts\build-gpu-harness.ps1
```

Then compare the exact recovered DXBC with the current semantic FXAA shader:

```powershell
uv run sm-shaders gpu-fuzz .\output `
  --shader post_fxaa --cases 256 --seed 0x534D465841413031 `
  --width 64 --height 64 --report fxaa-fuzz.json
```

The runner compiles the semantic pixel shader, uses the exact recovered vertex
shader, and renders both pixel shaders through the same D3D11 pipeline. It uses
an `R32G32B32A32_FLOAT` source and target, linear-clamp sampling, and the
recovered `b5`, `t0`, and `s6` bindings. Cases include flat colors, horizontal,
vertical and diagonal edges, a checkerboard, a single-pixel impulse, gradients,
uniform random colors, HDR values, and noisy gradients.

Add `--game-samplers trilinear` to use the renderer's recovered startup
samplers, including reverse-depth shadow comparisons. The
[sampler guide](docs/GAME-SAMPLERS.md) lists all six filtering choices
and explains how we matched the executable to the shader bindings.

Use `--bitwise` to require identical readback words, including signed zeros and
NaN payloads, across all shader stages. Numeric mode treats both zeros as
equal and accepts pairs of NaNs. It also supports absolute, relative and
ULP tolerances. The JSON field `exact_values` always counts identical words.
Every run first compares the baseline shader against itself at zero tolerance.
On failure, `gpu-fuzz-failure/` receives the input,
both outputs, all three DXBC programs, expanded candidate HLSL, and JSON needed
to reproduce and inspect the case. `--warp` selects Microsoft's software D3D11
rasterizer for a driver-independent secondary run.

The validated FXAA campaigns and their limitations are recorded in
[`docs/FXAA-GPU-FUZZING.md`](docs/FXAA-GPU-FUZZING.md).

## Verify an output

```powershell
uv run sm-shaders verify output
```

Verification checks the manifest, original DXBC and source fingerprints,
including expansion of the module selectors. It reports a SHA-256 digest
over the relative paths and file bytes. For a meaningful edit, compare
the changed program with `prove` or build a new cache.

## Compile HLSL back to `shaders.sbc`

```powershell
uv run sm-shaders build .\output .\rebuilt-shaders.sbc
```

Every shader permutation is independent. Builds use all logical CPUs by default
and preserve manifest order when collecting results, so parallel scheduling does
not affect the output. Override the worker count when desired:

```powershell
uv run sm-shaders build --jobs 8 .\output .\rebuilt-shaders.sbc
```

The default build expands every selector through the decision tree before
fingerprinting it. Comments and formatting do not count as an edit. Changing a
shared block recompiles every affected selector; unaffected variants remain
lossless. An edited selector is compiled with its recovered entry point and
Shader Model 5 profile. Edited shaders must preserve their reflected runtime ABI:
signatures, resource bindings, constant-buffer layouts, and compute thread-group
dimensions. Compilation errors and ABI changes are fatal and never silently
fall back to the old shader.

For shaders with a semantic recipe, edit the file under `semantic/` to work at
the readable level. An unchanged semantic file still uses the exact retained
DXBC; it is not recompiled just because a readable version exists. A semantic
edit compiles only affected selectors and receives the same ABI and assembly
diff checks as a raw edit. If both the raw and semantic representations of one
selector are changed, the build stops and asks you to keep one representation
authoritative. `--recompile-all` prefers semantic HLSL where it is available.

`post_volumetric.hlsl` is emitted as one shared medium/high implementation. Its
top-level shader uses structural helpers for quality selection, packed light
colors, density sampling, HDR encoding, clustered mask traversal, and sphere
and cone volume integration. The recovered constant buffers are emitted as
exact ABI includes, while the implementation uses typed rays, temporal history,
ray segments, cone intersection, cookie projection, shadow sampling, and march
helpers. It contains no decompiler register-state object or `SM_SELECT` chain.

The targeted GPU fixture exercises cone masks, valid intersections, march-loop
bodies, cookies, and shadows in both quality variants. Verify that every path is
observable by injecting temporary output canaries and requiring the original
DXBC comparison to reject each mutation:

```powershell
uv run python scripts/check-volumetric-coverage.py .\output --cases 256
```

The canaries are compile-time probes only; they do not modify the reconstructed
corpus or the maintained semantic HLSL.

`ssgi_cascade.hlsl` recovers the cascade's normalized 16-bit 6:5:5 YCoCg
indirect-light codec and its plane/distance-aware bilateral rejection as typed
helpers. Repeated four-lane Gather decoding is represented by `CascadeQuad`,
and each filtered neighborhood is a single `CascadeContribution` containing
its indirect light and accumulated weight. Each pass now builds one
`CascadeFilterContext` and evaluates eight spatially named perimeter taps with
`FilterCascadePerimeter`. Center Gather reduction, minimum-depth selection,
view-position reconstruction, octahedral normal decoding, bilateral rejection,
packed-light decoding, accumulation, and parent range compression no longer
remain expanded in the shader body.
Its differential fixture uses spatially varying 8x8 inputs with
independent channels, preserves the native/HLSL Gather lane mapping, and adds
explicit far-depth cases. Run both the bit-exact campaign and its path canaries:

```powershell
uv run python scripts/fuzz-module-batch.py .\output ssgi_cascade `
  --count 4 --cases 256 --bitwise
uv run python scripts/check-ssgi-cascade-coverage.py .\output --cases 256 --bitwise
```

The adjacent `rebuilt-shaders.sbc.build.json` classifies every selector. Edited
branches also receive deterministic Microsoft assembly diffs under
`rebuilt-shaders.sbc.diffs/`. An explicitly coordinated engine-side ABI change
can be allowed with:

```powershell
uv run sm-shaders build --allow-interface-changes .\output .\rebuilt-shaders.sbc
```

For decompiler research, force every branch through the compiler with
`--recompile-all`. Add `--allow-dxbc-fallback` to retain exact originals for
decompiler output that does not compile. The deprecated `--strict` flag is an
alias for `--recompile-all`.

An unchanged build tests the lossless recovery path. To validate a whole
cache made from the readable HLSL, force every compilation and check the
actual contents after compression against the proof inputs.

```powershell
uv run sm-shaders build output build\forced.sbc --recompile-all --jobs 8
uv run sm-shaders prove output --require-all --fp32 `
  --original-cache $original --rebuilt-cache build\forced.sbc
```

## Compare caches

Compare Microsoft disassembly and normalized runtime ABI independently:

```powershell
uv run sm-shaders compare original-shaders.sbc rebuilt-shaders.sbc `
  --report comparison.json --diff-dir assembly-diffs
```

The report distinguishes byte identity, named chunk equality, binary
program equality, assembly and ABI. The tool leaves the installed cache
untouched. Keep the Steam-generated original available when testing a
rebuilt cache.

## Extract lower-level artifacts

The cache parser can separately emit metadata, the inner BSCD bundle, exact
DXBC programs, and Microsoft assembly:

```powershell
uv run python -m shader_toolchain.sbc `
  path\to\shaders.sbc `
  --output .data\extracted `
  --extract-dxbc --disassemble
```

## Test

```powershell
uv run --extra cvc5 pytest
```
