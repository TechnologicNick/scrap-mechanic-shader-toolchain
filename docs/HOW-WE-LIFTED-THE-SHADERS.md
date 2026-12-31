# How we lifted Scrap Mechanic's shaders

In July 2026 a single file for `main_part` took up 22.7 MB. It compiled,
and we still had trouble answering a simple question. **Where does the
player's paint color enter the image?**

By December 31 the whole part family fit in 161 kB of shared HLSL, including
its helpers and bindings. Every one of its 1,812 shaders on the same cache
compiled to the original instructions. We started treating thousands of
related programs as examples of **one configurable algorithm**. We then
used the game's compiler output to test each decision about that algorithm.

## One pixel, two readings

Take `9DDDCDCF5761B059`, the pixel shader for a painted part. Here is a
slice of the July reconstruction, expanded for that key.

```hlsl
partPositionState.xyzw = tDif.SampleBias(LinearWrapWrap_s, v2.xy, cb_fMipBias).xyzw;
partPositionState.xyz = -v6.xyz + partPositionState.xyz;
o0.xyz = partPositionState.www * partPositionState.xyz + v6.xyz;
partPositionState.xyz = tAsg.SampleBias(LinearWrapWrap_s, v2.xy, cb_fMipBias).yzw;
o0.w = v6.w * partPositionState.y;
o2.xy = partPositionState.zx;
partPositionState.xy = tNor.SampleBias(LinearWrapWrap_s, v2.xy, cb_fMipBias).xy;
```

`partPositionState` was our name for temporary register `r0`. In seven
lines it holds a diffuse sample, a color difference, three material
properties and part of a normal. Its name suggests a position throughout.
The compiler is free to reuse the space as soon as the old value dies.

Trace the first output backwards. `v6.rgb` supplies the incoming paint.
The texture's alpha weights the difference between texture and paint.
At zero alpha the paint wins. At one the texture wins. Today's
[surface code](../src/shader_toolchain/recipes/assets/material_surface.hlsl)
specializes to this function for the same key.

```hlsl
float3 MaterialAlbedo(MaterialVaryings input, float4 diffuse)
{
    return lerp(input.color.rgb, diffuse.rgb, diffuse.a);
}
```

The [normal decoder](../src/shader_toolchain/recipes/assets/material_normals.hlsl)
and the material response each get their own values. We can now change
paint blending in one place. In the [DXBC viewer](SHADER-LIBRARY.md),
select the `return lerp` line. FXC turns it into a subtraction written
as `add` with a negative input, followed by a multiply-add (`mad`).

![Original and recompiled DXBC side by side, with the add and mad instructions linked to the HLSL paint blend](images/paint-blend.png)

**This shader already matched the game instructions in July.** A difference
in the disassembly came from a sampler name in the reflection table,
`LinearWrapWrap_s` versus `LinearWrapWrap`. A textual diff missed a match.
A byte check alone would have given us no reason to fix `partPositionState`.
Both are reasons to look at the source as well as the binary.

## What changed between July and December?

### July 27–29 · Make every variant compile

July established the cache reader, [factoring of repeated text](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/a9a594ad6f6b3fcc5f1bc2f789a030cd53c5a36c),
[recipes for known shaders](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/998bfb6ecb94bcff03ff16437237346461c0fd0a), [single-variant export](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/8d785adac0024c3bca7dbb16fb5758796cb96ef8)
and [device comparisons](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/4debcb5f64981a24fd84a10429e93211df512cc3). Some families, including
[volumetrics](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/7a927e8e06c1d4e3e63bcc865893058b78ce38c3), already had structured implementations. These
ideas survived.

Scale exposed the weakness in the mesh path. The July [part recipe](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/blob/c25c82fd0eba76b145d8088c9470804af777cdb7/src/shader_toolchain/recipes/main_part.py)
expected exactly 1,812 shaders including 921 pixel shaders. It expanded
each decompiler result, repaired register lanes with regular expressions,
assigned names to temporaries and factored the text back together.
Two nearly identical passes could end up looking unrelated because FXC
had allocated different registers. A new combination of flags could
require another repair.

The [old workflow](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/blob/c25c82fd0eba76b145d8088c9470804af777cdb7/WORKFLOW.md) set a target of less than 5 kB per selector for
indirect lighting. Moving a block into a helper could meet that target
while leaving hundreds of separate implementations to maintain.

The separate [July 30 part experiment](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/061cb87857cfac8964f8dd462638e990f47b7131)
already extracted typed helpers. It still generated one wrapper per
key. The commit's `1003/1812` tracked work on those sources. Replaying
the recipe in an empty directory stopped at a missing transitive
include, `main_part_glass_surface_common.hlsl`, so we have no complete
binary score for that branch. The comparison below uses the last July
revision on the main branch.

### December 29 · Use differences between variants as evidence

We could already recover the entry point, stage and compile definitions
for each key. We used them to compare variants that differed by a single feature.

1. **Start at a visible result.** [Trace a component backwards](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/e2f4776069aa5abeda585b6b73d5007ae2bae23a)
   to its defining writes, texture reads and constants. Stop at a new
   definition of the same register. For a vertex, compare what leaves
   the stage using [stream output](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/095a47c244a8468aa8bb4d32a1dadbba616bdc2e).
2. **Compare neighboring variants.** Hold the pass fixed and vary a
   feature. Packed placement and an explicit transform both produce
   [a placement used by the rest of the vertex shader](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/442252e6e233e3466ae21c40064815c77b75b267).
   A missing texture sample in one variant tells us where to look for
   a feature boundary. Check the hypothesis against all the other uses.
3. **Give the shared work a type and a name.** Reuse [surface and G-buffer
   passes](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/a66b1a2173921ee80696a9c05ccb34e29ec517e3), [glass shading](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/0d6304f3e3d62edb7d7097058a5acd17dba5a326) and [lighting loops](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/eaec8e7c75cd6b3fc001d168cb6b2bfcea355ae4).
   Bind each to the actual layouts recovered for its stage. Exercise it
   with [material inputs and light lists](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/2ad6b9cc5cfc39d87af88051fc8c026403bcda88).
4. **Generate one variant from that source.** [Resolve the feature
   conditions](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/67559d817e8b60923f739cc714d86e957eedd3d9), then [retain what its entry point uses](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/5c67979091f2eece33dbcdb56c261ce9f54c8d14).
   Keep the complete layout of a referenced buffer. Compile both this
   small view and the shared code with the same definitions.

The [first shared part implementation](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/cccb2156b7dbaffee0a2f902acb86a2cfd84373c) eliminated register-based
bodies in one family. [Dropping the fixed count](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/0d5850839478f50a993c895734ec16c823ba7e15) made it
possible to test other releases. The second cache had ten additional part
vertices. We could [extend pose and occlusion handling](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/fd7ce015b770b8d40c10773c2bd2b2ed8625046d) and
run the same checks over 1,822 parts.

### A second test of the approach

The indirect passes showed why a matching interface was only one part of
the problem. Replaying July's code on the project cache changed resource
bindings on 87 of 375 lighting variants and 16 of 163 upscale variants.
The [August 1 repair](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/78fba7646777a8e1a453a1156feb7b189a721bcd) kept bindings alive with extra reads
behind a comparison to an extreme float. That restored the interface
in our replay. All 538 programs still differed from the original instructions.

In December we [removed those reads](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/065f39956c6be95e1ed6f0304e3c924a4d31bf23) and [wrote one `mainPS`
for each pass](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/eb48b0cda2c75428f792b3c80aa7cf0d91aa1e31). The code shares depth decoding, material response
and feature-specific algorithms. Now all 538 match. Follow
[depth from the lighting pass into the filter](READING-THE-SHADERS.md#follow-indirect-lighting-into-the-upscaler)
to see the boundary in the source.

| Shared source per family | Earlier bytes | December bytes | Includes specific to one key, earlier → December |
| --- | ---: | ---: | ---: |
| `main_part` | 22,681,563 | 160,750 | 0 → 0 |
| `indirect_light` | 1,343,469 | 77,331 | 375 → 0 |
| `indirect_cascade_upscale` | 661,208 | 40,290 | 163 → 0 |

Counts use the July 29 part recipe, the August 1 repaired indirect recipes
and the December 31 sources. We followed literal includes through all
branches and counted each HLSL file once per family, excluding metadata.
July's part variants lived inside a single dispatch file. Size measures
duplication here. It says little about GPU cost or how well a function
communicates its purpose.

## Was it just the compiler switches?

We ran a controlled comparison on the **same 1,812 keys** from the
[4,213-shader project cache](SEMANTIC-COVERAGE.md). July's original
coverage report used a different, 4,141-shader cache. Comparing the two
reports directly would mix a change of input with a change of method.

We replayed the old recipes against the same mechanical (`3Dmigoto`)
input and original DXBC. Each recipe expanded its own source. Then the
same Windows compiler (`d3dcompiler_47.dll`, 10.0.26100.10248) compiled
each expansion twice. The current checker compared the entire shader
program chunk, including declarations and literals, and required the
same runtime interface. A compile failure counts against the total.

| `main_part` source | FXC settings | Failed to compile | Changed interface | Different program with same interface | Matching program | Of those, identical DXBC |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| July 29 | July | 0 | 251 | 1,447 | **114** | 0 |
| July 29 | Release | 114 | 230 | 1,354 | **114** | 10 |
| Dec 29, first shared | July | 0 | 0 | 1,727 | **85** | 0 |
| Dec 29, first shared | Release | 0 | 0 | 1,727 | **85** | 10 |
| Dec 31 | July | 0 | 0 | 29 | **1,783** | 0 |
| Dec 31 | Release | 0 | 0 | 0 | **1,812** | 1,812 |

* **July** used `/Ges`. Its historical assembly check counted just
  10 matches on the first row. The 251 interface differences are input
  layout differences caught by today's stricter physical signature check.
* **Release** uses [flags recovered from the bytecode](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/f2499013f9c695bcc0fc5ab4faef5170e91a20a4),
  `/Ges /WX /O3` or `/Ges /WX /Od` for `VS_SKIP_OPTIMIZATION` vertices.
  Warnings became errors on 114 July vertices. These are different keys
  from the 114 matching programs.
* **The first shared version had 29 fewer matches overall.** It had
  16 more vertex matches and 45 fewer pixel matches while fixing the interfaces.
  We could now reason about one small implementation and change it for
  a whole family.
* **With July's flags, the match count rose from 114 to 1,783.** The 29 remaining
  differences on that final source were exactly the vertices marked to
  skip optimization. Restoring the flags closed that gap and reproduced
  container metadata as well.

The comparison isolates compiler settings from the source as a whole.
It cannot assign a number to each refactor. Different instructions can
also compute the same result. We did not prove equivalence for all the
historical mismatches.

## December 30–31 · Let the binary tell us what to fix

A test image can look correct with the wrong interpolation mode.
[Comparing program bytes](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/c1eab19c00d84937237a5c8901fcd010ea030a30) exposed nine pixel shaders that
needed centroid interpolation. For constant buffers, several partial
[declaration orders](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/7f10cf71ef61821ba8c3d8fb1d5c6d5c2282fc8f) let us infer an order that worked for
all the variants. A [packing probe](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/6eb72ecd34fda3c745d1e478eb74f61ef26574d6) let us remove explicit
offsets when FXC still produced the same layout.

When the bytes differed, [symbolic comparison](TRANSLATION-VALIDATION.md)
helped distinguish different temporary registers from a change that
could affect a pixel. There were limits. A [glass test](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/5353a336cf9e2e7a92a22630a1f0db028d8b168b) on
Microsoft's software renderer showed that swapping two operands of
`max` could flip the sign of a zero. We [restored the operand order](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/118ee188ea4c25c02e064739392eba38c164c63b)
in the shader and kept the [counterexample](GPU-TESTING.md#a-counterexample-on-a-game-shader).

The [incremental checker](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/7044eca052c3f7f6af713e0ccc33cf2f3bb0b604) arrived after the shared part rewrite.
It helped us try source changes on a few keys, revisit failures and then
check a whole family. The [DXBC diff](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/24d88b47fd2d6470a1a9f989ad391f1e12ab692e) and [source mapping](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/184a4f99e08ecdd6e862bd5435bbdedbaf16fe42)
helped pinpoint which expression caused an instruction change.

By December 31, [160 programs in each cache](SEMANTIC-COVERAGE.md#the-last-160-differences)
still needed symbolic proofs. Four edits to shared HLSL closed all 160.

Take the dissolve effect in `03E1ED1BD34697B5`. The material texture
supplies gloss, glow and specular intensity in that order. We had put
gloss and specular next to each other in [`MaterialResponse`](../src/shader_toolchain/recipes/assets/material_surface.hlsl).
This looked natural, but it changed which register components FXC kept
alive across the dissolve test. We put the fields back in sample order.
We also simplified [the scale calculation](../src/shader_toolchain/recipes/assets/material_lighting.hlsl).

```hlsl
// Earlier reconstruction
response.scale = dot(material.specular.xx, material.gloss.xx);

// Current reconstruction
response.scale = (material.specular * material.gloss) * 2.0;
```

Together these two changes [fixed 104 variants at once](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/1818c26bbbb98165c08b7ced4d8e60b55363a830).
The earlier version already had an ordered symbolic proof. The new
source makes the factor of two explicit and reproduces the game's
instructions.

The final checks went beyond the shader program. We [unpacked every
rebuilt slot](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/81f9cf5395e41373d19e971888d84d2937058b08) and [reproduced the compressed file](https://github.com/TechnologicNick/scrap-mechanic-shader-toolchain/commit/871ef4107bbcc94ab59a4ca454034be0e5fd82e4).

## Repeat the comparison

With an unedited reconstruction, run the current source under both
compiler settings. This works with either reference cache and with the
[quick start](../README.md#read-your-own-cache).

```powershell
uv run python scripts/compare-main-part-history.py output current
```

For the historical rows you need the project cache, a full Git history
and [the native decompilers](../WORKFLOW.md#optional-native-tools).
The July recipe reads the mechanical shader bodies. Set `$projectCache`
to the project file identified in the [coverage report](SEMANTIC-COVERAGE.md).

```powershell
uv run sm-shaders reconstruct $projectCache build\comparison
uv run python scripts/compare-main-part-history.py build\comparison july --csv build\july.csv
uv run python scripts/compare-main-part-history.py build\comparison shared --csv build\shared.csv
uv run python scripts/compare-main-part-history.py build\comparison current --csv build\current.csv
```

The [experiment](../scripts/compare-main-part-history.py) extracts the
pinned `c25c82f` and `cccb215` recipes into a temporary directory, runs
one snapshot per invocation and checks the expanded source fingerprints.
The December 31 row used the source at `3cd213e`. `current` always uses
your reconstructed tree. Save the CSV files for per-key comparisons.

For a new family, start with a pair of variants and one observable output.
Find the smallest change in the definitions that explains the difference,
write it once in the shared code, and test the hypothesis on every key.
The [architecture guide](ARCHITECTURE.md) shows where those checks run.
