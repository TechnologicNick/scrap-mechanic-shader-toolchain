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
keys. A key can have a different define list even when the binary chunks
agree. Use each release's own manifest and job table.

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

For the library, use `export --viewer --fp32 --cvc5` and
`replay --corpus output --require-all --cvc5`. The **Proof summary** table
opens a filtered view of any per-module count. The report's
`summary.by_module` contains the same breakdown.

To try a maintained recipe change, refresh its module and any consumers of
shared headers. This command checks for local semantic edits first.

```powershell
uv run python scripts\apply-semantic-module.py output main_part
uv run sm-shaders prove output -m main_part --fp32
```

## Exercise the fixtures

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
uv run python scripts\check-shader-coverage.py output --warp --cases 64 --prove --bitwise `
  --report build\mutations.json
```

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
