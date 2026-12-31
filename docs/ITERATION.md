# Faster shader iteration

Run `sm-shaders check` in a checkout with a reconstructed corpus in `output`.
Use `--corpus DIR` to select a different corpus. Each check reads the selected
original DXBC files and verifies their manifest hashes. It never writes to the
corpus or game.

## Working on a shader

```powershell
uv run sm-shaders check main_part --selector 0005E3CE8AA239F3
uv run sm-shaders check main_part --program-exact --quick --watch
uv run sm-shaders check main_part --quick
uv run sm-shaders check main_part main_asset --quick 16 --watch
uv run sm-shaders check main_part --quick 16 --restore-order --preview build/ordered-live --watch
uv run sm-shaders check main_part --report build/material-check.json
uv run --extra cvc5 sm-shaders check main_part --strict
```

By default the command examines **all** variants in the selected modules and
reuses results for unchanged inputs. Omit the module names to examine the
whole corpus. A single selector can be given with or without `SM_SHADER_`.

* `--quick` selects 12 variants per module by default. It includes recent
  failures for that source selection and proof policy, even beyond the
  budget. Then it greedily covers shader stages and the presence and absence
  of defines and favors combinations far from those already chosen.
  `sampled` and `eligible` in the summary show what was covered. A sample can
  miss a specific branch or interaction. Run a whole-module check before
  accepting a change.
* `--program-exact` requires the raw FXC instruction bytes and runtime
  interface to match. It accepts both `dxbc-exact` and `program-exact`.
  An SSA proof still appears in the report, but each such result counts
  toward `program_exact_failures` and makes a single run exit with code 2.
  The checker reuses cached evidence and remembers failed selectors for
  the next exact `--quick` run. This policy works with `--preview` and
  `--watch` and excludes `--restore-order`.
* `--strict` cross-checks symbolic proofs with cvc5. This still permits
  explicit floating-point symmetry assumptions. Add `--ordered-only` to
  reject those assumptions. Exact binary matches need no solver.
* `--restore-order` checks the raw compiler result, then restores operand
  order on conditional shaders and requires an ordered proof of each changed
  binary. Use it separately from `--ordered-only`. Run
  `./scripts/get-dxbc-writer.ps1` once for the optional writer. In a preview,
  **Raw FXC** and **Restored order** show both comparisons. On edits to source
  locations, cached plans are applied to the current bytes and source map.
  The resulting bytes must match the hash in the cached proof.
* `--watch` keeps up to four workers alive by default. Adjust with `-j`.
  Edit the HLSL and save to recheck. Stop with Ctrl+C. Restart after
  changing Python code, the native tools or installed dependencies.
* `--report` writes a new development JSON report for a single run.
  Exit 0 means the selected checks passed, 2 means unresolved cases or
  device differences, and 1 means an operational problem.

## Choosing the inputs

The default is the shared source at `output/semantic` specialized as for
`prove`. Use `--shared DIR` for direct FXC compilation of an unpacked
shared tree. Specify module names if the tree only contains a subset.

When editing the tracked `src/shader_toolchain/recipes/assets/*.hlsl`,
use the Git revision whose assets were used to generate your corpus.
For example, if it was generated from the current commit, run

```powershell
uv run sm-shaders check main_part --assets-ref HEAD --quick --watch --preview build/live
```

The revision is resolved once at startup. The command compares that commit's
assets with the working files and substitutes entire changed blocks into a
temporary copy of the semantic sources. It updates **all** exact occurrences,
including inline entry points and shared headers. The module filter controls
which consumers are checked. Choose the correct base commit and start with
an unedited corpus. Missing blocks, overlaps, added or removed assets, and
fixture changes are rejected. Structural recipe edits still require a real
recipe refresh. The preview does not publish an updated corpus.

## Viewing changes

```powershell
uv run sm-shaders check main_part --quick --watch --preview build/material-live
```

Open the printed `index.html`. The page follows new revisions through local
scripts and keeps the selected shader and diff URL. Each revision has a
separate directory so the previous comparison remains available. Use a new
directory per watch session. These directories can grow during long sessions.
The viewer caches active sources, compiled bytes, proof queries, debug
locations and per-shader DXBC diffs. It assembles a complete standalone
library for the current selection each time. With `--preview` the checked
compiler input is the expanded **exported** HLSL, just as for
`export --viewer`. Direct `--shared` compilation uses a different input and
cannot be combined with a preview.

A preview directory can be independently checked. In live mode pass the
numbered revision directory.

```powershell
uv run --extra cvc5 sm-shaders replay build/material-live/1 --corpus output --cvc5
node build/material-live/1/_reader/check-library.js build/material-live/1
node build/ordered-live/1/_reader/check-library.js --restored build/ordered-live/1
```

## Device checks and releases

Build the current harness with `./scripts/build-gpu-harness.ps1`. Device
comparisons are opt-in. The command below uses strict bit comparisons with a
fixed seed and displays how many runs were reused.

```powershell
uv run sm-shaders check main_part --quick --device both --cases 64
uv run --extra cvc5 sm-shaders check main_slant --ordered-only --release build/slant-check
uv run --extra cvc5 sm-shaders check post_fxaa --release build/fxaa-check --cases 256
uv run --extra cvc5 sm-shaders check post_clouds --restore-order --release build/clouds-check
```

`--device` accepts `warp`, `hardware` or `both`. Only candidates with
successful validation are tested. The default is 64 cases per device.
Changes to the tested binaries, linked vertex input, fixture, seed, case count,
harness, adapter identity, driver version or runtime invalidate reuse. An
unavailable driver version disables device caching. The device results are
empirical and separate from the proof claims.

On a device cache miss, the runner takes the exact FXC bytes from the
validation step. If they were evicted, it recompiles the input once.
A release always uses a fresh compilation of the exported HLSL. For a
restored program the runner reapplies the validated operand plan once.
It checks the input, output and split count against the proof records.
Both adapters use those same bytes. Each comparison still draws a fresh
original-versus-original control before testing the candidate.

Up to four comparisons can run concurrently, limited by `-j`. Use `-j 1`
for serial draws. The `devices` summary separates programs recovered
from the compilation cache (`compile_hits`), fresh compilations (`compiled`)
and restored programs (`emitted`) from individual device runs (`executed`)
and reused comparisons (`hits`).

Add `--game-samplers trilinear` to either a device check or a release
to test the [renderer sampler table](GAME-SAMPLERS.md). Changing the
filter setting invalidates device results. The same compiled programs
and proofs can still be reused.

`--release DIR` bypasses the development cache. It requires Node.js, cvc5,
the harness and both devices. It checks all variants of the named modules,
or the whole corpus if no modules are given. It runs the viewer's Z3 and
cvc5 checks, the independent Node checker, and
fresh bitwise comparisons on hardware and WARP. Node checks the original
corpus bytes, displayed HLSL and shared includes. Release checks both ZIP
trees, compiling each shared entry point directly through FXC and requiring
its output to match the verified standalone compilation. It publishes
`library/`, `release.json` and `sources.zip` together to a new directory.
The report records the shared input and output hashes. By default the
release also checks the reference FP32 lemmas. Conditional proofs retain
their labels and reference-model restrictions.
Use the separate [cache binding checks](TRANSLATION-VALIDATION.md) when
shipping a rebuilt SBC. Refresh recipe edits into the corpus before release.

With `--program-exact`, the release requires both the native checker and
Node to confirm program identity before device tests and publication.
This mode checks the selected modules. To verify the packed DXBC and
the entire compressed SBC, use [`build --byte-exact`](TRANSLATION-VALIDATION.md#require-byte-identity-for-publication).

With `--ordered-only`, the release requires every raw FXC program to pass
without any arithmetic swap assumptions. It skips the unused reference
lemmas, checks the ordered queries independently in Node, and runs both
devices on the unmodified binaries. The release fails before publication
if any comparison remains open. This option needs no DXBC writer.

With `--restore-order`, device checks compare raw FXC on every successful
variant and repeat the comparison for each changed program. The release
report stores the second set in `restored_comparisons`. The Node checker
also verifies every permutation and the ordered result. For example, a
three-variant module with two restored programs runs ten comparisons
across two devices.

## Cache boundaries

The SQLite database defaults to `build/iteration.sqlite3`. Use `--cache PATH`
to isolate experiments. The database is local, disposable and trusted only for
development. Content checksums detect accidental corruption. Keep it outside
the input trees and use a local drive. Successful writes survive interruptions.

| Summary field | Work avoided |
| --- | --- |
| `result_hits` | All processing after the original and transitive module inputs are checked |
| `slice_hits` | Call graph specialization for identical active HLSL and entry point |
| `specialized_hits` | Sending an unchanged specialized input to a worker |
| `compile_hits` | FXC compilation for the same source, profile, entry, flags and compiler |
| `proof_hits` | Validation for identical DXBC pairs, verifier, solvers and options |
| `restoration_hits` | Inferring an operand plan and proving its emitted bytes again |
| `diff_hits` | Regenerating a preview's compressed DXBC comparison |

The counters describe separate layers and can overlap. Failures are retried.
A comment can change the FXC input while leaving the compiled program and
proof reusable. `prove`, `replay`, ordinary exports and release checks always
use their fresh validation paths.
