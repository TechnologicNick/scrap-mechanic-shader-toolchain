# Can we prove the lift preserves the shader?

For a specific cache key, we can validate the **actual program FXC produces**
against the **actual program in the cache**. This is *translation validation*.
Keep the HLSL clear. The compiler can rename temporaries, schedule independent
work differently, and replace branches with selects. We care whether the
resulting programs can be distinguished at their interface.

## Try it on one shader

Use the corpus belonging to the cache you want to test. These examples use
keys from the [project corpus](SEMANTIC-COVERAGE.md). Output paths must be new.

```powershell
# Painted part, pixel stage. Compare exact compiler bytes first.
uv run sm-shaders prove output --selector 9DDDCDCF5761B059

# Save compiler input and DXBC. A symbolic comparison also saves a Z3 refutation.
uv run --extra cvc5 sm-shaders prove output --selector 06C6FC798EB3F361 `
  --evidence build\material-proof --proof-tree --fp32 --cvc5

# Recompile and regenerate the proof from those inputs.
uv run --extra cvc5 sm-shaders replay build\material-proof --corpus output --cvc5

# Ask what we can establish without any arithmetic swap hypotheses.
uv run sm-shaders prove output --selector F58063BE2BA112C2 --ordered-only `
  --evidence build\slant-ordered
```

`prove` always expands and compiles the chosen HLSL, even if its fingerprint
matches the original manifest. It never substitutes a retained shader for a
failed compilation. `--shared` selects files from an unpacked shared archive.
`--library` selects an exported standalone tree. Both operate only on the
variants present there. Use `--require-all` for a coverage gate.

Recipe generation also checks the actual DXBC before publishing a module.
The manifest stores the result in `semantic_proof` and reports the older
structural comparison separately as `semantic_trace_matches`. The latter
can miss a floating-point operand swap, or reject an equivalent rearrangement
of mutually exclusive face tests. A structural mismatch requires an ordered
proof. Matching traces still require a successful bytecode check and any
operand assumptions appear in `symmetry_instances`. An unsupported instruction,
timeout or countermodel stops generation. The recipe cache binds this summary
to the input bytes, expanded source, compiler, checker and Z3 version.
Run `prove` to generate fresh evidence and `--cvc5` to check it independently.

| Result | What was established |
| --- | --- |
| `dxbc-exact` | Every byte including the container header, chunk order, program, signatures, reflection and statistics agrees. |
| `program-exact` | The complete binary `SHEX` or `SHDR` instruction stream including declarations and literals agrees. The runtime interface and feature flags agree. Other bytes can differ. |
| `proved` | The two different programs have equal observations for **every** input under the ordered instruction model below. |
| `conditional` | The same theorem requires the listed arithmetic operand symmetries. `--fp32` checks these under a specific binary32 policy. |
| `inconclusive` | An assignment violates a proof obligation in the abstract model. It can reflect an overly weak invariant or an operation no real device implements. |
| `unknown`, `unsupported`, `unconfirmed` | A solver could not decide, the validator could not model the program pair, or the requested second check failed. |
| `compile-error`, `interface-changed` | FXC rejected the source or the candidate changed the runtime contract. |

Exit status 0 includes conditional results. `--ordered-only` disables these
extra laws. Exit status 2 reports unresolved shader comparisons. Bad inputs,
incomplete required coverage and evidence mismatches fail the command.
The `chunks_exact` field separately compares named chunk contents independent
of packaging. Rounded Microsoft assembly text is useful for reading. A literal
can change by one bit with no visible change in decimal text.

### Require byte identity for publication

While editing, use `check main_part --program-exact` for fast feedback.
It requires the original program and interface on the selected variants.
The [incremental check](ITERATION.md#working-on-a-shader) can reuse
results and does not pack a cache.

`build --byte-exact` compiles every entry, checks the program bytes and
runtime interface, packs a new cache, extracts every shader and compares
the complete DXBC to its original. It also checks the compressed SBC
SHA-256 against the input manifest. No fallback or order restoration
is allowed. Both [reference releases](SEMANTIC-COVERAGE.md) pass this
check. Raw containers may differ in their chunk order and empty signatures.
The build report counts exact raw programs, raw containers and extracted
containers separately and records both file hashes.

### Require ordered proofs for publication

`build --ordered-only` recompiles every entry, refuses DXBC fallback and
interface changes, and checks the raw compiler bytes before packing. Inspect
`summary.ordered` and each shader's `validation` in the build report.
`export --viewer --ordered-only` applies the same condition to the selected
entries. Add `--verify-shared` to compile the shared tree as well and require
the same bytes. An open comparison stops publication. Use `prove` or
`check --preview` for diagnostics on a failing edit.

`check --release DIR --ordered-only` also requires the second solver, the
independent reader check and both D3D11 devices. These commands accept
different instruction streams when their ordered SSA proofs succeed.
Choose either `--ordered-only` or `--restore-order` for a run.

## Inspect a proof in the offline library

```powershell
uv run --extra cvc5 sm-shaders export output build\library --viewer --fp32 --cvc5 -j 8
Start-Process .\build\library\index.html
```

1. Use **Proof summary** or open `index.html#summary` to group results by module.
   Filter by stage or arithmetic rule, then click a count to see that set
   of shaders. **Open filtered view** gives you a bookmarkable link. A full
   module name matches exactly, so `#summary?q=main_part&stage=pixel` excludes
   `main_particles`. In a cache-bound export, open `#summary/packed` for
   extracted DXBC. **Code changes** describes symbolic comparisons when
   instructions differ. **Operand swaps** only
   becomes available if the library contains conditional proofs. There you
   can click the HLSL text to inspect a premise, or the variant count to
   list every example.
2. **DXBC diff** compares original and rebuilt programs for the active shader.
   **Compare** in the header holds a different HLSL variant for comparison.
   Try `#6499CBF6AC5FDE82/diff` for an identical indirect-light program or
   `#03E1ED1BD34697B5/diff` for glass with a dissolve test.
3. Switch between instructions, hex literals, token words, reflection and
   individual chunks or the complete binary. **F7** and **Shift+F7** move
   between changes. **Ctrl+F** searches folded lines too. Search `@282` for
   the instruction containing program DWORD 282. The offsets count 32-bit
   words from the shader program header.
4. For symbolic proofs, **SSA expressions** pairs definitions by expression.
   Click an `e…` operand to see its definition, the offset to see its instruction
   or ↗ to see the checks that depend on it. **Trace SSA** starts from an
   output, event, loop invariant or symmetry equation. The graphical alignment
   and expression IDs are navigation aids. The solver receives the complete
   ordered definitions in the SMT file. A program whose executable bytes
   already match needs no SSA trace. In the earlier `d914888` export, open
   `#06C6FC798EB3F361/diff`, click **Trace SSA**, choose
   `output SV_TARGET0.w` and follow the second operand of `max`. Both
   sides sample `tFrame` using `LinearMirrorMirror`.
   With **Link operands** on, click a value on either side to follow the
   matching operand through both definitions. A green source line shows
   where FXC located the rebuilt instruction. Matching uses the saved
   equations, including any explicit swap premises. Tracing a local check
   only links structurally identical ordered subexpressions, so disabling
   a rule cannot make a false match. Turn linking off to follow different
   paths on the two sides.
   For an inconclusive result, **Trace SSA → Model differences** opens
   a pair of unequal definitions from the countermodel. Highlighted
   values differ at the same operand position. Click **Show failing
   obligation** to see the original comparison, or a DWORD to jump to
   its instruction. **Link to difference** points to
   `#<selector>/diff/model/<obligation number>` in the same library.
   Obligation numbers in links start at one.
5. Click **Evidence → Check proof locally**. Click an obligation to trace
   the operations on both sides. For exact results, **Compare bytes locally**
   reads the actual DXBC chunk directories.
6. On a conditional proof, turn off arithmetic rules to see which checks
   remain open. **None** restores every operand to its ordered definition.
   To test just one equation, open an FP premise in **Trace SSA** and
   choose **Check without** followed by its SSA name. All other equations,
   including swaps of the same kind, stay enabled. Toggle the named swap
   to see which obligations close. **Selected SMT-LIB** downloads this
   experiment for a fresh solver run. The **SMT-LIB** link in the footer
   always downloads the original evidence.
7. Click the result for the compiler input, original and rebuilt bytes, JSON
   record, applicable SMT-LIB queries and a **Replay bundle**. The browser
   reads compressed local files on demand. A current browser supporting
   `DecompressionStream` works directly from disk.

### Understand register changes

The following examples use the **earlier export from revision
`d914888`**. Open **Proof summary → Code changes** or `#summary/layout`
in that viewer. Each row counts raw FXC programs that differ from the
original and have an ordered SSA proof. The counts split those proofs
into disjoint groups. [All four differences now compile away](SEMANTIC-COVERAGE.md#the-last-160-differences).
For the current library use `/diff` to see the identical instructions.

* **Temporary lanes** shows where FXC used a different component of the
  same register. Try `#03E1ED1BD34697B5/diff/layout` and follow the texture
  sample through the alpha test. The annotation under each instruction
  pairs changed reads and writes in order. A register can hold different
  values later in the shader. The pairing applies at that instruction.
* **Independent move** identifies one identical `mov` that crossed
  independent instructions. At `#150263A38D6A98F1/diff/layout`, FXC
  writes `o6.z` six instructions later. Neither the source nor destination
  is overwritten in between, and nothing reads the destination early.
* **Self-copy** identifies a single extra `mov` from a temporary component
  to itself. **Show writer** locates the instruction that set the value.
  The checker requires a direct, unmodified read and write, the same
  bytes for every other instruction, and only the expected changes to
  the program length and the two statistics counters.
* **Mask cases** shows short instruction sequences that select the same
  values in different ways. Open `#F58063BE2BA112C2/diff/layout/cases`
  or choose **Show cases**. The first block forwards a product through
  a temporary. In the second, `main_slant` tests the face index against
  2 and 3. The original applies a mask and then selects a value. FXC
  combines two masks and applies the result after selection. Each table
  row gives the output words computed by both programs, even for the
  impossible case in which both tests succeed. Click **Test** to see
  the comparison or **FXC** to inspect the rebuilt block.
* **Other proofs** opens the ordinary diff for changes outside these
  patterns. The SSA trace still shows how each output was computed.

In each register view **Evidence → Register changes** downloads the
program offsets, inspected values and binary hashes. A link ending in
`/diff/layout/rebuilt/118` reopens a specific instruction.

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

### Find bindings by name

Open `#02B6320EEE89A166/diff/names` or choose **Named
operands** in the DXBC diff. Search for `cb_laser.fFresnelIntensity`. The
annotation under the multiply identifies `cb0[2].x` on both sides. Searching
for `tLaserMask` finds the resource declaration and sample. This laser
shader already matches the game instructions. To see names in a symbolic
comparison, follow the `tFrame` example above.

The [name reader](../src/shader_toolchain/reader/names.js) reads each
shader's signatures and SM5.0 reflection records independently. It combines
the [reflected member offsets](https://learn.microsoft.com/en-us/windows/win32/api/d3d11shader/ns-d3d11shader-d3d11_shader_type_desc)
with [HLSL constant-buffer packing](https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/dx-graphics-hlsl-packing-rules)
to resolve arrays, nested structs, matrix rows or columns and fields sharing
a register. Indices start at zero. Dynamic addresses keep the buffer name.
An annotation lists slots mentioned by the printed swizzle. A destination
mask may make some of those lanes irrelevant. Only the instruction words
decide whether the instruction changed.

### Follow instructions back to HLSL

Click an **L** number on the rebuilt side of the diff or in **Trace SSA**.
The **Source** panel shows the HLSL, the register assignments that FXC
reported and arrows to step through instructions attributed to the same
line. Click the filename to open that location in the exported source.
In an HLSL tab, select a line number and **DXBC** for the reverse lookup.
In **Find → HLSL lines**, search for an expression, variable or `L832`.
Use `0:L832` to restrict the search to the first file. For example, open
`#6499CBF6AC5FDE82/diff/source/0/832`. **Shared** links only appear for
identical lines unique in both the standalone files and active shared code.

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
These annotations concern the recompiled shader only. They neither recover
the original author's line numbers nor enter the solver or checker.

The swap table counts the scalar equations in conditional queries. It
groups the same operation on identical trimmed line text within a module,
across vector lanes, unrolled iterations and variants. A single instruction
can contribute several equations. Counts per operation are checked against
the proof records. Premises at an original instruction, a join or a rebuilt
instruction without a location stay separate. This ranking helps find
shared code worth investigating. The counts do not measure error or GPU cost.

### Verify an export without FXC

The [portable checker](../src/shader_toolchain/reader/check.js) has no
dependencies. The browser checks the selected snapshot. To check a library
or a downloaded replay bundle with a recent Node.js, run these commands
from a trusted copy of the toolchain.

```powershell
node src/shader_toolchain/reader/check-library.js build/library
node src/shader_toolchain/reader/check-library.js 6499CBF6AC5FDE82-evidence.json
node src/shader_toolchain/reader/check-library.js --ordered-only build/library
node src/shader_toolchain/reader/check-library.js --restored --corpus output `
  --require-all --shared output/semantic build/library
```

The export also includes the checker scripts in `_reader`. The command reads the
library payloads as data, checks the shader descriptors and re-expands the
on-disk HLSL and quoted includes. It compares each standalone source line
shown by the reader to those files. A lone bundle has only the captured input.

Use `--corpus DIR` to compare each original to a separate local extraction.
The checker reads the manifest, matches the descriptor and compiler policy,
then verifies the actual DXBC and its hash. `--require-all` rejects a subset.
This only needs the reference manifest and its `dxbc/` directory. Add
`--shared DIR` for a library to check the shared source lines and include links
against the unpacked tree. This last check establishes what the reader shows.
Direct compilation of that tree requires FXC.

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
   compute signatures discussed below. Some metadata changes require native
   reflection and can only be checked with `replay`.
2. **Does the formula prove equivalence?** The checker parses the complete
   restricted grammar, checks sorts, requires every operand to be defined
   and admits only the explicit arithmetic equations described below.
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
source or discharge the FP32 laws. Use `replay` below for fresh compilation,
translation and SMT checks.

## What the proof checks

For each supported program pair we construct a counterexample query. Think of
`x` as every input bit and every arbitrary environment response. Let `I` be
the proposed relationship between loop headers, `H` the arithmetic hypotheses
and `G` the collection of equations for output, effect and induction checks.
We ask whether there exists a valuation of `x`, the loop variables and the
opaque operations satisfying the definitions, `I`, `H` and **any violation**
of `G`. The free constants and function symbols in SMT-LIB express this search.
An unsatisfiable result rules out all such valuations simultaneously. No set
of sample inputs is involved.

### 1. Bind the input and decode the two programs

The verifier checks original bytes against the manifest and compiles the
expanded HLSL with its recovered entry point, stage and flags. It checks
reflection, physical register and component mappings, constant-buffer layouts,
resource slots and dimensions, thread-group size, feature flags and pixel
interpolation declarations. The last check matters even if two pixel shaders
compute identical expressions from their incoming registers.

[DXBC parsing](../src/shader_toolchain/dxbc.py) validates chunk and instruction
boundaries. The [token decoder](../src/shader_toolchain/proof/tokens.py)
consumes DWORDs directly, including exact literal bits, immediate constants,
operand extensions and resource dimensions. It follows Microsoft's
[tokenized program format](https://github.com/microsoft/DirectXShaderCompiler/blob/main/include/dxc/Support/d3d12TokenizedProgramFormat.hpp).
Unsupported instructions, unknown chunks in a nonidentical pair and differing
external declarations on the symbolic path stop validation.

### 2. Symbolically execute both sides

The [register machine](../src/shader_toolchain/proof/machine.py) builds two
scalar static single assignment (SSA) graphs. A write creates a definition per
destination component. All reads of a multi-result instruction see the old
state. Swizzles, masks, simultaneous writes, array indices, source modifiers,
precision and saturation all participate. Both sides start with the same
inputs and separate arbitrary values for uninitialized lanes.

* Integer operations with exact encodings use 32-bit bit-vectors. Predicates
  produced by comparisons have values `0` and `0xffffffff`. A nonzero word
  tested by `movc` need not be a mask. Floating equality and inequality use
  a common symmetric equality predicate and its complement. Ordered `ge`
  and `lt` may both be false on NaNs.
* For bit fields the first query asks whether the result holds for every
  common interpretation of `ubfe`, `ibfe` and `bfi`. If that query admits a
  countermodel or times out, the checker retries with the exact 32-bit rules from
  [Direct3D 11.3, section 22.11](https://microsoft.github.io/DirectX-Specs/d3d/archive/D3D11_3_FunctionalSpec.htm).
  Widths and offsets use their low five bits. Extraction clips at bit 31
  and sign-extends only for `ibfe`. A zero width extracts zero or leaves
  the insertion target intact. For example, extracting eight bits at offset
  24 always agrees with an unsigned right shift by 24. A refined record
  sets `exact_bitfields`, and the offline checker rebuilds those operations
  independently from the DXBC.
* Arithmetic, conversions, sampling and other pure operations without an
  exact reduction use **uninterpreted functions**. The two sides can apply
  the same arbitrary deterministic function to the same ordered arguments.
  This includes the actual function if it meets this contract. A changed
  input can yield an unrelated answer. We do not assume distributivity,
  reassociation, approximate equality, or that `mad` equals `add(mul(…))`.
* Read-only resources are fixed for the invocation. The symbol and arguments
  distinguish the resource, sampler, access mode, lanes, coordinates,
  offsets, mip and other applicable operands. A [texture load](https://learn.microsoft.com/en-us/windows/win32/direct3dhlsl/ld--sm4---asm-)
  uses `w` for the mip even for a 2D texture.

### 3. Require matching observations

The [control-flow evaluator](../src/shader_toolchain/proof/control.py)
follows both arms of conditionals and merges values with selects. Active masks
encode early exits. We compare every written output lane and return coverage,
and record discard decisions even though helper invocations may continue.

* Shared and UAV reads, stores, atomics and synchronization must have the
  same ordered event trace. Compare kind, resource, mask, guard and active
  arguments including addresses and values. Equal reads can receive the
  same arbitrary reply at that point. Each later read gets a fresh reply.
  This proves matching interaction under a coupled environment. It does
  not prove a shader race-free.
* Implicit-LOD samples and derivatives are quad operations. We match sites
  and require equal active arguments and masks per invocation, allowing
  identical responses for the corresponding quad. A pure operation can
  move across a provably quad-uniform branch. In that case the input check
  applies when both execute and an unmatched result stays arbitrary.
  A dependency check rejects cyclic proposed reply pairings.

### 4. Prove loops by induction

A structured loop has a cut at its header. Each potentially written lane,
including writes in nested branches, gets a fresh header variable (`phi`).
[Partition refinement](../src/shader_toolchain/proof/relation.py) proposes
equalities between those variables, or between a variable and its preheader
value. Optimistic value numbers can be wrong without deciding a single proof.

FXC can move an integer offset across a loop boundary. The volumetric
cone list uses words 8 through 15, with light IDs starting at zero. One
compilation can subtract 256 from the word's base before entering the bit
loop, while another subtracts it from each ID. To find the accumulator
invariant the matcher groups additions modulo 2³² and keeps each repeated
term. It limits expansion to 32 operands to avoid exponential growth on
repeated doubling. The solver still checks the original instruction order
in both programs. The offline checker independently normalizes the integer
sums. Neither rule reassociates floating-point operations.

* **Base** proves the proposed relation on initial values. They precede this
  loop's header, so these checks cannot assume their own conclusions.
* **Step** assumes the relation on an arbitrary visit and proves it again
  for the back edge, including continued paths.
* **Control and observations** must agree on loop entry, breaks, continues,
  repetition, effects and the values used after exit.

These obligations cover every finite iteration count and agreement on
whether to take another step. They do not prove termination. Loops must
correspond structurally. A differently unrolled implementation may be
equivalent and still fail this check. Returns and discards inside loops are
examples of unsupported transfers.

### 5. Separate ordered proofs from arithmetic hypotheses

Consider two SSA expressions `mul(x,y)` and `mul(y,x)`. An uninterpreted
function is allowed to distinguish them. The conditional query preserves
the definition in DXBC order and adds a local equation. For example,

```smt2
(declare-const v24 W)
(assert (= v24 (f_mul v9 v8))) ; symmetry of mul at v24, oriented by v12
(assert (= v24 (f_mul v8 v9))) ; definition
```

Removing the symmetry line leaves an ordinary ordered definition. For `mad`
only the factors can swap. For dot products only whole vectors can swap,
keeping corresponding lanes paired. A [separate check](../src/shader_toolchain/proof/premises.py)
inspects the serialized equations, checks the permutation of each argument
and requires their removal to recover the ordered query byte for byte.
`symmetry_instances` counts these equations by operation. A listed rule describes hypotheses used
in the generated query. The set need not be minimal. We try to avoid them,
especially `min` and `max`. When both shaders compute a term in both
operand orders, the [SMT encoder](../src/shader_toolchain/proof/smt.py)
can try dropping the repeated swaps. A solver still has to prove the
result with the smaller set. Earlier queries can replay when their exact
bytes and assumptions regenerate and the stronger proof succeeds.

The browser restores a disabled swap by replacing its declaration and two
equations with a single ordered `define-fun`. This is the same form that
the native encoder emits when it omits that premise. Run a downloaded
selection with `z3 file.smt2` or `cvc5 file.smt2`. An UNSAT result discharges
the whole shader with those fewer hypotheses. A SAT result shows why that
weaker model permits disagreement. The observer can still agree on a real
device whose arithmetic has properties missing from the model.

`--fp32` proves a separate set of [arithmetic lemmas](../src/shader_toolchain/proof/fp32.py)
over **all** binary32 inputs including both zeros, subnormals, infinities and
NaNs. The reference policy uses nearest-even rounding, sign-preserving
flush-to-zero for arithmetic inputs and outputs, and one arithmetic NaN
encoding (`0x7fc00000`). Min/max choose a number over a NaN and resolve a
mixed-zero tie to −0 and +0 respectively. A shared fused or split multiply-add
is allowed at each step. Dots accumulate in component order. SMT floating-point
structural equality distinguishes the two zeros. NaN encoding is explicit.

The five primitive queries cover `add`, `mul`, `fma`, `min` and `max`.
Four composition queries instantiate universal multiplication and FMA facts
to establish `mad` and `dp2/3/4`. The profile only discharges the named
symmetries. Other opaque instructions still follow the shared deterministic
model. Minimum-precision variants of these laws require separate justification.
The summary keeps `conditional` visible and lists uncovered premises.

The [Direct3D 11.3 floating-point rules](https://microsoft.github.io/DirectX-Specs/d3d/archive/D3D11_3_FunctionalSpec.htm)
permit implementation variation, including signed-zero tie handling in
min/max. NaN payloads, contraction choices or different treatment of a
particular instruction by a driver can matter. A conditional result cannot
guarantee bit equality on every conforming device.

### Test the assumptions on real devices

```powershell
.\scripts\build-gpu-harness.ps1
uv run --extra cvc5 sm-shaders probe-fp32 --device both --cvc5 --evidence build\float-probes
```

This small [device experiment](../src/shader_toolchain/fp_probe.py) isolates
a single operand swap in two compute programs. It decodes the compiled
operands, since FXC can reverse them, checks that the pair differs only in
that swap, and proves the corresponding conditional theorem. Each program
echoes its input words and writes the result bits to a `uint4` buffer.
The harness checks all echoes, reads the result words back and repeats
differences with the same resources. The generated folder contains HLSL,
DXBC, SMT-LIB, JSON and the raw captures. `probe-fp32` returns success when
the measurements complete, including when a device violates a hypothesis.

The 18 inputs include both zeros, signed subnormal extremes, the smallest
normal magnitudes, ±1, the largest finite magnitudes, both infinities and
four NaN encodings. Each binary operation covers 324 ordered pairs. MAD
covers 5,832 triples and swaps only the factors. One run with the Windows
D3D11 harness gave the following counts of *different output words*.

| Operation | Cases | RTX 5090 | WARP | Differences observed on WARP |
| --- | ---: | ---: | ---: | --- |
| add | 324 | 0 | 12 | NaN bits |
| mul | 324 | 0 | 12 | NaN bits |
| mad | 5,832 | 0 | 216 | NaN bits |
| min | 324 | 0 | 62 | 18 zero signs, 32 subnormal vs zero, 12 NaN encodings |
| max | 324 | 0 | 62 | 18 zero signs, 32 subnormal vs zero, 12 NaN encodings |

For example, the WARP `min` with DXBC operands `0x80000000` and `0x00000000`
returned +0 and the reverse order returned −0. This rules out universal bit
symmetry on that device. The result is consistent with the
[Direct3D 11.3 rules on min/max and denormals](https://microsoft.github.io/DirectX-Specs/d3d/archive/D3D11_3_FunctionalSpec.htm).
The experiment leaves open whether a particular shader can reach such
inputs and propagate a difference to an output. A clean run on hardware
only covers the tested instructions and inputs. It does not strengthen a
proof. For differential tests of actual shaders, `gpu-fuzz --bitwise --prove`
checks both the saved program pair and its readback words.

Add `--probe-fp32 both` to `export --viewer` to include these observations
in the library. **Proof summary → Device probes** shows every measured result
word. Select a grid cell or set x, y and the MAD addend by hand. A conditional
variant's **Evidence** panel also lists the measured operations it uses. The
separate `fp32-probes.zip` holds all the probes. Generating the viewer without
this option needs no D3D11 device.

### A counterexample on a game shader

The game's `main_part` / `EC21452B378AE81B` pixel shader uses
`max(frame.a, alpha)` for the alpha of two render targets. An earlier
lift (commit `06d2807`) put the opacity first in the compiled code at
program DWORD 5589. Reversing the arguments in HLSL alone left all 327
transparent glass binaries unchanged. FXC chooses the order as part of
optimization.

Recovering the order in which the shader prepares the view, lighting and
glass response fixed this in `3cd8942`. Both alpha outputs now use the
game's operand order in all 327 variants. For `EC21452B378AE81B` the
entire raw FXC binary matches the project bytecode, including its headers.

The [glass probe](../src/shader_toolchain/glass_probe.py) runs the game
shader against itself, raw FXC, a copy of FXC with **only this max**
reversed, and the ordered program on the same 8×8 draw. The diagnostic
pair must decode identically except for those two operands. For the
corrected HLSL the edit deliberately reintroduces the earlier error.
Only the separate comparison between FXC and the edited copy uses
`control.smt2`. The unmodified shader keeps its own validation result.
For older captures the edit repairs the observed difference.

The fixture sets both face transparency constants in `CB_GLASS` to −1.
That makes some saturated opacities +0. The base mip of `tFrame` has the
same alpha word at every texel. We test the usual linear mirror sampler at
s11, then use a point mirror sampler so a signed zero can survive sampling.
The [Direct3D floating-point rules](https://microsoft.github.io/DirectX-Specs/d3d/archive/D3D11_3_FunctionalSpec.htm)
allow implementation-dependent handling of these inputs.

On WARP the point samples with alpha `0x80000000` and `0x80000001`
each produced **eight different words** in the earlier raw FXC binary.
The game returned +0 and the earlier lift returned −0 at pixels (7,5),
(7,6), (6,7) and (7,7) in the W channels of both targets. Changing
only that last `max` eliminated the differences. Fully restored DXBC
also matched.
The other three alpha inputs (+0, the smallest positive subnormal and
0.5), the linear sampler runs and the RTX 5090 runs all matched.
This refutes bitwise equivalence of the earlier pair across all sampler
states on that device. The inputs are synthetic. The test makes no
claim about visible errors in the game.

We traced the [sampler setup in two executables](GAME-SAMPLERS.md).
Both bind trilinear mirror sampling to `s11` during initialization.
The six texture filtering settings select the sampler at `s3`.

```powershell
.\scripts\build-gpu-harness.ps1
.\scripts\get-dxbc-writer.ps1
uv run --extra cvc5 sm-shaders probe-glass output --cvc5 --evidence build\glass
uv run --extra cvc5 sm-shaders replay build\glass\proof --corpus output --cvc5
```

`glass.json` includes the bytecode hashes and both 8×8 alpha planes.
Each draw also saves the actual constant and texture inputs, the two full
RGBA32F render targets and the runner's verdict. Captures are target-major,
then row-major, with little-endian 32-bit words. The probe checks every
word and requires a stable repeat of each difference. The command exits
2 for differences on the ordered program. Raw and diagnostic differences are
measurements, so their presence alone does not fail this test.

For an offline demonstration add `--probe-glass both` to an
`export --viewer --ordered-only` or an `export --viewer --restore-order`.
The export follows both alpha outputs
through SSA copies to the same `max` with the frame sample first in the
game and the saturated opacity second. It needs at least one such shader.
In both caches this selects ten shaders across
`main_part`, `main_asset` and `main_character`. The probe reflects the
slot of `CB_GLASS`. For example, the character shaders use `b1` because
`b0` holds `CB_COLOR`. Use `probe-glass --selector 11CD0E4DA8818F6E`
with the corpus argument to run one of these directly.

Open `#EC21452B378AE81B/diff/glass` or **Proof summary → Glass alpha**.
Choose a variant, sampler, input alpha and target, then select a pixel.
**Compare game to** changes which program the grid highlights. Switch
between **Raw FXC** and **Deliberate swap** to see the effect on WARP.
**Open max** jumps to the actual FXC instruction. **Trace swap** only
appears when the swap belongs to the original comparison. The exporter
checks each program and its proof queries against the captured draw.
The download follows the selected variant. `glass-probe.zip` holds the
default example and `glass-probe-<ID>.zip` holds each additional one.
The `checks/` directory in each ZIP includes three solver queries and
their results. Expand the explanation above the sampler controls to
inspect the selected shader's obligations.

Before the fix, a control experiment repeated both filters and the two negative alpha
inputs on **all 327 transparent glass shaders** in each cache. On WARP,
the 160 differing words in each cache came from these same ten shaders.
All 317 other shaders matched. Both sets matched on the RTX 5090. The
flags, inputs and readback words agreed across caches, although the two
original cache files arrange their DXBC chunks differently. These are
counts for 1,308 draws per device per cache, separate from the standard
randomized checks.

After the fix, all 327 shaders matched the original in both caches with
both filters and the two negative inputs. The ten frame-first probes also
matched for all five input words. The deliberately reversed copies
reproduced all 160 differences per cache on WARP. Each comparison covers
both render targets and all four channels at all 64 pixels.

We repeated the two negative inputs on all 327 shaders with the recovered
startup samplers and all six texture quality settings. That adds 3,924
draws per device per cache. The original and rebuilt results matched at
every setting. The [sampler guide](GAME-SAMPLERS.md) describes the exact
states and how they were identified.

#### Verify the displayed captures without a GPU

Use the [capture checker](../src/shader_toolchain/probe_replay.py) on
the whole viewer to check every displayed variant. It also accepts
one probe ZIP or the original capture directory. The glass check
requires FXC and the DXBC writer. No D3D11 draw or dispatch takes place.

```powershell
uv run --extra cvc5 sm-shaders check-probes build\library --corpus output --cvc5 --evidence build\probe-checks
uv run --extra cvc5 sm-shaders check-probes build\library\glass-probe.zip --cvc5
uv run --extra cvc5 sm-shaders check-probes build\library\fp32-probes.zip --cvc5
```

The checker recompiles the sources, regenerates the swap plan and proof
queries, and verifies the isolated program. It reconstructs the device
tables from all the captured words and compares them with the viewer.
`--corpus` also checks the game bytecode, descriptor and shared HLSL
against the local corpus. This establishes consistency of the saved
measurements. The captures themselves cannot authenticate which driver
produced them. As with `probe-glass`, the command exits 2 if the fully
restored shader differs in a capture.

The [glass analysis](../src/shader_toolchain/proof/glass.py) removes
the symmetry equation for the final alpha `max` from a freshly generated
query and retains the instruction definition. In the deliberate swap
test this is the only symmetry equation. Earlier evidence for this
shader compared the game and raw FXC under 19 additional equations.
For the deliberate swap on `EC21452B378AE81B`, Z3 and cvc5 give
the following results.

| Saved query | Result | Meaning |
|---|---|---|
| `other-goals.smt2` | UNSAT | The other 112 obligations hold. Both programs also agree on the sampled frame alpha and saturated opacity entering the last `max`. |
| `signed-zero.smt2` | UNSAT | Given frame alpha −0, opacity +0 and a second-operand tie for these two input orders, FXC must produce +0 and the edited copy must produce −0 on both alpha lanes. |
| `witness.smt2` | SAT | One concrete assignment to every input and opaque function satisfies the remaining equations and violates the original output comparison. All 114 obligations are present. |

The last check rules out a vacuous implication from contradictory
assumptions. Its abstract operators deliberately use simple total
functions. The WARP experiment separately demonstrates a real device
difference. The signed-zero hypotheses play no part in validating
the shader used to build the cache.

### 6. Check and reproduce the refutations

[Z3](../src/shader_toolchain/proof/solver.py) checks the quantifier-free
bit-vector and uninterpreted-function query (`QF_UFBV`) with proof generation
enabled. A success requires an unsatisfiable result and a refutation ending in
false. `--proof-tree` serializes that term for inspection. Z3 generating a
proof is different from independently checking every inference.

With `--cvc5` a [second solver](../src/shader_toolchain/proof/crosscheck.py)
parses the generated SMT-LIB. Its internal proof checker runs in strict mode
for the shader and composition queries. We reject trust placeholders and
require a refutation. For the five `QF_FPBV` primitive lemmas cvc5 independently
solves the formula. Its FP rewrite support can use trusted steps, so those
entries report `solver_result: unsat` and `checked: false`. See the
[cvc5 proof interfaces](https://cvc5.github.io/blog/2024/04/15/interfaces-for-understanding-cvc5.html)
and [solver options](https://cvc5.github.io/docs/cvc5-1.5.0/options.html).

On long conditional shaders the proof checker can spend most of its time
substituting equalities. We let cvc5 treat a fresh constant and its first
equality as a nullary definition. The separate ordered equation stays in the
query. Two cvc5 parsers read the saved form and the proposed one. Both
produce lists of assertions including the defining equalities. We require
identical symbols, sorts and assertion trees in order, renaming only the
parser's internal symbol IDs. A changed operand, missing equation or extra
assumption fails this check. The report records the number of such bindings
as `cross_check.verified_bindings`. The final refutation must discharge only
assumptions present in the input. The saved SMT-LIB remains unchanged, so
each swap premise can still be removed on its own.

### 7. Check a counterexample

For a failed check, a SAT model pinpoints an obligation in the abstraction.
Use `prove --evidence DIR --proof-tree --cvc5` on an edited shader to save
the assignment in `witness.smt2`. This file fixes every input, environment
response and opaque operation. It retains all the assertions of `query.smt2`,
including any arithmetic hypotheses. This lets a second solver check the
specific failure even when many different counterexamples exist.

The [witness exporter](../src/shader_toolchain/proof/witness.py) evaluates
each function call in Z3's model. Calls with equal arguments must give the
same result. It builds a decision tree that returns those results for all
observed tuples. The remaining tuples can take arbitrary values because the
query has no quantifiers. Z3 checks the complete assignment before export.
If the general solver times out, the tool can also try simple total functions
and check the same assertions. Failure to find a witness never establishes
equivalence.

For a saved counterexample, look for `witness_cross_check.solver_result`
equal to `sat`. The `checked` field concerns refutations and stays false here.
The comparison remains `inconclusive` and the command exits with status 2.
This result cannot pass a release check. The `replay` command accepts only
successful equivalence claims. Interface changes and unsupported comparisons
stop before the solver and have no witness.

For up to eight failed obligations, `countermodel.differences` follows a
pair of unequal SSA words back toward their inputs. Each step uses the
values of the saved SMT definitions under the same assignment. When both
selects take the same arm, the trace follows only that arm. When several
operands differ, the trace follows the first. The resulting pair is one
debugging lead. Other differences may also contribute.

The report includes the two operations, operand words, result words and,
where available, the first DXBC instruction that produced each value.
The positions are DWORD offsets within the program chunk. For instance,
moving a minus sign from a ray direction to its sampling radius can produce
different ordered `mad` inputs. These values come from the abstract model
and may be impossible on an actual device. The diagnostic only runs after
the solver has rejected the equivalence claim.

## Restoring operand order

There are two distinct claims. The default result always describes a direct
FXC compilation. For a conditional program, `--restore-order` also asks whether
FXC's instructions can be emitted in the operand order used by the game. The
second result needs no floating-point swap hypothesis. It still assumes common
deterministic instruction semantics, including the same interpretation of
identical ordered arithmetic operations. A driver could choose different
contractions or precision based on surrounding instructions.

The optional backend requires [vkd3d-shader](https://gitlab.winehq.org/wine/vkd3d)
1.7 or later for its public `vkd3d_shader_serialize_dxbc` API. On x64 Windows,
`scripts/get-dxbc-writer.ps1` downloads pinned [Fedora MinGW binaries](https://packages.fedoraproject.org/pkgs/vkd3d/mingw64-vkd3d/fedora-44.html)
and their runtime dependencies. It verifies both the archive and DLL hashes
and keeps them under `build/vkd3d`. Alternatively, set `SM_VKD3D_SHADER` to
the path of an existing compatible library. The browser and Node checker
read saved bytes without this dependency.

```powershell
.\scripts\get-dxbc-writer.ps1
uv run --extra cvc5 sm-shaders prove output --selector 02B6320EEE89A166 `
  --restore-order --proof-tree --evidence build\part-check --cvc5
uv run --extra cvc5 sm-shaders replay build\part-check --corpus output --cvc5
uv run sm-shaders gpu-fuzz output --shader main_part `
  --selector SM_SHADER_02B6320EEE89A166 --restore-order --bitwise
```

The compiler pass has three steps.

1. [Propose permutations](../src/shader_toolchain/proof/order.py) from a
   separate symbolic execution. Keep each physical occurrence of arithmetic
   distinct, even if common subexpressions have the same value. Group live
   lanes by opcode and source value numbers. Where the original uses both
   orders, try pairing equal-sized groups in instruction order. This can
   guess wrong. The proposal contributes no proof premise.
2. [Emit the candidate](../src/shader_toolchain/operand_order.py) using only
   the FXC binary and ascending pairs of **FXC program DWORD offset** and
   **destination mask** (bits 1, 2, 4 and 8 for x, y, z and w). A whole
   exchange moves the two encoded sources including modifiers and addressing.
   The addend of `mad` stays in place. A partial exchange can interleave
   swizzles of one register. Otherwise two disjoint writes must preserve the
   old values read by the second instruction. Reject cyclic dependencies.
   The writer updates the program length and the two relevant `STAT` counters
   for splits. It cannot copy game instructions, literals, signatures or
   reflection. Unchanged programs retain the freshly compiled bytes.
3. Decode the serialized candidate again and run the complete checker against
   the original, with arithmetic swap hypotheses disabled. If a conditional
   shader cannot be restored and proved, the command fails. A cache build
   with this flag recompiles all shaders, requires ABI preservation, and
   disallows fallback. The build uses Z3. Request `--cvc5` on `prove`,
   `replay` or `export --viewer` for the independent second solver.

The top-level status, assumptions, SMT query and `rebuilt.dxbc` still refer
to raw FXC. A changed variant has a nested `restored` record with a separate
binary hash, proof result and `operand_order` plan. A saved evidence directory
contains the extra binary and any proof files in a `restored/` subdirectory.
The `summary.restored` totals include all unchanged shaders once. The count of
reordered instructions can differ from the number of scalar hypotheses.
One exchange can affect four lanes, and one expression can occur repeatedly.

**Proof summary → Restored order** is available when an export includes
changed programs or an ordered cache. In the current builds both cache
outputs are identical. For a changed program **Evidence** lists the FXC
and reordered instructions and links to each location. **Replay bundle**
includes both outputs. A local check on the
restored result verifies the original FXC proof, the exact token edits,
unchanged chunks, the recorded splits and the new proof. Run
`node src/shader_toolchain/reader/check-library.js --restored build/library`
for the same checks across the export. Python replay recompiles the source
and rederives the plan without trusting a supplied list of edits.

## Reproduce the complete cache check

Use the same original cache used to reconstruct `output`. The optional
`--original-cache` and `--rebuilt-cache` checks include the job and resource
tables, shader descriptors, bundle indices, original program bytes and the
actual contents after BSCD compression. A fresh build with `--byte-exact`
also checks every unpacked DXBC and the final SBC file against the original.
Use `--recompile-all` to investigate deliberately changed bytes instead.

```powershell
uv run sm-shaders build output build\compiled.sbc --byte-exact --jobs 8
uv run --extra cvc5 sm-shaders prove output --require-all --cvc5 --fp32 `
  --original-cache $original --rebuilt-cache build\compiled.sbc `
  --timeout-ms 12000 -j 8 --evidence build\proofs
uv run --extra cvc5 sm-shaders replay build\library --corpus output `
  --original-cache $original --rebuilt-cache build\compiled.sbc --require-all `
  --cvc5 --fp32 -j 8 --report build\replayed.json
uv run --extra cvc5 sm-shaders prove-fp32 --cvc5 --proof-tree --evidence build\laws
```

To check both builds in one run, also build the ordered cache.

```powershell
uv run sm-shaders build output build\ordered.sbc --restore-order --jobs 8
uv run --extra cvc5 sm-shaders prove output --restore-order --cvc5 --require-all `
  --original-cache $original --rebuilt-cache build\compiled.sbc `
  --restored-cache build\ordered.sbc --report build\both.json -j 8
```

`--restored-cache` also works with `replay` on evidence containing both
outputs. Passing a restored cache as `--rebuilt-cache` will fail if the
packed program disagrees with ordinary FXC output.

### Inspect the actual packed bytes

Pass the same caches to the viewer export to include the decompressed
shaders. This command checks the entire job table, each original shader
and both rebuilt outputs before publishing the library.

```powershell
uv run --extra cvc5 sm-shaders export output build\cache-view --viewer --verify-shared `
  --cvc5 --fp32 --restore-order --require-all --original-cache $original `
  --rebuilt-cache build\compiled.sbc --restored-cache build\ordered.sbc -j 8
node src/shader_toolchain/reader/check-library.js build/cache-view --byte-exact --corpus output --require-all
node src/shader_toolchain/reader/check-library.js build/cache-view --restored
```

In **Proof summary** or **DXBC diff**, **Packed FXC** and **Packed ordered**
compare the extracted shader to the game. Choose **DXBC bytes** for the
full file or a particular chunk. **Packing changes** instead compares the
program before and after compression. Try
`#6572AB2328561F6E/diff/restored/packed/packing` and select `ISGN` or
`SHEX`. The two sides have different signatures and identical instructions.
**Evidence** shows the chunk order and fingerprints. **Packed** downloads
the selected DXBC, including the actual container header.

For an offline check, use a trusted copy of `check-library.js`.
`--byte-exact` requires raw FXC program identity and a packed FXC capture
whose complete bytes match the original. It rejects missing captures,
symbolic comparisons and the `--restored` option. Add `--corpus DIR` and
`--require-all` to check every original DXBC against an independent extraction.
The portable checker reads the captured shaders. Use `build --byte-exact`
to verify fresh compilation and the complete compressed file.

The browser and Node independently check that every supplied chunk survived
unchanged. They compare the extracted bytes to the original and allow only
the empty signature additions described below. Compiler output and extracted
bytes share the same proof since the program and interface are preserved.
The portable checks cover captured blobs. Use `replay` with the original and
rebuilt SBCs to independently verify the job table and extract those bytes
again. A capture from a different bundle slot or a substituted shader fails
the comparison. A cache hash in a downloaded file alone cannot prove its
origin.

`report.json` in the evidence directory (or `proofs.json` in a library)
records each descriptor, flags, source and binary digests, result and
applicable solver details. Each evidence subdirectory holds `input.hlsl`,
`original.dxbc`, `rebuilt.dxbc` and `result.json`. Symbolic cases add
`query.smt2` and optional `z3.proof`. Exact matches need no solver. A
`--report` file alone is a summary with per-shader results. Keep the
evidence directory or library to replay it.

`replay` accepts either directory, a single evidence subdirectory, or a
downloaded viewer JSON bundle. It checks hashes, recompiles the captured
input, regenerates the formula and solves it again. It never runs supplied
SMT commands or JavaScript. `--corpus` binds the original to a local manifest.
Use `prove` to test **current source edits**. A saved bundle alone is a
reproducible claim and supplies no independent provenance.

### Prove the shared entry points

With `export --viewer --verify-shared`, each shared module and all of its
headers are copied to `shared/` inside the library. FXC compiles both forms
of each shader. The export only succeeds when every standalone result has
a successful proof or exact match and each direct shared compilation produces
the same binary. Native replay automatically checks the embedded tree.

Open **Evidence → Shared HLSL**. The browser expands the displayed lines
with the recovered definitions and checks the exact input hash before
offering **Shared FXC input** and **Shared replay bundle**. Replay the
download the same way as the regular bundle. It compiles the full shared
entry point without the standalone specialization pass. The local browser
check re-expands both visible forms and checks the saved input hashes.
Only native replay invokes FXC.

To apply a viewer proof to a separate copy of the readable shared sources,
unpack the HLSL ZIP and add `--shared` to native replay.

```powershell
uv run --extra cvc5 sm-shaders replay build/library --corpus output `
  --shared build/unpacked/shared --require-all --cvc5 --report build/paired.json
```

Replay first proves the standalone input. It then compiles the corresponding
shared entry point directly through FXC with the recovered definitions and
the includes from the supplied directory. Each result must have the same
SHA-256 as the raw compiler output that was just verified, before any operand
permutations. The report's `shared` table records both the shared compiler
input and output hashes. This also covers a differently formatted tree or
refactored headers that still produce exactly the same bytes. If FXC produces
a different program, run `prove --shared` on that tree for its own proof.

The trusted boundary includes Microsoft's shader reflection and compiler
toolchain, our DXBC decoder, symbolic execution and obligation generation,
the selected instruction assumptions and the proof solvers. Both solvers
receive the same formula. Neither can detect a mistake common to that
formula. The method assumes valid SM5 programs, defined accesses and the
same external pipeline state. It makes no claim about undefined behavior,
unrelated compiler versions, game integration or rendered frames.

## Research behind the design

* [Tristan and Leroy, *A Simple, Verified Validator for Software Pipelining*](https://xavierleroy.org/publi/validation-softpipe.pdf)
  use symbolic evaluation and induction to validate the results of a
  transformation. We use this idea for a pair of shader binaries.
* [Rideau and Leroy, *Validating Register Allocation and Spilling*](https://xavierleroy.org/publi/validation-regalloc.pdf)
  relate values across different storage locations. Register identity is a
  poor measure of whether an HLSL lift is right.
* [Alpern, Wegman and Zadeck, *Detecting Equality of Variables in Programs*](https://rsim.cs.illinois.edu/arch/qual_papers/compilers/alpern88.pdf)
  motivate optimistic congruence classes refined around cycles. Here they
  supply candidates whose base and step still require proof.
* [Alive2](https://users.cs.utah.edu/~regehr/alive2-pldi21.pdf) illustrates
  translation validation with SMT and the limits of bounded loop reasoning.
  Our narrower loop matcher trades coverage for induction on aligned loops.
* [Alive-FP](https://people.cs.rutgers.edu/~santosh.nagarakatte/papers/alive-fp-sas16.pdf)
  illustrates why floating-point rewrite conditions deserve their own
  proof obligations.
* [Scalable Validation of Binary Lifters](https://cwfletcher.github.io/content/research/2020.pldi.lifters.paper.pdf)
  addresses the semantic gap between machine code and lifted representations.
  We compare both sides at the DXBC level, after specialization and FXC.
* [GraphicsFuzz](https://www.doc.ic.ac.uk/~afd/papers/2017/OOPSLA.pdf)
  explores bugs in shader compilation through metamorphic testing. Device
  runs and deliberate mutations remain useful independent checks of our
  implementation and modeling assumptions.
