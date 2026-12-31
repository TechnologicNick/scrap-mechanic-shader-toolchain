# The offline shader library

A library puts the HLSL, the original DirectX bytecode (DXBC), the
recompiled program and the comparison in one place. Open its `index.html`
in a browser with `DecompressionStream` support. The page loads files
from the export directory as you navigate. Keep the directory together.

## Create a library

After [reconstruction](../README.md#read-your-own-cache), use a fresh
destination outside `output`. The following command checks all modules.
Add `-m main_part` or `--stage pixel` to export a subset. For one
shader, the [quick start](../README.md#read-your-own-cache) uses
`check --preview`.

```powershell
uv run sm-shaders export output build\library --viewer --verify-shared --ordered-only -j 8
Invoke-Item .\build\library\index.html
```

`--verify-shared` compiles the readable shared tree and each specialized
file separately. Both must produce identical DXBC. `--ordered-only`
also requires that comparing FXC's output with the game needs no
floating-point operand swaps. See [proof results](TRANSLATION-VALIDATION.md#try-it-on-one-shader)
for what the labels mean.

A viewer export **contains game bytecode**. Use
[`archive`](../WORKFLOW.md#package-the-source) for an HLSL-only ZIP.

## Find a shader and compare its instructions

Paste `9DDDCDCF5761B059` into the search box. Choose the painted pixel
shader. **HLSL** has the functions for this variant. **Shared** has the
family, including branches that compile away here. **Bindings** lists
the resources. Use **Compare** in the header to hold another variant
beside this one.

**DXBC diff** compares one variant's original and recompiled instructions.
Click an **L** number on the rebuilt side to open the corresponding HLSL.
In the source view select a line number and **DXBC** to go the other way.
Try the `return lerp` in `MaterialAlbedo`.

![Two instructions in the DXBC diff mapped back to the paint blend in MaterialAlbedo](images/paint-blend.png)

Use **F7** and **Shift+F7** to step between changes. **Ctrl+F** includes
folded lines. Search for `@282` to find the instruction containing word
282, counting 32-bit words from the shader program header. Switch to
hex literals to catch differences hidden by decimal rounding.

Append a fragment to `index.html` to return to a specific example.

| Fragment | What to look for |
| --- | --- |
| `#summary` | Group checks by module. Select a count to see the keys. |
| `#summary?q=main_part&stage=pixel` | Only pixel variants of `main_part`. A full module name is an exact match. |
| `#9DDDCDCF5761B059/diff/source/0/87` | The two instructions for the paint blend in the reference export. |
| `#02B6320EEE89A166/diff/names` | In **Named operands**, search for `cb_laser.fFresnelIntensity` at `cb0[2].x` or a sample of `tLaserMask`. |
| `#03E1ED1BD34697B5/diff` | Glass with a dissolve test. |
| `#summary/packed` | Results after packing, when the export includes cache files. |

These examples use the [project cache](SEMANTIC-COVERAGE.md). Line
numbers can change with the source. **Open filtered view** gives you a
link to the current selection.

## Keep a standings page

```powershell
uv run sm-shaders standings build\standings --library Project build\library
Invoke-Item .\build\standings\index.html
```

To follow a second export, give the creation command another
`--library Installed build\installed-library` argument. Each path must
contain a viewer. The index reads the catalogs each time you open it.
Reload after replacing a library at the same path. This shows saved
results without recomputing them. Links are relative when the folders
share a drive. Keep their relative positions when moving the collection.

Bookmark `index.html#view=packed` for extracted DXBC or
`index.html#q=main_part&stage=pixel` for a specific selection on the
standings page. Select a count, then a shader ID to open that comparison.

## Inspect the actual packed bytes

To include packing results, start with the [exact build](../WORKFLOW.md#rebuild-the-cache)
of the cache at `$cache`. Export to a new directory. This step checks
the job table, descriptors, resource IDs, bundle indices and extracted
bytes for all keys.

```powershell
uv run sm-shaders export output build\cache-view --viewer --verify-shared `
  --ordered-only --require-all --original-cache $cache --rebuilt-cache build\exact.sbc -j 8
Invoke-Item .\build\cache-view\index.html
```

**Packed FXC** compares the extracted shader with the game.
**Packing changes** compares FXC output before and after packing.
Try `#6572AB2328561F6E/diff/packed/packing`. The packer adds empty
input and output signatures to this compute shader. The instructions
in `SHEX` stay identical. **Evidence** shows the chunk order and hashes.
**Packed** downloads the selected DXBC including its header.

For an export that also uses the optional [operand writer](TRANSLATION-VALIDATION.md#restoring-operand-order),
use `--restore-order` in place of `--ordered-only` and supply
`--restored-cache` with its own rebuilt file. **Packed ordered** shows
that result separately.

## Verify an export without FXC

**Evidence → Compare bytes locally** reads the actual DXBC chunk
directories. **Check proof locally** checks a symbolic comparison. The
browser checks the selected snapshot. To check a whole export, run
[the portable checker](../src/shader_toolchain/reader/check-library.js)
with Node.js from a trusted checkout. It needs no npm packages.

```powershell
node src/shader_toolchain/reader/check-library.js build/library --ordered-only
node src/shader_toolchain/reader/check-library.js build/cache-view `
  --byte-exact --corpus output --require-all --shared output/semantic
```

* `--corpus` binds each key, descriptor, compiler policy and original
  DXBC to a separate local extraction. `--require-all` rejects a subset.
* `--shared` compares the displayed shared files and include links to
  your local tree. The checker also re-expands the standalone HLSL and
  compares it with the saved compiler input.
* `--byte-exact` requires matching FXC program bytes and a packed
  capture whose entire DXBC matches the original. It rejects missing
  captures, symbolic comparisons and `--restored`. It checks the saved
  bytes. Use `build --byte-exact` to verify a new compressed file.
* A downloaded **Replay bundle** can replace the directory argument
  for a single shader. The bundle contains just the captured evidence.
  It cannot establish where those bytes came from by itself.

For a fresh compilation on Windows, [replay the evidence](TRANSLATION-VALIDATION.md#replay-a-comparison).
The shared and specialized inputs of a verified export are both checked.
To bind the packed bytes to actual cache files again, supply the matching
`--original-cache` and `--rebuilt-cache`.

## How to read an instruction change

The [reference builds](SEMANTIC-COVERAGE.md) need only byte checks.
An edit can produce different instructions that compute the same result.
When a library contains symbolic comparisons, **Proof summary → Code
changes** groups the differences. **Trace SSA** follows each definition
of a register component as a separate value.

* Start at an output, memory event, loop invariant or equation. Click an
  `e…` operand to see its definition, the offset for its instruction, or
  ↗ for the checks that depend on it. **Link operands** follows matching
  definitions on both sides. Turn linking off to explore different paths.
* **Model differences** opens two unequal definitions from a solver
  countermodel. **Show failing obligation** opens the original comparison.
  **Link to difference** creates a link ending in `/diff/model/` and
  the one-based obligation number.
* For conditional proofs, **Operand swaps** groups the assumptions by
  operation and source line. Choose **None** to restore the ordered
  definitions, or **Check without** to disable just one equation.
  **Selected SMT-LIB** downloads that experiment. The footer's **SMT-LIB**
  link always preserves the original query.

The [validation guide](TRANSLATION-VALIDATION.md#what-the-proof-checks)
explains the model. The annotations below help explain a verdict. They
cannot change it.

### Understand register changes

[Four historical differences](SEMANTIC-COVERAGE.md#the-last-160-differences)
illustrate what the **Register changes** view can identify. Use these
categories when a new edit changes the instructions.

| Category | Example |
| --- | --- |
| Temporary lanes | In `main_part`, FXC kept the material sample in different components across a dissolve test. Pairings apply at one instruction because later writes can reuse a register. |
| Independent move | In `main_particles`, a write to `o6.z` crossed six independent instructions. Neither operand changed and no intervening instruction read the destination. |
| Self-copy | An unoptimized vertex shader copied a component to itself. **Show writer** locates the instruction that set it. |
| Mask cases | In `main_slant`, one program combined two face masks before applying them. **Show cases** compares the results even if both masks were true. |

**Evidence → Register changes** downloads the program offsets, inspected
values and hashes. The ordinary diff is available for all other changes.

The [exporter](../src/shader_toolchain/proof/layout.py) checks temporary
components forward, starting with no initialized pairs. At each instruction
it checks the reads, drops pairs overwritten on either side, and adds the
new pairs. It intersects incoming pairs at joins and loop headers. The
[offline reader](../src/shader_toolchain/reader/layout.js) works backward
from each use through every reachable predecessor. Both require the same
operations, operand modifiers, bindings and externally visible components.
The approach draws on [Rideau and Leroy's register allocation validator](https://xavierleroy.org/publi/validation-regalloc.pdf).

For mask cases, the exporter finds live components by propagating reads
backward to a fixed point. The reader follows each changed destination
forward to its next use or overwrite on every path. Both include relative
addresses and compare every output write that survives the block. Each
`ieq` result is either zero or all ones. The two checkers independently
enumerate those possibilities, keeping the other inputs arbitrary and
preserving the order of every multiplication. They also check the
declarations, temporary counts and changes to the `STAT` chunk.
These checks explain an existing proof. They cannot change its verdict.

### Where the names and source lines come from

The [name reader](../src/shader_toolchain/reader/names.js) reads each
shader's signatures and SM5.0 reflection records independently. It combines
the [reflected member offsets](https://learn.microsoft.com/en-us/windows/win32/api/d3d11shader/ns-d3d11shader-d3d11_shader_type_desc)
with [HLSL constant-buffer packing](https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/dx-graphics-hlsl-packing-rules)
to resolve arrays, nested structs, matrix rows or columns and fields sharing
a register. Indices start at zero. Dynamic addresses keep the buffer name.
An annotation lists slots mentioned by the printed swizzle. A destination
mask may make some of those lanes irrelevant. Only the instruction words
decide whether the instruction changed.

In **Find → HLSL lines**, search for a variable, `L87` or `0:L87`
to restrict the search to the first file. **Shared** links appear only
for identical lines unique in both the standalone files and the active
shared source.

The [source mapper](../src/shader_toolchain/source_map.py) uses a second
FXC compile with debug information and
[disassembly offsets](https://learn.microsoft.com/en-us/windows/win32/api/d3dcompiler/nf-d3dcompiler-d3ddisassemble).
It checks the release program version and every instruction word in order,
allowing extra debug breakpoint NOPs. It matches the expanded compiler
input to the exported files in include order. A mismatch suppresses the
map. **Evidence → FXC lines** downloads the file list and program DWORD
offsets with one-based line numbers. No debug binaries or local debug
paths are included.

The optimizer can fuse several operations into one instruction and
attribute it to a caller. Missing locations are normal for eliminated code.
The locations describe the recompiled shader. The original source line
numbers are lost. These annotations play no role in the proof.

### How the portable proof check works

The portable checker verifies the fingerprints and performs two separate checks.

1. **Is this the right formula?** The JavaScript [decoder](../src/shader_toolchain/reader/binary.js)
   reads the token stream and output signature directly from each binary.
   A [second interpreter](../src/shader_toolchain/reader/execute.js) builds
   structured blocks, keeps a separate symbolic register state on each branch
   and reconstructs the observations. The [translation check](../src/shader_toolchain/reader/lift.js)
   matches both sides of every obligation to the saved formula **with every
   arithmetic swap removed**. It uses suggestions about loop variables and
   quad responses only after checking their obligations, including induction
   and causal order. It rejects missing and extra goals. Replacing a shader
   and updating all the hashes still fails if the old proof describes
   different behavior. The local interface test is conservative. It requires
   identical signature, reflection and feature chunks, apart from the empty
   compute signatures discussed above. Some metadata changes require native
   reflection and can only be checked with `replay`.
2. **Does the formula prove equivalence?** The checker parses the complete
   restricted grammar, checks sorts, requires every operand to be defined
   and admits only the explicit arithmetic equations in the [model](TRANSLATION-VALIDATION.md#what-the-proof-checks).
   An unrecognized command stops the check. It tries to prove the resulting
   equalities, using only the enabled equations.

The key idea is [congruence](https://www.cs.upc.edu/~roberto/papers/IC06.pdf).
Equal terms receive a common ID. Applying the same operation to the same
ordered input IDs gives equal results. Simple word and Boolean identities
also account for branches. For example, `if p then x else (if p then y else z)`
equals `if p then x else z`. In `SlantUv`, FXC groups two side faces under
one guard. The checker rewrites `(p || q) ? (p ? a : b) : c` to
`p ? a : (q ? b : c)`. Where both faces use the same value it combines
the guards. These rules preserve priority even for overlapping predicates
and cover every face index, including the default case.
[Tests](../tests/test_reader_proofs.py) prove
the rewrite identities with Z3 on arbitrary words and include negative cases.
When every goal has identical IDs on both sides, the disjunction of
inequalities must be false. An open goal means this limited procedure
could not finish. It supplies no counterexample.

The portable checker independently interprets the binaries under the same
SM5 model. Both interpreters can still share a misunderstanding of the
specification. The browser does not check solver proof trees, recompile the
source or discharge the FP32 laws. Use `replay` for fresh compilation,
translation and SMT checks.
