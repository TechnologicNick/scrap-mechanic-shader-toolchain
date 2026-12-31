# Validation results for the two reference caches

On December 31, 2026 we reproduced **all 80 modules** in each cache,
from the smallest copy pass to [painted parts and indirect lighting](READING-THE-SHADERS.md).
Every reconstructed program matched its original instructions and
runtime interface. Both complete compressed files matched the original
hashes. These results cover the two inputs below. They say nothing about
the source names and comments lost in compilation or a future game build.

## Tested inputs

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

Use `Get-FileHash -Algorithm SHA256 $cache` to identify your own file.
The [4,141-shader cache](SHADERS-SBC-FORMAT.md#cache-contents-by-release)
used to study the format was a third input. The [July comparison](HOW-WE-LIFTED-THE-SHADERS.md#was-it-just-the-compiler-switches)
reruns the old code on the project cache so that the keys stay fixed.

## Validation results

We recompiled every variant from HLSL using the shared modules and
the specialized sources. They produced the same FXC output for every
key. No shader needed a bytecode fallback, operand rewrite or symbolic
equivalence proof. The first three numeric columns below partition each
cache by the result **before packing**. The last column checks the
actual DXBC extracted from each rebuilt slot.

| Corpus | Raw DXBC identical | Program identical with different container | Needs SSA | Packed DXBC identical |
| --- | ---: | ---: | ---: | ---: |
| Project | 4,211 | 2 | 0 | 4,213 / 4,213 |
| Installed release | 0 | 4,232 | 0 | 4,232 / 4,232 |

Raw identity includes the full DXBC header, directory and chunks. All
4,196 common keys produced the same raw FXC bytes in both releases. The
installed cache stores the chunks in the opposite order from FXC. In both
releases, packing adds empty legacy input and output signatures to two
minimum-precision FSR shaders, `6572AB2328561F6E` and `CCB50F1969826607`.
All three builds agreed, using the shared source,
the specialized source with `--ordered-only`, and the standalone library
with `--restore-order`. The latter performed zero edits.

The entire compressed **shaders.sbc** also matches for both releases.
The installed build matched the 2,155,837-byte game file directly. The
original project file was unavailable, so we checked the 2,133,471-byte
build against the SHA-256 recorded at extraction. Repacking the retained
project DXBC, job table, resource IDs and descriptors independently gave
the same hash. Both paths use [raw LZ4 at HC level 9](SHADERS-SBC-FORMAT.md#cache-serialization).

[At `3cd213e`](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/3cd213e172daf95ea56f6b3124a5a4d5a2cf5c33), fresh reconstruction with the decompilers
and a separate refresh of all 80 modules agreed on all 4,590 project
files and all 4,609 installed files, including the manifests. Each
`semantic_proof` recorded the same FXC hash and verdict as its
corresponding library entry.

### Does skipping the decompilers change the result?

We ran [the reflection route](ARCHITECTURE.md#recover-declarations-then-supply-the-algorithm)
on both inputs. For each cache, the 216 files under `semantic/`, 80
variant tables and every retained DXBC file matched the previously
generated corpus byte for byte. Every key had the same compiler hash
and proof result. The raw `hlsl/` tree and manifest do differ because
this route records declarations in place of a mechanical lift. A fresh
`--byte-exact` build from the reflection route also reproduced the
installed game file.

### The last 160 differences

At revision [`02aba11`](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/02aba1113712804250a3857c8f895762a6c8f66b), the same 160 programs in each cache required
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
[register comparisons](SHADER-LIBRARY.md#understand-register-changes)
explain how the earlier differences were proved harmless.

## Reproduce the checks

1. [Reconstruct and verify the corpus](../README.md#read-your-own-cache).
   `verify` checks fingerprints and retained bytes. It does not compile.
2. [Build with `--byte-exact`](../WORKFLOW.md#rebuild-the-cache) to test
   the instructions, packed DXBC and full cache hash from fresh HLSL.
3. [Recompile and replay](TRANSLATION-VALIDATION.md#reproduce-the-complete-cache-check)
   with the original and rebuilt caches, or [inspect the packed bytes](SHADER-LIBRARY.md#inspect-the-actual-packed-bytes)
   in the offline library. Keep `--require-all` for a complete comparison.
4. [Run device comparisons](GPU-TESTING.md#exercise-a-whole-family)
   to exercise the fixtures or check deliberate source edits.

The [architecture guide](ARCHITECTURE.md) shows where these checks run.
The [proof guide](TRANSLATION-VALIDATION.md) describes the symbolic
path for edits that change the instructions.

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

### Mutation tests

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

### Operand order

In separate arithmetic probes, WARP produced 364 bit
differences in 7,128 operand swaps, including signed zeros and NaN payloads.
The RTX 5090 produced none in that sample. See the [device probe
discussion](GPU-TESTING.md#test-the-assumptions-on-real-devices)
for why swapping operands requires an additional assumption.

A separate [glass stress test](GPU-TESTING.md#a-counterexample-on-a-game-shader)
caught a signed-zero difference in an earlier build. All 327 current
transparent glass variants matched in each cache with linear and point
frame filtering and the two negative alpha inputs. This covers 669,696
words per device and cache. Reversing just the final `max` in ten diagnostic
copies reproduced all 160 WARP differences. The six game texture-quality
settings added 2,009,088 matching words per device and cache.
