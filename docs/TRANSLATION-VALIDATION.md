# Can we prove the lift preserves the shader?

For a given key we have two programs, the one the game shipped and the
one Microsoft’s HLSL compiler (FXC) emits from the reconstruction.
**Translation validation** checks that specific pair. This avoids
having to trust every decision made while lifting the shader.

[Both tested caches](SEMANTIC-COVERAGE.md) match at the program level
for every shader. That settles the instruction comparison directly.
When an edit changes instructions, we can ask a second question.
**Can the two programs disagree on any observable result under the
same inputs and execution rules?** A symbolic proof rules that out
under its stated assumptions. [Device tests](GPU-TESTING.md) help us
challenge those assumptions.

## Try it on one shader

After [reconstruction](../README.md#read-your-own-cache), compile the
painted pixel shader, keep the evidence and replay it from disk.

```powershell
uv run sm-shaders prove output --selector 9DDDCDCF5761B059 --ordered-only `
  --evidence build\paint-proof --proof-tree
uv run sm-shaders replay build\paint-proof --corpus output
```

Look for `dxbc-exact` on the project cache or `program-exact` on the
installed release. Both imply identical instructions. For an inspection
in the browser, see [the DXBC diff](SHADER-LIBRARY.md#find-a-shader-and-compare-its-instructions).

`prove` always expands and compiles the chosen HLSL, even if its fingerprint
matches the original manifest. It never substitutes a retained shader for a
failed compilation. `--shared` selects files from an unpacked shared archive.
`--library` selects an exported standalone tree. Both operate only on the
variants present there. Use `--require-all` to require every key.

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

## Choose the check that answers your question

| Question | Command or option |
| --- | --- |
| Did the instructions or interface change? | [`check --program-exact`](ITERATION.md#working-on-a-shader) can reuse previous results for identical inputs. |
| Can I regenerate the game file? | [`build --byte-exact`](../WORKFLOW.md#rebuild-the-cache) checks fresh programs, unpacked DXBC and the complete compressed file. |
| Can different instructions be equivalent? | `prove --ordered-only` permits symbolic proofs with no arithmetic swap assumptions. `build --ordered-only` and `export --viewer --ordered-only` enforce this for their outputs. |
| Which floating-point assumptions are needed? | `prove` allows explicit equations. `--fp32` checks arithmetic lemmas for one reference policy. [Inspect or disable individual assumptions](SHADER-LIBRARY.md#how-to-read-an-instruction-change). |
| Did both forms of the HLSL compile identically? | [`export --viewer --verify-shared`](SHADER-LIBRARY.md#create-a-library) checks the direct shared form against the specialized file. |
| Do hardware and software tests agree as well? | [`check --release`](ITERATION.md#device-checks-and-releases) adds both devices, a second solver and the portable checker. |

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

## Replay a comparison

`report.json` in the evidence directory (or `proofs.json` in a library)
records each descriptor, flags, source and binary digests, result and
applicable solver details. Each evidence subdirectory holds `input.hlsl`,
`original.dxbc`, `rebuilt.dxbc` and `result.json`. Symbolic cases add
`query.smt2` and optional `z3.proof`. Exact matches need no solver. A
`--report` file alone is a summary with per-shader results. Keep the
evidence directory or library to replay it.

`replay` accepts an evidence directory, a library, a single evidence subdirectory, or a
downloaded viewer JSON bundle. It checks hashes, recompiles the captured
input, regenerates the formula and solves it again. It never runs supplied
SMT commands or JavaScript. `--corpus` binds the original to a local manifest.
Use `prove` to test **current source edits**. A saved bundle alone is a
reproducible claim and supplies no independent provenance.

In a [verified library](SHADER-LIBRARY.md#create-a-library) the browser
checks the displayed lines, expands the includes and matches the saved
input hashes. **Evidence → Shared HLSL** offers the shared input and a
separate replay bundle. Native replay compiles both forms in a verified
library automatically. To compare a different shared tree, pass
`--shared` with the directory containing the module files.

```powershell
uv run sm-shaders replay build\library --corpus output --require-all `
  --shared output\semantic --report build\paired.json
```

Replay first proves the standalone input. It then compiles the corresponding
shared entry point directly through FXC with the recovered definitions and
the includes from the supplied directory. Each result must have the same
SHA-256 as the raw compiler output that was just verified, before any operand
permutations. The report's `shared` table records both the shared compiler
input and output hashes. This also covers a differently formatted tree or
refactored headers that still produce exactly the same bytes. If FXC produces
a different program, run `prove --shared` on that tree for its own proof.

## Reproduce the complete cache check

Use the [exact build](../WORKFLOW.md#rebuild-the-cache) of `$cache` at
`build\exact.sbc`. The following commands compile the specialized forms
separately and check the job table, resource IDs, descriptors, bundle
indices and bytes unpacked from both files. They use a second solver
for symbolic cases. `--require-all` prevents an incomplete selection.

```powershell
uv run --extra cvc5 sm-shaders prove output --require-all --ordered-only --cvc5 `
  --original-cache $cache --rebuilt-cache build\exact.sbc `
  --evidence build\proofs --proof-tree --timeout-ms 12000 -j 8
uv run --extra cvc5 sm-shaders replay build\proofs --corpus output --require-all --cvc5 `
  --original-cache $cache --rebuilt-cache build\exact.sbc `
  --report build\proof-replay.json --timeout-ms 12000 -j 8
```

[Inspect the actual packed bytes](SHADER-LIBRARY.md#inspect-the-actual-packed-bytes)
to see the differences that can arise during compression. For intentional
changes, `build --recompile-all` can supply an ordinary FXC build.
A separate `--restored-cache` can be checked against evidence with
[operand restoration](#restoring-operand-order).

## Scope of a symbolic proof

The trusted boundary includes Microsoft's shader reflection and compiler
toolchain, our DXBC decoder, symbolic execution and obligation generation,
the selected instruction assumptions and the proof solvers. Both solvers
receive the same formula. Neither can detect a mistake common to that
formula. The method assumes valid SM5 programs, defined accesses and the
same external pipeline state. It makes no claim about undefined behavior,
unrelated compiler versions, game integration or rendered frames.

Read the rest of this guide to audit the method. SSA means *static
single assignment*. Each write gets a distinct name. An *obligation*
is an equality the checker has to establish. SMT (satisfiability modulo
theories) is the logic we use to search for a violation.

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
`symmetry_instances` counts these equations by operation. A listed rule
describes hypotheses used in the generated query. The set need not be minimal. We try to avoid them,
especially `min` and `max`. When both shaders compute a term in both
operand orders, the [SMT encoder](../src/shader_toolchain/proof/smt.py)
can try dropping the repeated swaps. A solver still has to prove the
result with the smaller set. Earlier queries can replay when their exact
bytes and assumptions regenerate and the stronger proof succeeds.

The [offline checker](SHADER-LIBRARY.md#how-the-portable-proof-check-works) restores a disabled swap by replacing its declaration and two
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

```powershell
uv run --extra cvc5 sm-shaders prove-fp32 --cvc5 --proof-tree --evidence build\laws
```

Our [hardware and WARP measurements](GPU-TESTING.md) include a glass
shader on which exchanging the two inputs to `max` changed a result bit.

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

The two reference caches reproduce the original programs without edits.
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
`node src/shader_toolchain/reader/check-library.js --restored build/ordered-library`
for the same checks on an export made with `--restore-order`. Python replay recompiles the source
and rederives the plan without trusting a supplied list of edits.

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
