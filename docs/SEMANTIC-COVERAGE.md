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

**All 80 modules reproduce their original program bytes and all packed
DXBC bytes in both caches.** Every variant was recompiled from HLSL. No
shader needed a bytecode fallback, operand rewrite or symbolic equivalence
proof. The shared modules and standalone sources produced the same FXC
output for every key.

| Corpus | Raw DXBC identical | Program identical with different container | Needs SSA | Packed DXBC identical |
| --- | ---: | ---: | ---: | ---: |
| Project | 4,211 | 2 | 0 | 4,213 / 4,213 |
| Installed release | 0 | 4,232 | 0 | 4,232 / 4,232 |

Raw identity includes the full DXBC header, directory and chunks. All
4,196 common keys produced the same raw FXC bytes in both releases. The
installed cache stores the chunks in the opposite order from FXC. In both
releases, packing adds empty legacy input and output signatures to two
minimum-precision FSR shaders, `6572AB2328561F6E` and `CCB50F1969826607`.
The last column compares the actual bytes extracted from each rebuilt slot
to its retained original. All three builds agreed, using the shared source,
the specialized source with `--ordered-only`, and the standalone library
with `--restore-order`. The latter performed zero edits.

The entire compressed **shaders.sbc** also matches for both releases.
The installed build matched the 2,155,837-byte game file directly. The
original project file was unavailable, so we checked the 2,133,471-byte
build against the SHA-256 recorded at extraction. Repacking the retained
project DXBC, job table, resource IDs and descriptors independently gave
the same hash. Both paths use [raw LZ4 at HC level 9](SHADERS-SBC-FORMAT.md#cache-serialization).

We also reconstructed both caches in empty directories and independently
refreshed all 80 modules in the existing corpora. All 4,590 project files
and 4,609 installed files matched byte for byte, including the manifests.
Every `semantic_proof` now records the same raw FXC hash and verdict as
the corresponding library entry.

### The last 160 differences

At revision `d914888`, the same 160 programs in each cache required
ordered SSA comparisons. Z3 and cvc5 checked 10,702 obligations including
320 loops per cache. Four changes in shared HLSL now make FXC emit the
original instruction streams. The other compiler outputs are unchanged.
Replaying the old evidence and the new evidence against the same original
shaders confirmed all 160 transitions. The offline byte checker rejected
exactly these 160 keys in each previous library.

The [incremental checker](ITERATION.md#working-on-a-shader) also caught
all 160 cached SSA results in each release with `--program-exact`. After
updating the shared files, `--quick 1` retried every failing key. All
160 passed and the next run sampled one variant per affected module.

| Variants | Shader | What changed in HLSL | Example key |
| ---: | --- | --- | --- |
| 104 | `main_part` pixel | Keep gloss, glow and specular in ASG sample order and double the specular–gloss product. This preserves the temporary lanes across dissolve. | `03E1ED1BD34697B5` |
| 26 | `main_part` vertex | Read the placement origin under `/Od` even without a plane varying. FXC reuses the last translation component and drops the self-copy. | `17ADC700D0659794` |
| 16 | `main_particles` vertex | Separate light orientation and tangent writes under the same lighting condition. FXC merges the branches and writes Z first. | `150263A38D6A98F1` |
| 14 | `main_slant` vertex | Write diagonal UV components in output order and test the four axis faces independently. | `F58063BE2BA112C2` |

Open `#summary/packed` in a cache-bound viewer to inspect all packed results,
or append `/diff` to an example key in the URL fragment. The historical
[register comparisons](TRANSLATION-VALIDATION.md#understand-register-changes)
explain how the earlier differences were proved harmless.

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
for outputs and reports. The first build requires byte identity through
compression. The proof and replay commands independently recompile HLSL
and bind each shader to its cache slot.

```powershell
uv run sm-shaders verify output
uv run sm-shaders check main_part main_slant main_particles --program-exact
uv run sm-shaders build output build\semantic.sbc --shared output\semantic --byte-exact --jobs 8
uv run --extra cvc5 sm-shaders prove output --require-all --ordered-only --cvc5 `
  --original-cache $original --rebuilt-cache build\semantic.sbc `
  --evidence build\proofs --proof-tree --timeout-ms 12000 -j 8
uv run --extra cvc5 sm-shaders replay build\proofs --corpus output --require-all --cvc5 `
  --original-cache $original --rebuilt-cache build\semantic.sbc `
  --report build\proof-replay.json --timeout-ms 12000 -j 8
```

The evidence includes FXC input and both binary files for each key.
For an edit that changes the program, `--ordered-only` allows an SSA proof
without arithmetic swap assumptions. In that case the proof directory
also contains `query.smt2` and `z3.proof`. Exact programs need neither.

To compare the optional order restoration backend as well, run the following
after the raw build.

```powershell
.\scripts\get-dxbc-writer.ps1
uv run sm-shaders build output build\ordered.sbc --restore-order --jobs 8
uv run --extra cvc5 sm-shaders export output build\checked --viewer --verify-shared `
  --cvc5 --fp32 --restore-order --require-all --original-cache $original `
  --rebuilt-cache build\semantic.sbc --restored-cache build\ordered.sbc -j 8
node src/shader_toolchain/reader/check-library.js build/checked --byte-exact --corpus output --require-all --shared output/semantic
node src/shader_toolchain/reader/check-library.js build/checked --restored --corpus output --require-all --shared output/semantic
uv run --extra cvc5 sm-shaders replay build\checked --corpus output --require-all --cvc5 `
  --original-cache $original --rebuilt-cache build\semantic.sbc --restored-cache build\ordered.sbc `
  --timeout-ms 12000 -j 8 --report build\replay.json
```

Open `build/checked/index.html#summary/packed` in a browser. Select a count
to inspect the corresponding shaders. The report groups the same results
by module in `summary.by_module`. In a byte-identical build,
`summary.layouts` is empty.

To try a maintained recipe change, refresh its module and any consumers of
shared headers. This command checks for local semantic edits first.

```powershell
uv run python scripts\apply-semantic-module.py output main_part
uv run sm-shaders prove output -m main_part --ordered-only
```

For a corpus created by an older revision, refresh every module to populate
missing `semantic_proof` fields and update validation fingerprints. Selecting
one module leaves unrelated entries at their previous revision. A fresh
`reconstruct` also validates the full set.

```powershell
$manifest = Get-Content -Raw output\manifest.json | ConvertFrom-Json
$modules = $manifest.summary.semantic_recipes.name
uv run python scripts\apply-semantic-module.py output @modules
uv run sm-shaders verify output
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
and verified compiler output in the cache build. For each sampler setting
and device we reran 1,253 variants per release, including all 160 former
SSA comparisons. The other 2,960 project variants and 2,979 installed
variants reused measurements only when source, original shader, compiler
settings, driver selection, fixture, seed and harness agreed. These
results cover specific inputs and pipeline settings. Program byte identity
holds independently of those inputs.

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

The installed release has two additional vertex tests. Removing inverted
occlusion changed 64 words and zeroing the third asset pose weight changed
960. Across all 510 edits, WARP reported 1,288,975 differing words. The
checker found 394 countermodels, 95 interface changes and 21 unsupported
comparisons. Each of the 508 common tests produced the same edited FXC
output and changed the same number of words in both releases.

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
