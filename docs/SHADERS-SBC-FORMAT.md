# Inside `shaders.sbc`

The release cache contains two levels of compression. A raw LZ4 block
wraps the lookup tables and a Microsoft shader bundle (`BSCD`). Unpacking
that bundle gives one DirectX bytecode container (`DXBC`) per slot.

To find the program for a compile job, look up its `shader_index`, read
that shader's `bundle_index` and request **that slot** from the bundle.
Several jobs can point to the same shader. Preserve both indices, even
when they happen to be equal.

## Extract the tables and instructions

From a [configured checkout](../README.md#read-your-own-cache), use the
[parser](../src/shader_toolchain/sbc.py) on your cache. The first command
only prints a summary. For the second, pick an empty destination because
the low-level extractor writes files directly.

```powershell
uv run python -m shader_toolchain.sbc $cache
uv run python -m shader_toolchain.sbc $cache --output build\extracted --extract-dxbc --disassemble
```

The output contains `summary.json`, `metadata.json`, `shader-bundle.bscd`
and one file per shader in `dxbc\` and `assembly\`. Individual shader
extraction and Microsoft disassembly use `d3dcompiler_47.dll` on Windows.
For the readable HLSL, use [reconstruction](ARCHITECTURE.md).

## Loader evidence

We recovered the layout by inspecting the Scrap Mechanic 1.0.0.867 and
1.0.1.869 executables in Binary Ninja and extracting the 1.0.1 cache.
The first build contains these functions.

| Function in 1.0.0.867 | Role |
| --- | --- |
| `GenericCache.cpp::sub_140da6b70` | Checks the envelope and decompresses the raw LZ4 block. |
| `DX11ShaderCompiler.cpp::sub_140daf0f0` | Reads shader metadata and calls `D3DDecompressShaders` at `0x140daf649`. |
| `ByteStream.h::sub_140dae040` | Writes the same fields and calls `D3DCompressShaders` at `0x140dae7be`. |

In 1.0.1.869 the reader at `0x140daf440` has the same structure and
calls `D3DDecompressShaders` at `0x140daf999`. Both builds expect shader
cache version 1 and reference the release path from `sub_140222580`.

## On-disk structure

All integers are little-endian. Sizes and counts are trusted only after bounds
checking by the extractor.

### GenericCache envelope

| Offset | Type | Meaning |
| --- | --- | --- |
| `0x00` | `u32` | GenericCache version (`1` in these builds) |
| `0x04` | `u32` | custom-data size (`4` in these builds) |
| `0x08` | `u32` | LZ4-compressed payload size |
| `0x0c` | `u32` | uncompressed payload size |
| `0x10` | `u32` | shader-cache version (`1` in these builds) |
| `0x14` | bytes | raw LZ4 block without frame or size prefix |

### Uncompressed shader payload

| Order | Type | Meaning |
| --- | --- | --- |
| 1 | `u16` | number of unique compiled shaders, `N` |
| 2 | `u64[N]` | shader identity/hash keys |
| 3 | `u32` | number of compile jobs, `J` |
| 4 | `J * {u64, u16}` | job hash and shader index |
| 5 | `u16` | number of opaque 128-bit resource IDs, `R` |
| 6 | `byte[R][16]` | resource IDs |
| 7 | `u64` | size of the following Microsoft bundle |
| 8 | bytes | `BSCD` bundle produced by `D3DCompressShaders` |
| 9 | `u16[N]` | each shader's index in the Microsoft bundle |
| 10 | `u8[N]` | stage (`1` vertex, `2` pixel, `4` compute) |
| 11 | `u16[N]` | count of resource-ID references per shader |
| 12 | `u16[N]` | byte length of each compilation descriptor |
| 13 | repeated `N` times | `u16` resource-ID indices, then UTF-8 descriptor bytes |

The descriptor joins the module stem and entry point with a colon.
Two spaces separate that identity from the list of active definitions.
This example is one line in the file.

```text
main_character:commonPS  PIXEL_SHADER PS_ASG_TEX PS_NOR_TEX PS_PERM_CHARACTER_ICON TRANSFER_NORMAL TRANSFER_TANGENTS TRANSFER_UV0 TRANSFER_VIEW_POSITION
```

## What survives compilation?

The cache preserves the exact programs, signatures, resource references
and active compile definitions. Reflection supplies buffer fields,
offsets, types, texture dimensions, samplers and binding slots. A sampler
slot tells us where to look for state. We [inspected the renderer](GAME-SAMPLERS.md)
to determine its filtering and addressing.

The first cache contained `RDEF`, `ISGN` or `ISG1`, `OSGN` or `OSG1`,
`SHEX`, `STAT` and, for two shaders, `SFI0`. We found no `SDBG`,
`SPDB`, `ILDB` or other source or debug chunk. The original comments,
macro bodies, include structure, local names and discarded code cannot
be recovered from those bytes. The [lifting approach](HOW-WE-LIFTED-THE-SHADERS.md)
uses relationships between variants to reconstruct readable expressions.

## Cache contents by release

The [current coverage report](SEMANTIC-COVERAGE.md) describes the project
and installed reference releases. The older measurements below document the
first cache used to identify this layout. Counts vary between game builds.
The extractor reads counts from the file.

The analyzed cache has SHA-256
`d29a016093ec82099f34ebbff852d102d737c8efc0e28eec08bdfea1e205651f`.

| Item | Recovered value |
| --- | ---: |
| File size | 2,106,634 bytes |
| Uncompressed inner payload | 3,282,586 bytes |
| Unique DXBC shaders | 4,141 |
| Compile-job mappings | 6,862 |
| Vertex / pixel / compute shaders | 1,360 / 2,646 / 135 |
| Source module stems | 80 |
| Entry-point names | 14 |
| Unique define tokens | 363 |
| Opaque 128-bit resource IDs | 143 |
| Total decompressed DXBC size | 98,794,432 bytes |

Every one of the 4,141 DXBC blobs has a distinct SHA-256 digest. They use shader
model 5.0 (`vs_5_0`, `ps_5_0`, or `cs_5_0`). Across the Microsoft assembly
listings, reflection data exposes at least 63 constant-buffer names, 521
constant-buffer field names, 215 bound resource names, and 73 signature
semantics.

## Cache serialization

The [serializer](../src/shader_toolchain/build.py) retains the shader
and job keys, mappings, resource IDs, references, stages, descriptors
and bundle indices. The builder requires the indices to be a permutation
of the slots. It calls `D3DCompressShaders` in **bundle order**.

The Microsoft compressor can reverse the order of chunks in a DXBC
container. The builder unpacks its result and counts how many shaders
have the original sequence of chunk names. If any differ, it tries
a second compression of those unpacked programs. It keeps the second
bundle only if the count improves.

[Verification](../src/shader_toolchain/cache_artifacts.py) checks the
contents of each chunk independently of that ordering. Packing can add
empty legacy input and output signatures to compute shaders that already
have matching empty extended signatures. The verifier checks this
specific case. The [library](SHADER-LIBRARY.md#inspect-the-actual-packed-bytes)
shows those additions under **Packing changes**.

The outermost layer uses raw LZ4 at high compression level 9 without
an embedded size prefix. The envelope already records both lengths.
This reproduced the original compressed bytes of the two reference
releases with the pinned Python LZ4 version. For earlier toolchain
files the serializer retains the option of a single literal sequence
when that reproduces the recorded hash.

[`build --byte-exact`](../WORKFLOW.md#rebuild-the-cache) checks the
program chunk before packing. It then requires every unpacked DXBC to
match the original **including** signatures and chunk order, and the
compressed file to match the hash in the manifest. The ordinary edit
build can reuse unchanged bytecode. See the [validation report](SEMANTIC-COVERAGE.md)
for both reference caches.
