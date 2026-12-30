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

| Corpus and compiler output | Identical DXBC | Identical program only | Ordered proof | Conditional proof | Identical DXBC after packing |
| --- | ---: | ---: | ---: | ---: | ---: |
| Project, raw FXC | 2,002 | 2 | 471 | 1,738 | 2,004 |
| Project, restored order | 2,009 | 2 | 2,202 | 0 | 2,011 |
| Installed, raw FXC | 0 | 2,014 | 485 | 1,733 | 2,014 |
| Installed, restored order | 0 | 2,021 | 2,211 | 0 | 2,021 |

The first four columns partition the shaders before packing. The last column
compares the decompressed bytes in the rebuilt SBC to the original slot.
The installed release orders its DXBC chunks differently from FXC. In both
corpora, packing adds two empty legacy signature chunks to each of two
minimum-precision FSR shaders. All 135 compute programs match the original
instructions, and all 135 packed compute shaders are byte-identical.

An ordered proof allows arbitrary deterministic operations on the same
ordered operands, with the control, loop and resource model described in
the [validation guide](TRANSLATION-VALIDATION.md). Raw FXC still requires
floating-point operand symmetry in 25 modules. The optional
`--restore-order` pass changes the compiled bytes and independently proves
that result without the symmetry hypotheses. Keep the two claims separate.
It preserves the HLSL and never replaces an instruction with game bytecode.

| Project module | Programs | Packed FXC exact | Raw ordered proofs | Raw conditional proofs | Packed restored exact | Restored ordered proofs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `main_part` vertex | 891 | 860 | 31 | 0 | 860 | 31 |
| `main_part` pixel | 921 | 224 | 155 | 542 | 226 | 695 |
| `main_asset` | 447 | 183 | 100 | 164 | 184 | 263 |
| `main_character` | 177 | 81 | 33 | 63 | 81 | 96 |
| `main_particles` | 258 | 194 | 64 | 0 | 194 | 64 |
| `main_light` | 296 | 0 | 0 | 296 | 0 | 296 |
| `indirect_light` | 375 | 1 | 0 | 374 | 1 | 374 |
| `indirect_cascade_upscale` | 163 | 1 | 0 | 162 | 1 | 162 |

In both corpora 44 of 80 modules match every packed byte for every shader.
The other 36 have at least one symbolic proof. In the project run, 60,471
scalar equations document the raw FXC swaps. Restoring order changes 39,366
instructions, with 91 vector splits across 34 shaders. The resulting proofs
check 132,789 obligations including induction over 4,751 loops. The installed
run has 60,445 equations, 39,354 instruction changes, the same splits and
loop count, and 132,971 obligations. Both Z3 and cvc5 checked every symbolic
comparison for the raw and restored programs.

The installed `main_part` vertex stage has ten more exact programs. Its pixel
counts are identical. In `main_asset`, 183 raw programs match after packing,
114 have ordered proofs and 159 are conditional. With restoration, 184
match after packing and 272 have ordered proofs.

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
5. **Device checks** compare each shader to the original with deterministic
   data. A second campaign runs on Microsoft's WARP software adapter.
   Mutation tests check whether the fixtures can expose selected path changes.

## Reproduce the checks

Set `$original` to the source cache used to create `output`. Use new paths
for outputs and reports. The full cross-check generates and verifies solver
proofs for thousands of programs and can take considerably longer than a
normal build.

```powershell
uv run sm-shaders verify output
uv run sm-shaders build output build\semantic.sbc --recompile-all --jobs 8
uv run --extra cvc5 sm-shaders prove output --require-all --cvc5 --fp32 `
  --original-cache $original --rebuilt-cache build\semantic.sbc `
  --report build\validation.json --timeout-ms 12000 -j 8
```

For both compiler outputs, run the following after the raw build.

```powershell
.\scripts\get-dxbc-writer.ps1
uv run sm-shaders build output build\ordered.sbc --restore-order --jobs 8
uv run --extra cvc5 sm-shaders export output build\checked --viewer --verify-shared `
  --cvc5 --fp32 --restore-order --require-all --original-cache $original `
  --rebuilt-cache build\semantic.sbc --restored-cache build\ordered.sbc -j 8
node src/shader_toolchain/reader/check-library.js build/checked --restored --corpus output --require-all
uv run --extra cvc5 sm-shaders replay build\checked --corpus output --require-all --cvc5 `
  --original-cache $original --rebuilt-cache build\semantic.sbc --restored-cache build\ordered.sbc `
  --timeout-ms 12000 -j 8 --report build\replay.json
```

The **Proof summary** table
opens a filtered view of any per-module count. The report's
`summary.by_module` contains the same breakdown.

To try a maintained recipe change, refresh its module and any consumers of
shared headers. This command checks for local semantic edits first.

```powershell
uv run python scripts\apply-semantic-module.py output main_part
uv run sm-shaders prove output -m main_part --fp32
```

## Exercise the fixtures

For each corpus we tested raw FXC and restored order separately on an RTX
5090 and Microsoft WARP. Each of the four runs per corpus produced these
counts with the standard synthetic fixtures.

| Corpus | Shaders | Cases per build and device | Values compared | Bit differences |
| --- | ---: | ---: | ---: | ---: |
| Project | 4,213 | 8,496,112 | 14,507,351,063 | 0 |
| Installed release | 4,232 | 8,573,993 | 14,508,912,782 | 0 |

We used seed `0x534D5F5348415245`, 4,099 vertices per vertex shader and
1,024 cases per pixel or compute shader. The native harness first ran the
original against itself. We matched both tested hashes to the original
and verified compiler output in the cache build. These checks cover
specific inputs and pipeline settings. The SSA proofs cover the stated
model for all inputs.

On WARP the 450 deliberate edits across 80 modules changed 1,274,511
values. None passed translation validation. The checker produced 339
countermodels, reported 91 interface changes and declined 20 unsupported
comparisons. For those 20, the device result establishes the observed
difference. In separate arithmetic probes, WARP produced 364 bit
differences in 7,128 operand swaps, including signed zeros and NaN payloads.
The RTX 5090 produced none in that sample. See the [device probe
discussion](TRANSLATION-VALIDATION.md#test-the-assumptions-on-real-devices)
for why raw conditional proofs still carry assumptions.

A separate [glass stress test](TRANSLATION-VALIDATION.md#a-counterexample-on-a-game-shader)
caught a signed-zero difference on WARP in ten pixel shaders across
`main_part`, `main_asset` and `main_character`. It changes the frame sampler
to point filtering and supplies negative zero or a negative subnormal as
the alpha input. Restoring just the final `max` eliminated all 160 differences
per corpus. The fully restored shaders matched as well. The other 317
transparent glass variants matched with either sampler.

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

For the ordered campaign, replace `--prove` with `--restore-order` in the
two batch commands. The tool checks the original and emitted shader hashes
against the proof and tests that exact pair. To retain each proof result
and device comparison, add `--report build\module-results.json` with a
different filename for each command.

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
