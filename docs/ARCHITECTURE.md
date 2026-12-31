# How the toolchain works

Take the pixel shader for a painted part. Its cache entry gives us the
name `commonPS`. Reflection tells us the shader expects a texture named
`tDif` in slot `t0`. The instructions tell us how its sampled value
contributes to the color written to the first render target. None of those
records gives us a function called `MaterialAlbedo`. We put that boundary
back, then ask the compiler to show us what it does.

That division of work runs through the project. **Humans reconstruct the
algorithms. The toolchain recovers the inputs, generates each variant and
checks the compiled result against the game.** The checks can disprove a
particular interpretation without knowing what the original author called it.

```mermaid
flowchart TD
    A["Game cache · shaders.sbc"] --> B["Unpack tables and DirectX bytecode"]
    B --> C["Descriptors, bindings and layouts"]
    B --> D["Original DXBC per shader key"]
    C --> E["Recipes assemble shared HLSL"]
    H["Maintained HLSL helpers"] --> E
    E --> F["Select features and slice one entry point"]
    E -->|Direct shared build| G["FXC · Microsoft HLSL compiler"]
    F --> G
    G --> I["Compare program bytes and runtime interface"]
    D --> I
    I -->|Different instructions| J["Optional symbolic comparison"]
    I --> K["Offline library and evidence"]
    J --> K
    G --> L["Rebuild and unpack the cache"]
    D --> L
    L --> K
```

The arrows show data dependencies. You can inspect a single shader without
packing anything. An [exact build](../WORKFLOW.md#rebuild-the-cache) uses
the original programs as comparison targets and rejects any difference
in the compiled instructions, even one the symbolic checker can explain.

## One cache has several kinds of identity

A **module** is a source family such as `main_part`. A **variant** is one
compiled stage of that family, selected by an entry point and feature
definitions. A **key** identifies a cached shader. A **selector** such as
`SM_SHADER_9DDDCDCF5761B059` is our spelling of that key for tools and
generated source. Several compile jobs can point to the same shader.

[The parser](../src/shader_toolchain/sbc.py) opens the raw LZ4 block, reads
the tables and asks `D3DDecompressShaders` to unpack Microsoft's `BSCD` bundle.
A job points to a shader record. That record points to a bundle slot. Following
both indices matters when two caches store the same keys in different orders.
See the [on-disk layout](SHADERS-SBC-FORMAT.md) for field sizes.

[Reconstruction](../src/shader_toolchain/reconstruct.py) writes a directory
called a *corpus*. These files stay together.

| Path under `output/` | Purpose |
| --- | --- |
| `manifest.json` | Original file hash, jobs, resource IDs, shader records, compiler inputs and validation summaries |
| `dxbc/<key>.dxbc` | Original executable container for one shader, checked against its recorded hash |
| `hlsl/<module>.hlsl` | Raw decompiler output, or just recipe input declarations with `--no-decompilers` |
| `metadata/semantic-variants/<module>.json` | Selector, stage, entry point and definitions for each variant |
| `semantic/<module>.hlsl` | Readable entry points with feature conditions |
| `semantic/include/` | Reusable algorithms, buffer layouts and vendor headers |

## Recover declarations, then supply the algorithm

The shader interface is the agreement between the renderer and the program.
A texture's type and slot, a matrix's position in a constant buffer, and the
register carrying a vertex normal all belong to that agreement. *Reflection*
is the metadata in the compiled file that describes these bindings.

There are two ways to get the declarations used by the recipes.

* `--no-decompilers` reads [named fields and resources](../src/shader_toolchain/reflect.py)
  through `D3DReflect` and [emits the declarations](../src/shader_toolchain/declarations.py).
  Compute recipes supply their own texture and writable buffer declarations.
* The default run invokes 3Dmigoto, then tries DXDecompiler and an assembly
  listing for missing lifts. [Factoring](../src/shader_toolchain/hlsl.py)
  shares repeated text under feature tests in `hlsl/`. This also gives you
  low-level code to inspect when a family is unfamiliar. An incomplete
  mechanical lift can coexist with a fully checked readable implementation.

A [recipe](../src/shader_toolchain/recipes/__init__.py) recognizes a family
and combines its interface with [maintained HLSL](../src/shader_toolchain/recipes/assets).
For example, the [mesh recipe](../src/shader_toolchain/recipes/material.py)
pairs a part-specific vertex transform with the same pixel passes used by
assets and characters. The [fullscreen recipe](../src/shader_toolchain/recipes/fullscreen.py)
composes filters and lighting passes. The [compute recipe](../src/shader_toolchain/recipes/compute.py)
also records how to dispatch a kernel for testing.

One variant seldom references every buffer. The [binding merger](../src/shader_toolchain/recipes/material_bindings.py)
combines partial declaration orders from all variants at each stage. If
one shader mentions A before C and another mentions B before C, both
constrain where C can go. This recovers ordering information lost in a
list sorted by register. Overloaded names need explicit guards. For example,
`tCutoff` can be a 2D or 3D texture. A [packing probe](../src/shader_toolchain/recipes/abi_names.py)
compiles a buffer with and without explicit offsets and only simplifies the
layout when the binaries agree.

## One implementation, two compiler inputs

The same shared source can reach FXC by two routes.

1. **Direct** compilation expands local includes, restores definitions and
   lets FXC select the active code. Use `--shared output\semantic`.
2. **Specialized** compilation resolves [feature guards](../src/shader_toolchain/features.py),
   keeps [declarations reachable from the chosen entry point](../src/shader_toolchain/slice_hlsl.py)
   and [simplifies helper calls](../src/shader_toolchain/specialize_calls.py)
   where the module allows it. A referenced constant buffer keeps its entire
   layout. `materialize` and `export` make this view convenient to read.

For the painted part the second route keeps the G-buffer pass and drops
glass, picking and water. Both routes use the recorded entry point and
stage profile. [FXC settings](../src/shader_toolchain/sbc.py) include
`/Ges /WX /O3`, switching to `/Od` for vertices with `VS_SKIP_OPTIMIZATION`.
`export --viewer --verify-shared` compiles both forms and requires identical
FXC output. This catches mistakes introduced by our own simplifications.

## What decides whether a lift is correct?

[Recipe validation](../src/shader_toolchain/recipes/validation.py) checks
the interface and follows the values behind each output and memory effect.
These [dependency traces](../src/shader_toolchain/dataflow.py) are useful
for diagnosis. Every candidate also goes through the [binary checker](../src/shader_toolchain/proof/solver.py).
A trace disagreement requires an ordered proof.

For different instruction streams, the symbolic checker creates a new
value for each write to a register component. This is *static single
assignment* (SSA). A register can hold color, then a normal, without
giving the two values the same identity. The checker asks whether the
two programs can disagree on a visible result, an ordered memory event
or a loop step. A proof only covers its [model and assumptions](TRANSLATION-VALIDATION.md).
The SSA representation is used for comparison. The readable HLSL comes
from the recipes.

The [D3D11 runner](../native/gpu_diff/main.cpp) provides an independent
experiment. It sends identical synthetic inputs to both programs on
hardware or Microsoft's software renderer. [Deliberately changed shaders](GPU-TESTING.md)
test whether those inputs expose a mistake. A passing draw covers the
cases run. The [coverage report](SEMANTIC-COVERAGE.md) separates these
measurements from the byte comparisons.

## What gets saved?

* [Build](../src/shader_toolchain/build.py) can preserve unchanged original
  shaders during editing. With `--byte-exact` it recompiles every variant,
  packs the results using the original tables, unpacks each slot and checks
  the complete file hash. The same instruction bytes can sit in different
  DXBC containers before packing.
* [Export](../src/shader_toolchain/export.py) writes specialized sources and
  optionally a [local HTML reader](../src/shader_toolchain/reader). It can
  include the original and compiled bytes, shader-to-source links, packed
  captures and proof evidence. [Replay](../src/shader_toolchain/proof/replay.py)
  recompiles the captured inputs. The [standings page](../src/shader_toolchain/standings.py)
  reads the viewer catalogs and links back to their evidence.
* [Incremental checks](ITERATION.md) cache work in SQLite. They can reuse
  compiler output for the same input and proof results for the same binary
  pair. `prove`, `replay` and `check --release` run fresh checks. A saved
  result says what was checked at that time.

To follow one shader through these steps, see [Reading the recovered shaders](READING-THE-SHADERS.md).
For the design decisions behind the pipeline, see [How we lifted the shaders](HOW-WE-LIFTED-THE-SHADERS.md).
