# Semantic shader coverage

The reference corpora each have **80 shared modules**. Use `semantic/` for
the readable implementations, `metadata/semantic-variants/` for definitions
and entry points, and `dxbc/` for the retained binaries. The separate `hlsl/`
tree is the raw decompiler output. Its fallback labels concern that earlier
stage only.

| Cache | Jobs | Vertex | Pixel | Compute | Total | `main_part` | `main_asset` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Project | 6,958 | 1,360 | 2,718 | 135 | 4,213 | 1,812 | 447 |
| Installed release | 6,971 | 1,379 | 2,718 | 135 | 4,232 | 1,822 | 456 |

The project manifest records input SHA-256
`709369b9072ea016b2cae449c3097f2a4d1c972b7c3b7161569f15e7d410d9b9`.
The installed reference cache has SHA-256
`a1b661dc006206dc9260278dafffa50656c2aaa109e7fff9c4ad4ba0af2a958f`.
The two releases have 4,196 common shader keys, 36 added keys and 17 retired
keys. In 188 of the common keys, the define lists differ even though the
binary chunks agree. Use each release's own manifest and job table.

## Validation results

Both builds recompiled every entry point with **zero bytecode fallbacks**.
The shared modules and standalone sources are two presentations of the
same shaders. The test compiles both and compares the resulting FXC bytes.
Every count below is a unique program in its own cache.

| Corpus | Identical DXBC | Identical program only | Ordered proof | Conditional proof | Identical DXBC after packing |
| --- | ---: | ---: | ---: | ---: | ---: |
| Project | 4,051 | 2 | 160 | 0 | 4,053 |
| Installed release | 0 | 4,072 | 160 | 0 | 4,072 |

The first four result columns partition the raw FXC output. The last
column compares decompressed DXBC from the rebuilt cache to the original
slot. The installed release orders its DXBC chunks differently from FXC.
Packing restores that order. In both corpora it also adds empty legacy
input and output signature chunks to two minimum-precision FSR shaders.
All 135 compute programs match the original instructions, and all 135
packed compute shaders are byte-identical.

**The readable HLSL passes directly through FXC.** For each cache we built
three times using ordinary recompilation, `--ordered-only` and
`--restore-order`. All three produced identical SBC files. There were no
operand swaps, split instructions or replacements with game bytecode. The
4,196 shared keys produced identical compiler output in both corpora.

| Project module | Programs | Packed DXBC exact | Ordered proofs | Obligations | Loops |
| --- | ---: | ---: | ---: | ---: | ---: |
| `main_part` vertex | 891 | 865 | 26 | 446 | 0 |
| `main_part` pixel | 921 | 817 | 104 | 7,750 | 224 |
| `main_particles` | 258 | 242 | 16 | 2,200 | 96 |
| `main_slant` | 48 | 34 | 14 | 306 | 0 |
| `main_asset` | 447 | 447 | 0 | 0 | 0 |
| `main_character` | 177 | 177 | 0 | 0 | 0 |
| `main_light` | 296 | 296 | 0 | 0 | 0 |
| `indirect_light` | 375 | 375 | 0 | 0 | 0 |
| `indirect_cascade_upscale` | 163 | 163 | 0 | 0 | 0 |
| Remaining 72 modules | 637 | 637 | 0 | 0 | 0 |
| **Project total** | **4,213** | **4,053** | **160** | **10,702** | **320** |

In each corpus, 77 of 80 modules match every packed byte for every shader.
The installed release adds a net ten exact `main_part` vertex programs and
nine exact `main_asset` programs. The same 160 shaders need symbolic proofs.
In the viewer, **Proof summary → Code changes** separates them into four
groups. The [register comparisons](TRANSLATION-VALIDATION.md#understand-register-changes)
can be reproduced from the two binaries.

| Count | Where | Difference | Example in the viewer |
| ---: | --- | --- | --- |
| 104 | `main_part` pixel | Different texture result lanes and corresponding uses | `#03E1ED1BD34697B5/diff/layout` |
| 26 | `main_part` vertex | One extra scalar copy to the same register component | `#17ADC700D0659794/diff/layout` |
| 16 | `main_particles` vertex | One MOV crosses six independent instructions | `#150263A38D6A98F1/diff/layout` |
| 14 | `main_slant` vertex | Equivalent UV calculations and different selection masks | `#F58063BE2BA112C2/diff/layout/cases` |

For each corpus, Z3 and cvc5 checked all 10,702 obligations, including
induction over 320 loops. The proof compares observable results for all
inputs under the [validation model](TRANSLATION-VALIDATION.md). Both
programs share deterministic operations on the same ordered operands.
No comparison requires floating-point commutativity. Each changed shader
has a replayable query. The code-change descriptions explain the proof
and play no role in accepting it.

For the project reference, the original compressed file was unavailable.
The cache-level check uses a repack of the retained original bytes with
SHA-256 `c58bdecb5f34656e80fd71c7992d239d59fe96bbd1003ad52ea67e923c0d597e`.
Its job and resource tables, descriptors and every extracted shader matched
the retained project. The installed release was checked against its actual
cache file.

## Reading the lifts

* `main_part` shares material helpers with assets and characters. The
  recovered features select vertex transforms, paint, coverage, texture
  inputs, surface decoding, lighting and render targets. Start with the
  painted pixel shader `9DDDCDCF5761B059`.
* `indirect_cascade_upscale` and `indirect_light` have 163 and 375 variants
  respectively. Each has one shared `mainPS`. Follow the includes for depth
  reconstruction, AO, cascade filtering, screen-space shadows and GI tracing.
* Large algorithms such as clustered culling, temporal accumulation and
  volumetric integration retain arithmetic ordering where the order affects
  floating-point results. Helper names express the inferred purpose. The
  original comments and source layout cannot be recovered from this cache.

```powershell
uv run sm-shaders materialize output main_part --selector 9DDDCDCF5761B059 build\painted.hlsl
uv run sm-shaders export output build\lighting --viewer --fp32 -m indirect_light -m indirect_cascade_upscale
```

## Validation layers

1. **Recovery** checks the manifest, selector expansion, fingerprints and
   retained bytecode hashes. `verify` reports the directory digest.
2. **Compilation and interface** checks FXC input, entry point, stage, signatures,
   interpolation, reflected resources and layouts, and dispatch dimensions.
   An advisory resource-use flag can change without altering a binding.
3. **Translation validation** checks the newly compiled bytes. Strongest
   is exact DXBC identity, followed by identical program bytes with a
   compatible interface. For differing programs we prove equal observable
   behavior by SSA, event matching, loop induction and SMT. Keep ordered and
   conditional proofs separate. Read the [proof guide](TRANSLATION-VALIDATION.md)
   for the arithmetic policy, limitations and research.
4. **Packaging** checks the packed shaders and metadata after decompression.
   The same binary programs can have different DXBC directory order or be
   contained in different LZ4 encodings. Cache hashes alone cannot tell
   whether a shader changed.
5. **Device checks** compare each shader to the original on both hardware
   and Microsoft's WARP software adapter. Mutation tests check whether the
   fixtures can expose selected path changes.

## Reproduce the checks

Set `$original` to the source cache used to create `output`. Use new paths
for outputs and reports. The full cross-check recompiles every variant
and runs both solvers on every differing executable. Use `--ordered-only`
to require success without arithmetic swap assumptions.

```powershell
uv run sm-shaders verify output
uv run sm-shaders build output build\semantic.sbc --ordered-only --jobs 8
uv run --extra cvc5 sm-shaders prove output --require-all --ordered-only --cvc5 `
  --original-cache $original --rebuilt-cache build\semantic.sbc `
  --evidence build\proofs --proof-tree --timeout-ms 12000 -j 8
uv run --extra cvc5 sm-shaders replay build\proofs --corpus output --require-all --cvc5 `
  --original-cache $original --rebuilt-cache build\semantic.sbc `
  --report build\proof-replay.json --timeout-ms 12000 -j 8
```

The evidence includes FXC input and both binary files for each key. The 160
symbolic comparisons also have `query.smt2` and `z3.proof`. Replay checks
the stored file hashes and proves the regenerated queries again.

To compare the optional order restoration backend as well, run the following
after the raw build.

```powershell
.\scripts\get-dxbc-writer.ps1
uv run sm-shaders build output build\ordered.sbc --restore-order --jobs 8
uv run --extra cvc5 sm-shaders export output build\checked --viewer --verify-shared `
  --cvc5 --fp32 --restore-order --require-all --original-cache $original `
  --rebuilt-cache build\semantic.sbc --restored-cache build\ordered.sbc -j 8
node src/shader_toolchain/reader/check-library.js build/checked --ordered-only --corpus output --require-all --shared output/semantic
node src/shader_toolchain/reader/check-library.js build/checked --restored --corpus output --require-all --shared output/semantic
uv run --extra cvc5 sm-shaders replay build\checked --corpus output --require-all --cvc5 `
  --original-cache $original --rebuilt-cache build\semantic.sbc --restored-cache build\ordered.sbc `
  --timeout-ms 12000 -j 8 --report build\replay.json
```

Open `build/checked/index.html#summary` in a browser. Select a count in
**Proof summary** to inspect the corresponding shaders. The report has
the same breakdown in `summary.by_module` and lists the four kinds of
code changes in `summary.layouts`.

To try a maintained recipe change, refresh its module and any consumers of
shared headers. This command checks for local semantic edits first.

```powershell
uv run python scripts\apply-semantic-module.py output main_part
uv run sm-shaders prove output -m main_part --ordered-only
```

## Exercise the fixtures

For each corpus we ran the raw FXC programs on an RTX 5090 and Microsoft
WARP. One campaign used the standard synthetic samplers and another used
the [game's startup samplers](GAME-SAMPLERS.md) with trilinear texture
filtering. Each row gives the counts for **one device and one sampler
configuration**. The identical binaries from the two optional build modes
do not contribute extra observations.

| Corpus | Shaders | Cases | Values compared | Bit differences |
| --- | ---: | ---: | ---: | ---: |
| Project | 4,213 | 8,496,112 | 14,507,351,063 | 0 |
| Installed release | 4,232 | 8,573,993 | 14,508,912,782 | 0 |

We used seed `0x534D5F5348415245`, 4,099 vertices per vertex shader and
1,024 cases per pixel or compute shader. The native harness first ran the
original against itself. We matched both tested hashes to the original
and verified compiler output in the cache build. These checks cover
specific inputs and pipeline settings. The SSA proofs cover the stated
model for all inputs.

We made 508 deliberate edits across the 80 project modules. Each changed
at least one output on WARP. Across all edits, 1,287,951 words differed
and no edit passed validation. The outcomes have different meanings.

| Edits | Validation result |
| ---: | --- |
| 393 | A countermodel violates at least one obligation in the abstraction. |
| 94 | FXC changed the runtime interface. |
| 16 | A constant buffer declaration changed its size or indexing mode. |
| 4 | The implicit LOD or derivative sites could no longer be paired. |
| 1 | Removing the impostor dither fade changed the event count. |

The last three rows are unsupported comparisons. The device run establishes
their observed differences. For all 393 countermodels we saved a
[concrete assignment](TRANSLATION-VALIDATION.md#7-check-a-counterexample)
to the abstract operations and inputs. Z3 and cvc5 both confirmed that each
assignment satisfies its difference query. All 138 queries with bit-field
operations used exact word semantics.

For example, changing `AO_DEPTH_RANGE` from `499.9` to `49.9` in the cascade
upscaler `AEDE88DF42CB8FB5` changed 1,494 words. Changing the slant stretch
in `71699A318FA36807` changed eight. The countermodel for that edit points
to `UV0.y`. The WARP inputs and the solver assignments are separate evidence.

In separate arithmetic probes, WARP produced 364 bit
differences in 7,128 operand swaps, including signed zeros and NaN payloads.
The RTX 5090 produced none in that sample. See the [device probe
discussion](TRANSLATION-VALIDATION.md#test-the-assumptions-on-real-devices)
for why swapping operands requires an additional assumption.

A separate [glass stress test](TRANSLATION-VALIDATION.md#a-counterexample-on-a-game-shader)
caught a signed-zero difference in an earlier build. All 327 current
transparent glass variants matched in each cache with linear and point
frame filtering and the two negative alpha inputs. This covers 669,696
words per device and cache. Reversing just the final `max` in ten diagnostic
copies reproduced all 160 WARP differences. The six game texture-quality
settings added 2,009,088 matching words per device and cache.

The native harness includes vertex, pixel and compute entry points. The
baseline runs against itself first. Failures save the input and outputs for
diagnosis. The following example tests all indirect-light pixels on hardware,
then on WARP. For the other stages use `--stage vertex` with `--cases 4099`
and `--stage compute` with `--cases 1024` on their respective modules.

```powershell
.\scripts\build-gpu-harness.ps1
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
inputs. Apply the edit once to the specialized source in memory, leaving
the shared HLSL unchanged.

Add `--game-samplers trilinear` to the two batch commands for the game
sampler campaign. To test the optional operand restoration pass, replace
`--prove` with `--restore-order`. The tool checks the original and emitted
shader hashes against the proof and tests that exact pair. To retain each
proof result and device comparison, add `--report build\module-results.json`
with a different filename for each command.

`gpu-fuzz --prove` validates the exact shader pair sent to the harness.
The coverage script injects temporary source edits. A successful mutation
test requires an observable device change. The proof checker must also
withhold equivalence when a change is observed. A refusal to prove an
edit is weaker than an SMT countermodel, and a model can be abstract.

Device coverage is finite and uses synthetic resources and constants. Some
sample and derivative fixtures restrict spatial arrangements. The SSGI
cascade uses spatially varying 8×8 inputs to make Gather ordering observable.
Volumetrics use coherent light-mask records, cone and sphere data, cookie
textures and shadow resources. These fixtures complement the proof model.
They do not recreate every draw call, sampler configuration or game frame.
