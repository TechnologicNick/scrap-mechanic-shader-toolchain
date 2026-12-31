# Working with a shader cache

Start with the [Windows setup](README.md#read-your-own-cache). These
PowerShell examples assume you are in the checkout, `$cache` points to
your original `shaders.sbc` and `output` contains its reconstruction.
Keep the original file. Pick fresh destinations under `build\` for
generated files. There is no need to change your game installation.

## Find a shader

A module groups related shaders. Each variant has a stage, an entry
point, a set of feature definitions and a 16-digit hexadecimal key.
List the pixel variants of `main_part`, then select one.

```powershell
uv run sm-shaders materialize output main_part --stage pixel --list
uv run sm-shaders materialize output main_part build\part.hlsl `
  --selector 9DDDCDCF5761B059 --split-bindings
```

Read `build\part.hlsl` and `build\part.bindings.hlsl` together. The
first file gives the compiler settings and the functions this variant
uses. The second keeps resource declarations out of the way. A selector
can also be written `SM_SHADER_9DDDCDCF5761B059`. If a key is missing
from your release, pick one from `--list`. Use `--define` or `--without`
with an exact definition from that list to narrow the selection.

The [source walkthrough](docs/READING-THE-SHADERS.md) follows the values
through the shaders. The [offline library](docs/SHADER-LIBRARY.md) lets
you switch variants and see their compiled instructions side by side.

## Choose where to edit

| Goal | Files to change | How to test |
| --- | --- | --- |
| Experiment with your own cache | `output\semantic\` and its `include\` directory | Build an edited cache below |
| Work on the maintained shaders | [HLSL assets](src/shader_toolchain/recipes/assets) or [Python recipes](src/shader_toolchain/recipes) | Preview, regenerate and run the tests below |
| Work on a separate shared source tree | An unpacked archive's `shared\` directory | `check --shared` or `build --shared` |
| Edit standalone variants | A complete `export` directory | `prove --library` or `build --library` |

A single `materialize` file is a reading copy. Editing it leaves the
corpus unchanged. Keep one authoritative edit per variant. A build
rejects conflicting edits. Leave `dxbc\`, the manifest and the variant
tables intact. With `--no-decompilers`, `hlsl\` contains declarations
only. The implementation is under `semantic\` in either setup.

## Rebuild the cache

**Reproduce the original.** Run this on an unedited corpus. It sends
every shared variant through FXC, checks the program bytes and runtime
interface, verifies every unpacked DXBC against the original and checks
the compressed file hash. It rejects fallbacks and bytecode rewrites.

```powershell
uv run sm-shaders build output build\exact.sbc --shared output\semantic --byte-exact -j 8
Get-FileHash -Algorithm SHA256 $cache, .\build\exact.sbc
```

**Build an intentional change.** After editing `output\semantic\`,
use the default build. It recompiles affected variants and reuses the
original DXBC for unchanged ones. Token fingerprints ignore formatting
and comments. A change to a helper can affect many variants. Compilation
errors and changes to the runtime interface stop the build.

```powershell
uv run sm-shaders build output build\edited.sbc -j 8
uv run sm-shaders compare $cache build\edited.sbc `
  --report build\comparison.json --diff-dir build\assembly-diffs
```

Read `build\edited.sbc.build.json` for the source and build decision per
key. Look in `build\edited.sbc.diffs\` for assembly changes. `compare`
checks two cache files independently, separating program, container,
assembly and interface differences. It can also compare game releases.

**Validate a refactor.** Use `prove` to recompile a selection and compare
its meaning with the original. `--ordered-only` rejects proofs that need
floating-point operand swaps. It can accept different instruction bytes
if their results are provably equal under the [execution model](docs/TRANSLATION-VALIDATION.md).

```powershell
uv run sm-shaders prove output -m main_part --selector 9DDDCDCF5761B059 --ordered-only
```

For the whole cache, `build --ordered-only` enforces that policy while
packing. `build --recompile-all` just forces compilation. A default build
of an untouched corpus mainly tests preservation and packing.

## Package the source

```powershell
uv run sm-shaders archive output build\shared.zip
uv run sm-shaders archive output build\lighting.zip -m indirect_light -m indirect_cascade_upscale --standalone
```

The ZIP contains `shared\` with the requested HLSL and every required
include. `--standalone` adds the specialized files and bindings under
`standalone\`. Both archives omit game binaries. A viewer export
**does contain DXBC** and has a different purpose. Keep the matching
corpus to recompile shared source with the original feature definitions.

## Change a recipe

Start with an unedited corpus. For changes to existing HLSL assets,
[preview the edited files](docs/ITERATION.md#choosing-the-inputs) using
the revision that produced the corpus. If that was the current commit,
a short development loop looks like this.

```powershell
uv run sm-shaders check main_part --assets-ref HEAD --quick --program-exact
uv run python scripts/apply-semantic-module.py output main_part --revalidate-all
uv run sm-shaders verify output
uv run sm-shaders check main_part --program-exact
uv run --extra cvc5 pytest -q
```

Regeneration updates the selected modules and consumers of changed
headers. Pass several module names together for a shared edit. The
script protects local semantic edits. Structural changes to recipes or
fixtures need regeneration. `verify` checks the reconstructed files
against their manifest and reports a digest. It does not recompile HLSL.

For contributions, describe the shader keys and feature combinations
that motivated the change. Include before and after counts and the
commands you ran. Commit the maintained assets, recipes and tests.
Keep local caches, generated code and captures out of the commit.

## Optional native tools

For raw decompilation, install Visual Studio 2022 with **Desktop
development with C++**, the v143 toolset and Windows SDK 10.0.19041.0.
DXDecompiler also uses the .NET SDK and .NET Framework 4.7.2 targeting
pack. Then run the following in the same checkout.

```powershell
git submodule update --init --recursive
.\scripts\build-third-party.ps1
uv run sm-shaders reconstruct $cache build\with-decompilers
```

The script builds [3Dmigoto](third_party/3Dmigoto),
[DXDecompiler](third_party/DXDecompiler) and the [D3D11 test runner](native/gpu_diff).
This adds mechanical shader bodies to `hlsl\`. Check each `lift_status`
before using one. A decompiler can produce incomplete code or fall back
to assembly even when the shared recipe fully reproduces the shader.

* For [device tests](docs/GPU-TESTING.md) alone, run
  `.\scripts\build-gpu-harness.ps1` with the C++ tools.
* The [offline checker](docs/SHADER-LIBRARY.md#verify-an-export-without-fxc)
  uses Node.js. The browser itself works directly from disk.
* `uv run --extra cvc5` enables an independent solver for commands with
  `--cvc5`. The experimental [operand writer](docs/TRANSLATION-VALIDATION.md#restoring-operand-order)
  has its own optional download. Neither is required for exact builds.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Missing FSR or SMAA header | Initialize both submodules in the [quick start](README.md#read-your-own-cache). A GitHub source ZIP omits their contents. |
| Missing decompiler executable | Use `reconstruct --no-decompilers` for the readable source or build the native tools above. |
| Output already exists | Choose another destination. Reconstruction, exports and builds protect existing results. |
| High CPU or memory use | Set `$env:SM_SHADERS_JOBS = 8` before reconstruction. Use `-j 8` on commands that offer a worker count. |
| `verify` reports a source mismatch after editing | This checks original fingerprints. Use `check`, `prove` or `build` to evaluate edits. |
| Unknown family or unexpected program differences | Record the cache hash, shader key, exact command and compiler version. Compare your hash with the [tested inputs](docs/SEMANTIC-COVERAGE.md). |

Use `uv run sm-shaders --help` to list commands and add `--help` to any
subcommand to see its options.

## Third-party components

The [submodule list](.gitmodules) records the repositories. Git pins each
dependency to a specific revision. Read the upstream notices at those
revisions, especially when working with generated headers.

| Component | Where it is used | Upstream notice |
| --- | --- | --- |
| [AMD FidelityFX FSR](https://github.com/GPUOpen-Effects/FidelityFX-FSR) | Upscaling and sharpening headers | [license.txt](https://github.com/GPUOpen-Effects/FidelityFX-FSR/blob/a21ffb8f6c13233ba336352bdff293894c706575/license.txt) |
| [SMAA](https://github.com/iryoku/smaa) | Morphological antialiasing header | [LICENSE.txt](https://github.com/iryoku/smaa/blob/71c806a838bdd7d517df19192a20f0c61b3ca29d/LICENSE.txt) |
| [3Dmigoto](https://github.com/bo3b/3Dmigoto) | Optional mechanical decompilation | [COPYING.txt](https://github.com/bo3b/3Dmigoto/blob/4ce5f2f72b2777223d2e809dcdafec514ac98295/COPYING.txt) |
| [DXDecompiler](https://github.com/spacehamster/DXDecompiler) | Optional fallback decompiler | [LICENSE](https://github.com/spacehamster/DXDecompiler/blob/e7c32662bbf5909e0a80f12e9d07f510bfd0e220/LICENSE) |
