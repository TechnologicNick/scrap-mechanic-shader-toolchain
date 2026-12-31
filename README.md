# Scrap Mechanic Shader Toolchain

How does paint change the color of a part? Where does the game store its
gloss? This Windows tool turns Scrap Mechanic's compiled shader cache into
**80 readable modules** in High-Level Shading Language (HLSL). You can
follow a value from a texture sample to a pixel, inspect the DirectX
instructions behind a line of code and recompile the shaders to check
the result.

[Read the painted part walkthrough](docs/READING-THE-SHADERS.md) ·
[How we reconstructed the shaders](docs/HOW-WE-LIFTED-THE-SHADERS.md) ·
[Architecture](docs/ARCHITECTURE.md)

![Offline shader library showing how a painted part writes color, material and normal data to three render targets](docs/images/shader-library.png)

## What was recovered?

The cache preserves compiled DirectX bytecode (DXBC), entry points, feature
flags and resource layouts. It loses the original source text.

A single surface can have many *variants*. A painted part needs a
different shader when it has a normal map, for instance. We inferred
names and function boundaries, wrote the [shared HLSL](src/shader_toolchain/recipes/assets)
and added [recipes](src/shader_toolchain/recipes) that assemble the code
for each variant. A new shader family may need a new recipe.

We recompiled every shader in two caches. **Both complete compressed files
matched their original SHA-256 hashes.** The [validation report](docs/SEMANTIC-COVERAGE.md)
identifies the inputs and explains why some individual DXBC containers
differ before packing.

| Reference cache | Matching programs | Matching DXBC after packing | Complete cache |
| --- | ---: | ---: | --- |
| Project | 4,213 / 4,213 | 4,213 / 4,213 | Recorded hash matched |
| Installed release | 4,232 / 4,232 | 4,232 / 4,232 | Game file matched |

## Read your own cache

Use 64-bit Windows 10 or 11, PowerShell, Git, [uv](https://docs.astral.sh/uv/)
and your own copy of `shaders.sbc`. uv manages Python 3.11 or newer.
The commands read the game file and write into the checkout. Adjust
`$cache` for your Steam library.

```powershell
git clone https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain.git
Set-Location scrap-mechanic-shader-toolchain
git submodule update --init third_party/FidelityFX-FSR third_party/SMAA
uv sync --locked

$cache = 'C:\Program Files (x86)\Steam\steamapps\common\Scrap Mechanic\Cache\Shaders\Release\shaders.sbc'
uv run sm-shaders reconstruct $cache output --no-decompilers
uv run sm-shaders verify output
```

Reconstruction compiles and checks thousands of variants and can take several
minutes. It uses all logical CPUs by default. To limit it, set
`$env:SM_SHADERS_JOBS = 6` before reconstruction. Use a fresh output
directory. `--no-decompilers` reads declarations using Direct3D reflection.
The two pinned shader libraries above supply the headers. You can skip
Visual Studio and the native decompilers.

**Start in `output\semantic\`.** Open `main_part.hlsl` for the shared
implementation. To see just one painted pixel shader, run these commands
from the repository root.

```powershell
uv run sm-shaders materialize output main_part build\painted.hlsl --selector 9DDDCDCF5761B059
uv run sm-shaders check main_part --selector 9DDDCDCF5761B059 --program-exact --preview build\painted
Invoke-Item .\build\painted\index.html
```

Look for `MaterialAlbedo` in `build\painted.hlsl`. In the preview, open
**DXBC diff** to see how the paint blend compiles. The screenshot above
shows the [full offline library](docs/SHADER-LIBRARY.md) for the project cache.
The preview contains just the shader you selected.

## Where to go next

* [Working with a cache](WORKFLOW.md) covers editing, rebuilding, sharing
  HLSL, optional native tools and troubleshooting.
* [The shader library](docs/SHADER-LIBRARY.md) explains how to browse all
  variants, compare instructions and check the evidence offline.
* [The cache format](docs/SHADERS-SBC-FORMAT.md) describes the file layout
  and how the game loads it.
* [Translation validation](docs/TRANSLATION-VALIDATION.md) explains what
  can be proved when instructions differ. [Device tests](docs/GPU-TESTING.md)
  show how one floating-point assumption failed.
* [Faster iteration](docs/ITERATION.md) covers live previews and focused
  checks while changing a recipe.

This is an unofficial project. Game caches and generated shader libraries
stay local. See [third-party components](WORKFLOW.md#third-party-components) for
the shader libraries, decompilers and their licenses.
