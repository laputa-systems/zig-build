# Ownership fixture corpus

Run on Linux x86-64 from the repository root:

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" TMPDIR="$PWD/.work/tmp" sh bootstrap/buildlib-run -- -B spike/ownership/run.py fixtures
```

The buildlib bootstrap provides Python and buildlib. The runner fetches and verifies the official `zig-oracle-x86_64-linux` from `sources.lock.json` using the repository's fetch and unpack functions. It runs each program in Debug with its own local and global compiler caches. Each run writes its table and per-fixture combined output under `.work/tmp/ownership/run-*/`. The table is sorted by category and fixture name. A mismatch, invalid header, missing reciprocal pair, compiler error, or empty corpus fails the run.

Every standalone fixture begins with four `// key: value` lines:

- `expect`: `accepted`, `rejected`, or `unproven` under the ownership model. These are checker expectations, not Zig compiler verdicts.
- `pair`: the counterpart's basename without `.zig`; pairs must point to each other.
- `property`: `none` for accepted fixtures; the violated rule for rejected fixtures. An unproven case must name the missing contract.
- `runtime`: `clean` requires exit zero without a safety or allocator report; any other text requires that substring in combined output; `invisible: reason` means Debug runtime checks cannot see the bug: the run must exit zero with no safety or allocator report, so a fixture that Debug does catch has to declare that diagnostic instead. Debug's allocator unmaps freed pages, so a stale heap read declares `Segmentation fault at address`. Every program emits a start marker; compilation errors and failure to reach `main` always fail.

The expected verdicts are the model's ground truth; the runtime result is supporting evidence, not an ownership checker. Accessing dead storage can crash or happen to succeed, depending on allocator and platform. Fixtures use `std.heap.DebugAllocator` and do not depend on a particular value from invalid memory.

| Category | Cases |
| --- | --- |
| `copies` | Local, field, slice and function-return aliases, and a pointer stored in a `var` and reloaded |
| `transfer` | Callee frees; caller double frees or reads |
| `control_flow` | Conditional free and loop free across a join |
| `cleanup` | Deferred use and error-path cleanup with an escaped alias |
| `escape` | Returned stack pointer, stack free and stored callback context |
| `calls` | Freeing call through a comptime-known function pointer, and a runtime function pointer that is `unproven` without a callback contract |
| `arena` | Deinit and reset invalidation, and deinit through a by-value copy, which is `unproven` without a copy contract |
| `container` | Element pointer and slice across a growing ArrayList |
| `disjoint` | Alternating writes to disjoint fields (accepted); writes through two runtime-indexed elements, which are `unproven` without an index-disjointness contract; and two live pointers to one field, which strict mode rejects |
| `constness` | Mutable value pointer from a const receiver |

## Run the AIR prototype

Build a prototype compiler from a clean copy of the pinned source archive described in [Zig source identity](../../docs/source-identity.md). Set `OFFICIAL_ZIG` to the absolute path of the official Zig 0.17.1 executable and `PINNED_SOURCE` to the unpacked, unpatched source directory. Run from the repository root:

```sh
export TMPDIR="$PWD/.work/tmp"
export BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache"
export ZIG_GLOBAL_CACHE_DIR="$PWD/.work/tmp/airzig/rebuild-cache"
mkdir -p "$PWD/.work/tmp/airzig"
AIR_SOURCE=$(mktemp -d "$TMPDIR/airzig/source.XXXXXXXX")
cp -R "$PINNED_SOURCE/." "$AIR_SOURCE"
for air_patch in "$PWD"/spike/ownership/patches/*.patch; do
    patch -d "$AIR_SOURCE" -p1 < "$air_patch"
done
(cd "$AIR_SOURCE" && "$OFFICIAL_ZIG" build \
    -Doptimize=ReleaseFast -Ddebug-extensions=true -Denable-llvm=false \
    -Dversion-string=0.17.1 --prefix "$TMPDIR/airzig/out")
```

The build took about 22 minutes. These patches apply only to the AIR prototype compiler. They do not belong in the repository's `patches/` directory. The patch prints qualified callee names so calls can be matched to AIR function headers.

Dump and check all 48 fixtures in strict and default modes:

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" TMPDIR="$PWD/.work/tmp" sh bootstrap/buildlib-run -- -B spike/ownership/run.py air
```

Every dump targets `x86_64-linux`, so a run on another host analyses the same AIR. The command uses `.work/tmp/airzig/out/bin/zig` by default. Add `--check` (`run.py air --check`) to exit 1 on any disagreement; without it the lane only measures. For a module, `runner.py module DUMP ROOT MODULE_DIR --records=PATH` writes one JSON record per function instance, and `--check` fails unless every selected function is accepted. Each record carries the verdict, rule or unproven reasons with source locations, trusted contract patterns and their matched instances, peak alternatives, forced merge sites, instruction visits and loop iterations. Set `OWNERSHIP_ZIG` to select another prototype compiler. The tables list the expected and observed verdicts, rule or unproven reasons, source locations for violations, and trusted contracts. The definite-overlap fixture is accepted in default mode and rejected in strict mode. The dynamic-index fixture remains unproven in both modes because an indexed read can have unknown provenance. A call whose qualified name does not match exactly one header is `unproven(unresolved-callee)`.

Check the BPOZ client pairs in `bpoz/` against a `big-pile-of-zig` checkout at the pinned revision:

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" TMPDIR="$PWD/.work/tmp" \
    sh bootstrap/buildlib-run -- -B spike/ownership/air/runner.py clients /path/to/big-pile-of-zig --check
```

The runner checks the pinned revision and compiles each client for `x86_64-linux` with the BPOZ module it imports. The checker starts at `main` and interprets reachable client and `stdx` bodies. It uses trusted contracts for selected standard-library operations, the Swiss map, SQLite, and the single-leaf B-tree. The SQLite contract distinguishes the current row from statement metadata. The B-tree contract models a mutable value pointer into a leaf and its invalidation when the tree frees that leaf. The check exits unsuccessfully when a client disagrees with its expected verdict or the selection is empty. Set `OWNERSHIP_ALTERNATIVES` to change the join bound for the fixture and client lanes. The module lane accepts `--alternatives=N`.

The [AIR results](air/RESULTS.md) record the fixture agreement, corpus commands, contract counts, limitations, and judgments. Contracts are listed as qualified-name patterns in [contracts.py](air/contracts.py). They are trusted prototype boundaries; the prototype does not perform the design's contract body refinement check.

The checker evaluates visible callees with the caller's abstract state. Fallible calls carry separate normal and error configurations into the handler. A loop accumulates exits from every explored iteration while its backedges converge. Widening drops changing scalar and list counts while retaining lifetime and initialization facts. A forced join that cannot distinguish live from dead reports `unproven(maybe-dead)` at use. A partially initialized pointer load carries unknown provenance.

The default instruction-visit budget is 2,000,000 per root including its callees. Use `module --visit-budget=N` to change the budget. Recursive calls report `unproven(recursive-summary)`. The prototype lacks the design's SCC summary fixpoint.

### Run the fast tests and replay the intern clients

Run `make ownership-test` for the synthetic AIR tests through the pinned Python bootstrap. The focused Ownership AIR workflow runs that target.

Check out BPOZ at `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`. Run the saved pair at the manifest's default mode and bound of four.

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" \
    sh bootstrap/buildlib-run -- -B spike/ownership/air/runner.py replay-intern /path/to/big-pile-of-zig
```

Replay checks the manifest's inputs and compares the complete records. A match reproduces both recorded verdicts. Growth is accepted and destruction reports R1 at the pool teardown. The compressed dumps retain the checked function bodies and the headers for trusted contract instances. For fresh compiler output, run the `clients` command above.


## Check a structured ownership stream

The structured consumer reads typed JSON Lines into the same interpreter as the textual AIR reader. Its CFG pass computes SSA liveness independently of the compiler's debug and backend annotations. The reader validates the completion count and digest and rejects unresolved references.

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" \
    sh bootstrap/buildlib-run -- -B spike/ownership/air/runner.py structured \
    /path/to/ownership.jsonl 'root:export_specializations.zig::@77'
```

Select roots by exact declaration or instance ID. Add `--strict` for R4. The JSON result includes the fact stream digest, checker and contract implementation digests, selected roots, mode, budgets, and verdict records. It counts all exported instances separately from the distinct instance IDs whose bodies were interpreted for each root. The records also list trusted instance IDs and distinguish trusted-only instances; a body interpreted directly can also be trusted at another call site.

The structured corpus runner checks the fixture or client sources before binding default debug output. Printing a byte slice reads the underlying storage. A nonempty slice needs live backing. The corrupt-switch panic contract requires a direct call to the pinned default handler. Structured switches export the selector and each prong body. The checker visits all prongs because the stream does not encode case labels.

The Swiss table contracts bind the `[]const u8` to `u32` specialization by declaration identity alone, for any caller. They check the receiver's initialized state and that the receiver is one frame cell, and anything else is unproven. Insertion retains borrowed string keys. Subsequent lookups check their lifetime. Teardown frees the table and invalidates its receiver.

Run both corpus gates with an absolute compiler path and a clean BPOZ checkout at `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`. Each command runs the default and strict checker on stripped and unstripped exports. The client gate enforces the expected default verdict and records the strict verdict independently.

```sh
sh bootstrap/buildlib-run -- -B spike/ownership/air/structured_corpus.py fixtures --compiler "$OWNERSHIP_ZIG" --check
sh bootstrap/buildlib-run -- -B spike/ownership/air/structured_corpus.py clients --compiler "$OWNERSHIP_ZIG" --bpoz "$BPOZ" --check
```

### Capture and replay the matrices

For the frozen version 18 inputs, checker revisions and diagnostic comparison,
use the [R1–R3 pilot replay](pilot/README.md).

The exports depend only on the compiler and the sources, so a checker change can be qualified without the compiler. Capture each matrix once on the host that has the compiler. `--capture` runs the normal gate and also keeps every export zstd-compressed in a new directory, with a `manifest.json` written only when the run completes. A failed or interrupted capture removes the directory. The fixture capture is about 7 GB of raw exports before compression.

```sh
mkdir -p .work/capture
sh bootstrap/buildlib-run -- -B spike/ownership/air/structured_corpus.py fixtures --compiler "$OWNERSHIP_ZIG" --capture .work/capture/fixtures --check > .work/capture/fixtures.jsonl
sh bootstrap/buildlib-run -- -B spike/ownership/air/structured_corpus.py clients --compiler "$OWNERSHIP_ZIG" --bpoz "$BPOZ" --capture .work/capture/clients --check > .work/capture/clients.jsonl
```

Copy the capture directories to any host with this checkout and replay them. Replay needs neither the compiler nor the BPOZ checkout. `--jobs` runs that many checker processes at once, and the output order stays the serial order.

```sh
mkdir -p .work/replay
sh bootstrap/buildlib-run -- -B spike/ownership/air/structured_corpus.py fixtures --replay .work/capture/fixtures --jobs 8 --check > .work/replay/fixtures.jsonl
sh bootstrap/buildlib-run -- -B spike/ownership/air/structured_corpus.py clients --replay .work/capture/clients --jobs 8 --check > .work/replay/clients.jsonl
```

Replay prints the same records as a compiler run, so the usual comparison of case, strip, mode verdicts and each root's verdict and violations applies to its output unchanged. The records differ in three fields. They omit `export_seconds` and `export_peak_rss_bytes`, because replay does not export; the manifest keeps the captured values as `captured_export_seconds` and `captured_export_peak_rss_bytes`. They add `capture_manifest_sha256`. `--case` selects one captured case and `--check` keeps its meaning.

Replay checks the capture before it checks any case, and stops with exit 1 on the first problem. A capture fails replay when its manifest is missing, it was captured from the other corpus kind, a case of the current corpus is absent from it, it holds a case the corpus no longer has, a fixture or client source changed since the capture, or it pins a different BPOZ revision. Each export is decompressed and must match its manifest SHA-256 before it is checked. Its header must also name the captured compiler. The checker gets the same corpus capabilities as in a compiler run.

### Compiler producer bring-up

The experimental compiler patches live in [patches/o4](patches/o4). The textual AIR recipe above applies only the top-level patch. For a compiler producer build, start from the pinned Zig 0.17.1 source archive and apply both directories in numbered order. The traversal switch `--ownership-probe` writes explicitly incomplete diagnostic JSON to stderr. The structured reader rejects that stream. The probe and the canonical encoder have separate output paths.

The canonical producer retains pre-codegen bodies, collects the retained compiler inputs, resolves captured function instances and direct call operands, and publishes one stream after successful compilation. Unsupported function identities and unresolved direct calls fail the export. Unsupported instruction operands produce explicit unknowns in the checker.

With the pinned source and Zig 0.17.1 bootstrap from the textual recipe, the experimental macOS arm64 build uses the bootstrap compiler's LLVM backend and separate caches.

```sh
mkdir -p "$PWD/.work/tmp"
O4_DIR=$(mktemp -d "$PWD/.work/tmp/ownership-o4.XXXXXXXX")
mkdir -p "$O4_DIR/source" "$O4_DIR/tmp"
cp -R "$PINNED_SOURCE/." "$O4_DIR/source"
for patch_file in spike/ownership/patches/*.patch spike/ownership/patches/o4/*.patch; do
    patch --batch --forward --fuzz=0 -d "$O4_DIR/source" -p1 < "$patch_file" || exit 1
done
export TMPDIR="$O4_DIR/tmp"
export ZIG_GLOBAL_CACHE_DIR="$O4_DIR/build-global"
(
    cd "$O4_DIR/source" || exit 1
    digest=$(cat src/main.zig src/Compilation.zig src/Zcu/PerThread.zig \
        src/Ownership.zig src/Sema.zig src/OwnershipSource.zig \
        src/OwnershipDeclaration.zig src/OwnershipInventory.zig \
        src/OwnershipInventoryDigest.zig | shasum -a 256)
    "$OFFICIAL_ZIG" build -Doptimize=ReleaseFast -Ddebug-extensions=true \
        -Denable-llvm=false -Duse-llvm=true -Dno-langref=true \
        "-Dversion-string=0.17.1+ownership.${digest%% *}" --prefix "$O4_DIR/out" -j2
) || exit 1
for strip_flag in -fno-strip -fstrip; do
    "$O4_DIR/out/bin/zig" build-obj -target x86_64-linux -O Debug -fno-llvm \
        -fno-emit-bin -fno-incremental --ownership-probe "$strip_flag" \
        --cache-dir "$O4_DIR/local$strip_flag" --global-cache-dir "$O4_DIR/global$strip_flag" \
        spike/ownership/air/regressions/export_pair.zig 2>"$O4_DIR/air$strip_flag.jsonl" || exit 1
done
jaq -c 'select(.name == "export_pair.stale") | .body[] | recurse(.arms[][]?) |
    select(.tag == "call" or .tag == "load") | {tag, result_type, source}' "$O4_DIR/air-fstrip.jsonl"
```

The ownership probe bypasses the ZIR and ZOIR caches so its source facts use the bytes AstGen analyzed. This check primes the ordinary ZIR cache, changes a source literal while preserving the file metadata used by that cache, and checks the exported return literal. It also checks that the post-Sema inventory captures embedded bytes, tracks strip options, stays stable on repeat and relocation, and emits no inventory after a source-analysis failure. The same command checks two nested inline call sites in debug and stripped output.

```sh
sh bootstrap/buildlib-run -- -B spike/ownership/air/regressions/check_probe_inputs.py "$O4_DIR/out/bin/zig"
```

The dependency probe uses an actual noinline call across two Zig modules. The resulting callee declaration names dependency alias `dep`, file `dep.zig` and byte offset zero.

```sh
module_case=spike/ownership/air/regressions/export_module
"$O4_DIR/out/bin/zig" build-obj --dep dep "-Mroot=$module_case/root.zig" \
    "-Mdep=$module_case/dep.zig" -fno-emit-bin -fno-incremental -fstrip --ownership-probe \
    --cache-dir "$O4_DIR/module-local" --global-cache-dir "$O4_DIR/module-global" \
    2>"$O4_DIR/module.jsonl"
```

### Canonical export smoke test

To build the canonical draft, first apply the top-level and O4 patches as above. Before building, also apply the identity and draft patches in this order. Use the complete pinned archive, including its `test/` tree.

```sh
for patch_file in spike/ownership/patches/o4/identity/*.patch \
    spike/ownership/patches/o4/draft/*.patch; do
    patch --batch --forward --fuzz=0 -d "$O4_DIR/source" -p1 < "$patch_file" || exit 1
done
export TMPDIR="$O4_DIR/tmp"
export ZIG_GLOBAL_CACHE_DIR="$O4_DIR/build-global"
(
    cd "$O4_DIR/source" || exit 1
    digest=$(shasum -a 256 src/Ownership*.zig src/InternPool.zig src/Sema.zig src/main.zig src/Zcu/PerThread.zig \
        src/Compilation.zig | shasum -a 256)
    "$OFFICIAL_ZIG" build -Doptimize=ReleaseSmall -Dstrip=true -Ddebug-extensions=true \
        -Denable-llvm=false -Duse-llvm=true -Dno-langref=true \
        "-Dversion-string=0.17.1+ownership.${digest%% *}" --prefix "$O4_DIR/out" -j1
) || exit 1
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_compiler_export.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_allocator_export.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_identity_controls.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_partial_identity.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_external_declaration.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_definition_binding.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_binding_dependencies.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_ordered_views.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_null_operands.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_byte_slices.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_slice_descriptor.py "$O4_DIR/out/bin/zig"
sh bootstrap/buildlib-run -- -B spike/ownership/air/check_intern_operands.py "$O4_DIR/out/bin/zig"
```

For the summary migration, run `check_ordered_views.py "$OWNERSHIP_ZIG" --reference-air "$BODY_CHECKOUT/spike/ownership/air"` with the body interpreter from `773355da98`. Both checkers read the same native export in separate capped processes. The control compares normal and error returns, verdicts, violation spans, unresolved calls, requirements, reached instances, and transitive trust on all 18 roots in default and strict modes.

The smoke test compiles two specializations of the same declaration and checks their distinct call targets. It runs the shared checker at `k = 4` and checks R3 source locations, repeated bytes with fresh caches, the compiler binary digest, and empty stdout on a Sema failure. It checks for trace bookkeeping origins in unstripped Debug and in stripped Debug with `-ferror-tracing`. The default stripped run checks that those origins are absent. The allocator gate checks that the live root is accepted and that the stale root has exactly one R1 violation. It verifies the inline deallocation, deferred cleanup and the dereference span with and without stripping.

On x86-64 Linux, run `python3.15 -B spike/ownership/air/check_mixed_inputs.py /path/to/llvm-linked/zig` to verify that changing an included C header changes the ownership input digest and that a failed C compilation emits no stream.

The qualified build identity includes the downstream commit and dirty state. For the unpatched byte-reproduction check, run the normal release build from a clean checkout of [the qualified source revision](../../docs/evidence.md), `9572e4f`, with the same producer inputs. Turning off a flag in a spike-patched binary cannot reproduce those bytes.

## Run the scoreboard

The scoreboard runs one checker revision over six pinned corpora and fails on a wrong acceptance, a false rejection, an export failure, an empty selection, or an input that differs from its pin. It grants no contract by corpus, so results describe programs the checker has not seen. For a BPOZ library test, the scoreboard follows the test build’s import aliases and checks instances from analyzed files inside the pinned package directory. It verifies each selected file against its exported digest. A test driver and the library module it imports can both contribute roots. The scoreboard and the structured corpus runner sample each compiler and checker process group against a 4 GiB resident memory limit. On an observed overrun they kill the group. The scoreboard records the case as `unproven`, and the structured corpus runner reports a failed run.

Consecutive cases with identical compiler inputs share their plain compilation and ownership export. A capped worker reads the export once and checks each entry point with fresh checker state. If the group exceeds the memory limit, the scoreboard retries each entry in its own capped worker. Each case reports the elapsed times and byte size of the build it used, including when two cases belong to different slices.

Never run `zig translate-c`, `zig run`, or a `zig build-exe` that emits a binary natively on macOS arm64. The self-hosted aarch64 backend grows without bound (`ZIG-3`). Run the full scoreboard on x86-64 Linux with the LLVM-linked ownership compiler. Package test preparation can build native tools, generated objects, and C sources.

1. Prepare the three external inputs.
   - `bpoz`: a `big-pile-of-zig` checkout at `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`.
   - `juliet`: on x86-64 Linux, download the archive named in `corpora/juliet/juliet.lock.json`, extract it into a new empty directory, and run `corpora/juliet/build.py --archive <dir> --compiler <translator> --out <juliet-dir> --work <scratch>`. The translator is the pinned compiler in the lock's `translator` entry, the version 17 Stage 1 ownership compiler of patch level 0069, run from its installation so its `lib/zig` tree is beside `bin/zig`. `build.py` refuses any other compiler, because `cases.jsonl` pins each translated file's digest and only the pinned translator is known to reproduce them. Translation is a separate step from scoring: translate once with the pinned translator, then pass the translated directory as `--input juliet=<juliet-dir>` and score it with any export-version compiler.
   - `mutants`: run `corpora/mutants/generate.py --seed 20261202 --count 450 --cases corpora/mutants/cases.jsonl --out <mutants-dir>`.
2. Run the scoreboard from the repository root.

   ```sh
   make ownership-score OWNERSHIP_ZIG=<zig> OWNERSHIP_SCORE_ARGS="--input bpoz=<bpoz-dir> --input juliet=<juliet-dir> --input mutants=<mutants-dir>"
   ```

3. Read `summary.json` and `records.jsonl` under `.work/tmp/ownership-score`.

Score records list the reached and trusted instance IDs by owner. The summary’s `trusted_share` divides the number of distinct trusted instances by the number of distinct reached instances across the slice. A root and each resolved callee count as reached, including a callee whose checker budget expires before its first instruction. The `trust_by_owner` measures distinguish corpus, standard library, and other dependencies. For package tests, corpus ownership uses the same verified package files as root selection. For other cases it covers the root module. An owner with zero reached instances has a null share.

For BPOZ libraries, the scoreboard checks the pinned module build first. If its completed export contains no package-owned root, the scoreboard checks every test compilation under the pinned package’s `test` step. It stages the pinned revision in a temporary clone and retains the package’s module graph, generated inputs, filters, and target flags. A malformed export gives each affected entry the reason `export:invalid-stream` and fails the run after the other entries are scored. A failed plain compilation gives every entry that shares the build the reason `compile:error`. Independent builds continue. The run fails if any compilation fails or a package has no roots.

To run one corpus, add `--corpus <name>` to `OWNERSHIP_SCORE_ARGS`. To run the development slice alone, add `--slice dev`. The full run takes over an hour, so use it at milestones.

### Capture and replay the scoreboard

Exports take most of a scoreboard run, and they depend only on the compiler and the pinned inputs. Capture them once on x86-64 Linux with the ownership compiler and the three inputs. Then replay the capture on any host with this checkout, macOS included. Replay needs neither the compiler nor any `--input` directory.

```sh
make ownership-score OWNERSHIP_ZIG=<zig> OWNERSHIP_SCORE_ARGS="--input bpoz=<bpoz-dir> --input juliet=<juliet-dir> --input mutants=<mutants-dir> --capture .work/capture/score"
make ownership-score OWNERSHIP_REPLAY=.work/capture/score OWNERSHIP_SCORE_ARGS="--jobs 8"
make ownership-score OWNERSHIP_REPLAY=.work/capture/score OWNERSHIP_SCORE_ARGS="--corpus juliet --slice dev"
```

`--capture DIR` scores normally and also keeps each export zstd-compressed as `DIR/<export-sha256>.jsonl.zst`. A build that several cases share is stored once. `DIR` must not exist. A failed or interrupted capture removes it, and `DIR/manifest.json` is written only when the run completes. The manifest records the compiler SHA-256, the `corpora.lock.json` pin of each captured corpus, each input path with its pinned revision, and every scored build. For each build it records the case IDs, slices, and source digests. It also records the plain compilation and export outcome, with any failure reason, timings, export size and export digest, and the root selection of each case. A failed compilation or export replays as the same `compile:` or `export:` record.

Replay keeps `--corpus`, `--slice`, `--budget` and `--jobs`, so one corpus or the development slice can be scored from a full capture. It writes `records.jsonl` and `summary.json` in the same shape as a compiler run. In replayed records, `plain_seconds`, `export_seconds` and `export_bytes` are the captured values, so `export_over_plain_compile` describes the capture run. `checker_seconds` is measured again. The summary's `run.replay` names the manifest SHA-256 and the captured fields.

Replay stops with exit 1 before it checks any case if any of the following holds:

- The manifest is missing or malformed, or a case is captured twice.
- A selected corpus is absent from the capture, or its captured pin differs from `corpora.lock.json`.
- A captured input revision differs from its pin.
- A selected case is absent from the capture, or its captured slice or source digest differs from the pinned case.
- A selected case's export is missing.

Each export is decompressed and must match its manifest SHA-256 before it is checked, and a corrupt or changed export stops the run.

Root selection reads source files: entry markers in the root source and, for package tests, each package file whose digest it compares with the export. The capture therefore records each case's selected roots and whether they are package-owned, the fact that decides the `corpus` owner. It carries no source bytes. Replay hands these roots to the same check function, in the same capped worker. The checker gets the same export, roots, mode, budget and alternative bound, and still no corpus capability. The files that root selection verified are bound by the digests inside the export, which replay verifies. Two limits follow. A change to root selection or to package test configuration needs a new capture. A case whose checker exceeded the memory limit before it selected roots has no recorded selection, and its replay stops with `no root selection`.

The scoreboard compiles about 3,700 builds: 1,321 Juliet builds for 2,642 cases, 2,171 mutants, and 229 others. At about 10 MB per raw Juliet export, Juliet alone is about 13 GB before compression. The compressed size has not been measured yet. After the first capture, `du -sh .work/capture/score` gives the real figure.

After you change a corpus, regenerate its `cases.jsonl` with the corpus's own script, then run `corpora/pin.py <corpus>` to record the new manifest digest. While you change the checker, read held-out results as counts and reason codes, not case sources.

## Read exports with the Zig checker library

`checker/` is the Zig side of the checker, starting with the facts reader: `facts.zig` defines the facts IR, `facts/jsonl.zig` reads an export into it with the same acceptance rules as `air/structured.py`, and `canonical.zig` serializes the IR into the canonical facts stream that `checker/parity/facts_digest.py` also writes from the Python reader's objects. Equal SHA-256 digests of that stream mean the two readers returned the same facts.

Build and test with Zig 0.17.1 from the repository root:

```sh
TMPDIR="$PWD/.work/tmp" make ownership-checker-test
ZIG_LOCAL_CACHE_DIR="$PWD/.work/tmp/ownership-checker/local-cache" \
ZIG_GLOBAL_CACHE_DIR="$PWD/.work/tmp/ownership-checker/global-cache" \
    zig build --build-file spike/ownership/checker/build.zig -Doptimize=ReleaseSafe \
    --prefix "$PWD/.work/tmp/ownership-checker/release"
```

`ownership-checker facts EXPORT` prints `facts HEX`; `--functions` adds one digest per function, `--canonical` prints the stream and `--function=NAME` prints one function's block. It exits 1 for a rejected export and names the rejection reason.

Compare both readers over every `*.jsonl` under the given directories and over about 53,000 malformed mutants of small valid exports for every header version from 4 to 17, including every tag with too few operands:

```sh
TMPDIR="$PWD/.work/tmp" python3.15 -B spike/ownership/checker/parity/compare_facts.py \
    --exports DIR... --checker .work/tmp/ownership-checker/release/bin/ownership-checker --jobs 8
```

It prints the first differing function and canonical line for a mismatched export, and fails on any export mismatch, any accept/reject or facts disagreement on a mutant, or a Zig rejection reason no mutant reaches. The readers can still differ in two places that depend on the Python process rather than the file. CPython's recursion limit rejects arm nesting deeper than about 995 levels, and the exact depth moves with the caller's stack; the Zig reader rejects nesting deeper than 995. CPython rejects integer literals longer than 4300 digits unless `PYTHONINTMAXSTRDIGITS` changes that limit; the Zig reader keeps 4300. `checker/facts/unicode_tables.zig` holds Python's Unicode `\w` and `str.isspace` ranges; regenerate it with `checker/parity/gen_unicode_tables.py` when the reference Python changes, and `--check` reports a stale table.

## Check roots with the Zig checker

`ownership-checker check --export FILE --root ID` checks one exported function instance as `air/checker.py` checks a root and prints its result as canonical JSON, byte for byte what `json.dumps(result, sort_keys=True, separators=(',', ':'))` prints for the reference's `CheckResult`. `--bundle DIR --digest SHA256` reads the export from a capture bundle and verifies it against the manifest; `--all-roots` checks every instance; `--trace 1` prints the unknown reasons, violations, selects and budget events before each result, and `--trace 2` adds the state digest that `checker/domain/state.zig` specifies after every instruction. The port covers bookkeeping, memory, control, branch, loop, cast, vector, atomic and memset/memcpy/memmove instructions and function table operands, and merges alternatives past the bound at joins. Loops run to a fixpoint or the iteration bound; a counted loop needs the scalar family, and a loop whose body calls needs the call family. A root that needs anything else ends with the unproven reason `port-missing:FAMILY`; `ownership-checker families` prints the tag-to-family table.

Compare it with the reference over every root of every export:

```sh
TMPDIR="$PWD/.work/tmp" python3.15 -B spike/ownership/checker/parity/check_parity.py \
    --checker .work/tmp/ownership-checker/release/bin/ownership-checker --work .work/tmp/parity \
    --export FILE... --bundle DIR... --trace 2 --measure
```

`parity/reference.py` runs a subclass of the reference `Checker` that logs the same events and stops a root at the first family the port lacks. The driver compares the result and events of every root the reference finishes, under `PYTHONHASHSEED` 0 and 1, over the given exports and the synthetic exports in `checker/parity/fixtures/`, which exercise rules no captured root reaches. It prints parity by family and the out-of-scope roots by missing family, and for each mismatch the first differing event. It exits 1 on any mismatch.

### Direct parameter returns

For an unambiguous direct call the native checker validates a straight-line
body once per root. Each invocation binds fresh arguments by position,
including omitted zero-bit arguments, and replays loads, stores, borrows
and pointer casts against the caller's memory. For aggregate returns it
also handles a fresh return slot with consecutive field stores starting
at zero. The slot cannot escape. A lifetime end invalidates the
corresponding stack region. Indirect calls, conditional effects and
nested calls remain unproven.

This adapts the [Gig return summary](https://github.com/UBIDECO/gig/blob/bbb382f10a7083cca665469a4387e30e14e0767f/src/Gig/Check.zig#L1766-L1865)
idea to the existing facts reader. Zig permits mutable aliases, so
merging parameter sets cannot establish exclusive access. The checker
keeps exact argument positions and caches no caller values. No Gig
source, language changes or runtime are required.

Use the version 19 compiler from [the pilot](pilot/v2.md) and the
ReleaseSafe checker built above to replay the ordinary Zig example. Repeat with `effects.zig` for
ordered writes, aggregate returns and the conditional control.

```sh
q=spike/ownership/checker
"$compiler" build-obj -target x86_64-linux-musl -O Debug -fno-llvm \
    -fno-emit-bin -fno-incremental --ownership-export -fstrip \
    "$q/parity/inputs/pick.zig" > .work/tmp/pick.jsonl
.work/tmp/ownership-checker/release/bin/ownership-checker check \
    --export .work/tmp/pick.jsonl --all-roots --mode strict
```

`make ownership-checker-test` checks both modes against the checked-in
export. It requires R3 for the escaping local, repeated call and sparse
parameter cases. The effectful helper and its caller must stay unproven
until the checker models their effects. The generic parity harness still
treats calls and summaries as incomplete families. Check the complete
result against the Python oracle for each newly supported root.
The v19 compiler's `-fownership` emits a facts digest. Only the separate
checker reports a verdict. Neither ownership flag supports incremental
compilation.

## Compare summary configurations

`Checker(..., summaries=...)` selects how callees are summarized. `patterns` is the default and applies the `ParameterReturn` and `OrderedEffects` shortcuts. `off` interprets every callee body in the caller's state. `general` infers one summary per instance and replays it where it applies, as [design.md](design.md) section "O7 general summaries" describes. Any other value raises `ValueError`.

`air/summary_diff.py` runs every root of a capture under two configurations, in both checker modes, with the same visit budget and alternative bound. It reads either capture format: a `structured_corpus.py --capture` directory or a `score.py --capture` directory. `--export FILE` with `--root ID` or `--source FILE` checks one raw export instead. A structured capture is verified as `--replay` verifies it, and the checker gets the same corpus capabilities. A scoreboard capture supplies its recorded root selections and no capability. The default budget is the corpus budget: 2,000,000 visits for a structured capture, 200,000 for a scoreboard capture.

```sh
python3.15 spike/ownership/air/summary_diff.py .work/capture/clients --jobs 8 --json .work/tmp/diff-clients.json
```

Each root and mode is compared on the observation set of `summary_observations.py`: verdict, violations with rule and spans, unproven, unresolved, requirements, missing, contracts, contract instances, trusted-only instances, reached instances, and the canonical normal and error return values. Every differing root falls into one class:

- (a) The reference ended only on `budget:*` reasons and the candidate decided. The reference is checked again at ten times the budget unless `--no-confirm` is given, and the row reports the outcome. If the larger run lands in (b) or (c), the row takes that class.
- (b) The candidate accepts where the reference did not, for a reason other than the budget. This is a potential unsoundness.
- (c) The candidate rejects where the reference accepted, or the rejection rules or spans differ.
- (d) Any other difference. The row lists the differing fields.

The command prints a table and, with `--json`, writes the same result as JSON, ordered by export, root and mode. The header gives each configuration's total visits and how many instances had an inferred summary, so a run where the shortcuts never apply is visible. For `general` it also counts the calls that applied a summary and the fallbacks by reason. It exits 1 on any (b) or (c) row, or when a checker process exceeded the memory limit. Configurations are named in `CONFIGURATIONS`; `--reference` defaults to `off` and `--candidate` to `patterns`.

`air/visit_profile.py` takes the same inputs and attributes each visit to the function instance that is executing, exclusively, and to every instance on the call stack, inclusively. It also counts the calls of each instance and its distinct entry states, which bounds the reuse a per-instance summary cache could get. Entry states are compared exactly, and region names include the call path, so the distinct counts are upper bounds. It reports the distribution of visits per root, the share of all visits taken by the top 20 instances, calls against distinct entry states, and for each root that ended on `budget:visits` the callee that consumed the most. Its default budget is the scoreboard budget of 200,000 visits.

Use `--without-capabilities` to replay every captured root in both modes with corpus permissions withheld. The JSON
`modes.<mode>.roots` entries include the verdict, visits, unproven reasons and cost. Wall seconds include visit
attribution during checking and exclude export parsing. Peak RSS in bytes covers the whole worker so far, including
parsing and earlier roots of the same export. With `--configuration general`, cost includes successful summary
applications, repeat applications of the same function and specialization within that root, and fallback counts by
reason. These counters exclude calls inside summary inference. Other configurations report `general` as null.
The separate `cost.indexed_updates` counts applications of an indexed loop summary and full paths taken
after its counter load. The latter includes the final test that exits the loop. Loops without such a summary
contribute to neither counter.


```sh
python3.15 spike/ownership/air/visit_profile.py .work/capture/clients --jobs 8 --json .work/tmp/profile-clients.json
```

## BorrIR comparison

Run from this worktree on Linux x86-64:

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" TMPDIR="$PWD/.work/tmp" sh bootstrap/buildlib-run -- -B spike/ownership/run.py borrir
```

The lane fetches the pinned BorrIR archive and official Zig compiler, verifies their digests, builds the BorrIR core and CLI with the recorded Rust compiler and locked dependencies, and runs the 14 core tests. It verifies the locally available owned SDK archive against its release manifest. The SDK omits `llvm-as` and `opt`, so its `clang -x ir -c` validates each module; the lane also requires it to reject `llvm/invalid/undefined.ll`. SDK archives must be present in the sibling `llvm-prebuilt-musl/dist/release` directory. Scratch artifacts go under `.work/tmp`.

Zig compiles each fixture in Debug, producing both `--verbose-llvm-ir` pre-pipeline text and `-femit-llvm-ir` post-pipeline text. The table reports whether the SDK's Clang accepts the pre-pipeline text, including its first path-free error, and validates the post-pipeline text, then builds the fixture again with `-fstrip` and sends that stripped post-pipeline module to BorrIR as `zig-O0-strip`. Stripping debug info removes the `#dbg_declare` records BorrIR's parser does not know; the stripped module is still validated before BorrIR sees it. In Zig 0.17.1, `src/Compilation.zig:3242-3263` assigns the pre- and post-IR paths, `src/codegen/llvm.zig:524-535` writes the former before conversion to bitcode, and `src/zig_llvm.cpp:380-413` runs the O0 pipeline before writing the latter.

The official compiler embeds LLVM 22.1.8. Its [O0 pipeline](https://github.com/llvm/llvm-project/blob/llvmorg-22.1.8/llvm/lib/Passes/PassBuilderPipelines.cpp#L2314) schedules entry/exit instrumentation, always-inlining without lifetime intrinsics, the conditional coroutine wrapper (CoroEarly, CoroSplit, CoroCleanup, and GlobalDCE), allocation-token processing for non-LTO, and annotation remarks; profiling, matrix, merge-functions, extension callbacks, and LTO passes are conditional. Zig's `zig_llvm.cpp:284-290,322-367` disables merge-functions, unrolling, and vectorization in Debug; its callbacks conditionally add the verifier and, when enabled, sanitizer coverage or thread-sanitizer passes. Thus O0 output may differ materially from the pre-pipeline module.

BorrIR sees the complete module, including library code; a parser error is reported as `parse-error`, not an ownership verdict. Notes show the first parse error without its path. `unproven` expectations have `n/a` agreement. Fixture expectations define the model; BorrIR is only a comparison implementation. Disagreements do not fail the lane.

### Results at `5ba6b2f`

On the hand-written LLVM fixtures, BorrIR agrees with the expected verdict for `direct_uaf` and `borrow_one_block`. It accepts the reloaded-slot use-after-free, the stack `free`, the identity alias, the helper free, and the borrow split across blocks. It rejects both valid patterns, the unannotated helper free and the sequential aliased writes. This reproduces the external audit.

It parses none of the 40 Zig modules. With debug info it fails on `#dbg_declare` records; stripped, it fails on `unclosed ( in function signature`. Each module carries the standard-library code the fixture pulls in, and BorrIR's hand-written IR parser does not cover what a real compiler emits. BorrIR therefore cannot serve even as a comparison for Zig programs; the Zig fixtures' only ground truth is their declared expectations and Debug runtime behaviour (O1).

All 40 pre-pipeline dumps from the official 0.17.1 compiler fail LLVM's parser with `expected metadata after comma`, the textual-IR printer bug that `zig-build` patch `0022` fixes.

The `disjoint` expectations assume the checker's strict mode (design rule R4). Zig itself permits aliasing writes, so `overlap_invalid` runs cleanly and is `rejected` only under that rule.
