# Roadmap

This is the single plan for this repository: all current and future work, and the handoff for resuming it. Campaigns are sections below, and their items interleave in **Sequence**. "Resume the roadmap" means continue from **Status**.

## Status

**2026-12-16, bounded Gig experiment only.** The owner reopened the BPOZ
pilot on `spike/gig-ownership` from `spike/ownership` at `4bd1806`.
The broader pause in `master` at `55e76ed` supersedes the historical queue
below. ZXSH parity stays independent.

**Hold O7b and O8a.** The [native checker](../spike/ownership/README.md#direct-parameter-returns)
can replay straight-line effects and aggregate returns. The multi-leaf
B-tree now passes the allocator constructor and stops at `put`. All 16
client roots, 57 variants and three tree sizes remain unproven. The five
strict R4 wrong acceptances remain in the reference. Do not ship, change
pins or advance to ZXSH. Before extending the checker, establish whether
a shared control-flow summary can cover the real client without adding
trusted declarations or duplicating the interpreter.
Keep the independent client, trust ceiling of 16 and strict controls.

### Historical ownership queue

- **Active 2026-12-06 at ownership O7 and O8.** O1–O6 are complete. Resume with `git fetch origin && git switch spike/ownership`. `spike/ownership` holds the qualified checker line and is merged up to stack revision `768c8fb`, where `make ownership-test` passes (375 and 34 tests), the version 17 and version 18 replays of both matrices match the baseline, and the Zig port matches the reference on 625 of 625 in-scope roots. Lanes branch from `spike/o7-stack-integration`. Zxsh stays paused at Z2.
- **Stack qualified natively.** Export version 18 is the current line: Stage 1 SHA-256 `bca0c499389740775287e3c7e07cbb6ed4279721b27be62155fb0aa4f0168b8f`, patches through `0070-version-18-operands.patch`. It serializes every instruction operand and constant. Both live matrices passed `--check` on threadripper and reduce to the baseline records, and unsupported operands fell from 61,210 to 3,004 on the fixtures, 12,272 to 474 on the clients and 9,347 to 3,893 on zxsh. Version 17 (SHA-256 `d34da2f7f45cb958f302464ac43e5f34f871734889339e278a35226e4c817c02`, patches through `0069`) and version 16 (`2d7a36631b791c610e2651fc9f2951d17aa5d6666579786ca38142a7496a6ec3`) stay readable; the version 16 capture fails only `sqlite_dupe_valid`, which needs tagged-union stores. The baseline is the `677c734` native records with one amendment (delegated decision 18).
- **Landed on the stack since.** Up to `8d92e33`: every structured contract is data bound by declaration hash, file digest, signature and target (`a8c5196`); width-aware integer folding and the `@memcpy` alias proof (`793b653`); `summary_diff.py` and `visit_profile.py` (`ebf4f2c`); the panic handler and `debug.print` as boundary contracts at every instance (`9202157`); the eight `sqlite` wrappers bound by identity (`024a76d`); the general summary engine behind `summaries=general`, which changes no verdict and reuses almost nothing yet (`1ad0adf`); the Zig checker core (`102c571`). After `8d92e33`: `mem.Allocator.VTable` is a declared interface with declared implementations, and `create` and `destroy` are interpreted (`a094d73`). The B-tree contracts and their interpreter are deleted and the map's bodies are interpreted (`5503b67`, design §4.6). The swiss contracts bind by identity under generic `key-table-*` effects, and the retained DebugAllocator teardown needs no capability (`9c25bb0`). `ArrayList(u8).deinit` is interpreted, with three general rules for zero-length copies, empty-slice pointers and `p + 0` (`5d14921`). A sqlite row loop and a branching counted loop now converge (`3f650b1`). Three reference defects the port found are fixed (`c2c56ea`): the reader rejects an instruction without the operands its transfer reads, from one arity table shared with the Zig reader, and `merge_states` keeps pending control flow. The old merge accepted a program with a real violation; no reviewed verdict depended on it. The Zig port also has branches, joins, loops, memory operations, vectors, atomics and function-table operands, at 625 of 625 in-scope roots on the version 17 clients (`c1f8f2c`). Trust stays at 23.
- **Next gate.** The corpus gates, the trust limit and `rust-parity`. On the version 18 scoreboard captures: `variants` accepts 5 of 10 development and 26 of 47 held-out cases; `fixtures` without capabilities accepts 22 of 27 valid and rejects 19 of 21 invalid; `clients` accepts 3 of 4 and rejects 3 of 4; `rust-parity` accepts 28 of 36 valid cases, rejects 21 of 36 invalid ones and accepts 6 invalid ones, so the scoreboard exits 1. Those six need facts the export lacks: where a local's address is taken (five strict R4 cases) and where a block scope ends (one R1 case); `spike/o7-export-v19` adds both. The stripped clients trust 23 declarations: eight `sqlite`, three swiss, five `ArrayList`, `debug.print`, `DebugAllocator.deinit` and `.allocator`, `mem.Allocator.VTable`, `mem.Alignment.fromByteUnits`, and the `mem.Allocator` `alloc` and `free` wrappers. `spike/o7-arraylist-growth` takes `ArrayList`, the wrappers and `fromByteUnits` to body interpretation, which gives 15 against the limit of 16. General summaries are sound but reuse little: precise sensitivity cut `sensitivity` fallbacks on the clients from 14,616 to 16, and 14,552 calls now fall back on `shape` instead, because a summary inferred for an abstract allocator handle does not apply to a concrete one. In the 40-root zxsh sample 25 roots still end on `budget:visits`.
- **Rebuild order on Lisa.** From the repository root run `git worktree add --detach .work/wt/<name> <revision> && cd .work/wt/<name> && mkdir -p .work/tmp`. In the pinned offline Linux build container with 10 GiB RAM and zero swap, run `python3.15 -B spike/ownership/build.py "$LLVM_RELEASE_DIR" --patched --stage1-only --maxrss 9663676416`. Use LLVM SDK producer `79a87118ebaa6b68726504cd2e65522c18da149d` and the printed Stage 1 executable as `OWNERSHIP_ZIG`. Follow [build entry](../spike/ownership/build-entry.md) for the release inputs. Keep binary-emitting Zig commands on native Linux. Mount the whole repository root into the container at its host path, since a worktree gitfile does not resolve otherwise. The container engine on Lisa has no live restore: an engine restart kills the build, which then starts over.
- **Matrix commands.** With BPOZ at `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa` and each process capped at 4 GiB, run `python3.15 -B spike/ownership/air/structured_corpus.py fixtures --compiler "$OWNERSHIP_ZIG" --check` and `python3.15 -B spike/ownership/air/structured_corpus.py clients --compiler "$OWNERSHIP_ZIG" --bpoz "$BPOZ" --check`. Add `--capture DIR` to keep the exports, and check a later checker revision on any host with `--replay DIR --jobs N --check` and no compiler. Compare records after reducing each to case, strip, and per mode the verdict and every root's verdict and violations. A live run takes about 85 minutes for fixtures and 25 for clients on a loaded Lisa; a replay of both takes about 2 minutes on the coordinator Mac. The captures of both export versions, their receipts and the version 17 Stage 1 are archived under `~/.local/share/campaign-archives/zig-build/2026-12-05` on Lisa, and the captures and receipts under the same path on the coordinator Mac, where `shasum -a 256 -c SHA256` verifies them.
- **Open measurements.** The 2026-12-03 scoreboard jobs had run over seven hours on a busy Lisa at closeout, against the 30 minute gate. `score.py` now captures and replays too. A version 16 scoreboard capture is running on threadripper, one corpus per run, and a version 17 capture is starting on Lisa. `apps/zxsh` at BPOZ `62f6ba70` exports cleanly from its test build and both executables under the version 16 compiler (13,575 instances and 2,522 roots in the test build, 57 s and 1.4 GiB to export). In the 40-root sample nothing was rejected, 2 roots were accepted and 38 were unproven; the remaining zxsh-owned reasons are parameter provenance on slice fields, one recursive function, `set_union_tag` and one `agg_field_val`. A full zxsh run needs the faster reader of `O8`: the Python reader takes minutes per process on the 244 MB export. Native receipts from 2026-12-03 are on Lisa under `~/.local/share/campaign-archives/zig-build/2026-12-03`. The other O7 candidate branches preserve prerequisite commits; their names and tips are in `git show origin/archive/ownership-scratch:README.md`. Keep the `spike/o4-*` branches for producer and oracle history. The full history of controls and reproduction commands is in `git show 37039374b2:docs/roadmap.md`.
- **Lanes in flight.** `O7`: `spike/o7-summaries` (summaries keyed by argument shape, then call-graph order, cache and recursion), `spike/o7-arraylist-growth`, `spike/o7-export-v19` (first `-fownership` renumbered to patch 0071 on version 18, then the two new facts) and `spike/o7-capture-only` (a scoreboard capture that exports without checking, used for `bpoz-modules`). `O8`: `spike/o8-values` holds the value families and continues with contract data and the calls family. Version 18 scoreboard captures of `fixtures`, `clients`, `variants` and `rust-parity` are on the coordinator Mac under `.work/wt/nat-int/.work/tmp/score-capture-v18`; a live `juliet` score with capture is running on threadripper (container `zig-o7-score17-v18`, 10 to 16 hours from 00:05 UTC on 2026-12-06). A `mutants` capture takes about 16 hours there and runs once, on the final export version. Each lane's worktree is `.work/wt/<branch without spike/>` on the coordinator Mac. On Lisa, zig-build runs no compiler build and at most one container at `--cpus 2` while another project's acceptance run holds the host (from 22:53 UTC on 2026-12-05 for 8 to 10 hours); ask the fleet coordinator before raising either.
- **Recovery.** Coordinator scratch was removed on 2026-12-03. Both the coordinator Mac and Lisa use `~/.local/share/campaign-archives/zig-build/2026-12-03` for their respective private archives. On the Mac, `shasum -a 256 -c ~/.local/share/campaign-archives/zig-build/2026-12-03/SHA256` verifies the compressed snapshot; use `tar -xf ~/.local/share/campaign-archives/zig-build/2026-12-03/scratch.tar.zst .work/tmp/o7-contract-study` to recover diagnostic inputs if needed. Recreate checkouts from the pushed branches. The archive branch contains the portable replay probes. O8–O14 remain open.

## Charter

These rules bind every campaign here; a campaign section states only its departures.

- Decide and keep going. Record a decision only when a later slice depends on it.
- Within the owner's execution grant, proceed without waiting for approval. A plan does not supply missing permission. Park only what needs authority outside the grant.
- Hard stops are few: an irreversible or outside-the-repo action the grant does not cover, a boundary this roadmap forbids, or a loop that cannot check anything. Each parks the item. Pushes and publications follow the **Execution boundary** grant and the publication rule below.
- Fix an egregious problem met on the way in its own commit; a local acceptance command over 15 minutes is egregious and must be split or moved to a named milestone. Record anything else and leave it.
- Parity before optimization. Optimization, size, and polish are the last phase; until then measure and log, never gate.
- Parallel lanes own disjoint files and run in worktrees at `.work/wt/<lane>`, never a system temporary directory, following the `orchestrate` worktree lifecycle. Sets that share files run serially.
- Every commit is a Conventional Commit with `zig` as scope and the item ID in the body. Code comments never cite this roadmap.
- A failing item gets a cause before a retry: two attempts, then park on a named branch with cause and retry condition. Never weaken a test, gate, or guard to pass. A shared environment blocker gets one owner.
- The loop has two speeds: a slice ends on its acceptance command plus the narrowest affected suite on the integrated tree; the full suite runs at the qualification and release milestones and at close. Red work never lands on `master`.
- Diagnosis uses development builds. Reproduce a failure with the existing compiler, compare the smallest reproducer with official 0.17.1, make a focused fix, then check it with `make build-stage1` and the affected regression checks. Two-stage bootstrap, `make repro`, packaging, and the full matrix run once per selected candidate, not after a documentation, harness, or installer change. Evidence transfers only between artifacts with identical bytes.
- Consumer debugging stops at classification. A failure that reproduces with both compilers on the same pinned consumer revision is a consumer or environment issue, filed in that consumer; only a candidate-specific failure, identified by exact step and test name, blocks the compiler.
- **Publication rule:** nothing in this campaign is published (producer release, Zig prerelease, buildlib wheel, or pins) until all three platforms pass qualification. Release, registry, and installer code is implemented and tested against fixtures before then.

## Sequence

| ID | Phase | Owns (disjoint set) | Prereq | Acceptance (local, minutes unless marked milestone) |
| --- | --- | --- | --- | --- |
| `Z0` | P0 ground | zig-build: `AGENTS.md`, `docs/roadmap.md`, `TODO.md`, `docs/evidence.md`, `.gitignore`, `.git/info/exclude`, git remote | — | `gh repo view laputa-systems/zig-build --json nameWithOwner` returns the repo and `git remote get-url origin` matches; every named repo is refreshed and its `AGENTS.md` read before editing, with Stuff's `docs/build-repos.md`, `docs/zig-standard.md`, `docs/fleet.md`, `docs/tagging.md` and relevant policies plus usr's `docs/sync.md`, `tools/sync/{main,installer}.py`, `tools/sync/tools.lock.json` and `owned-tools.md` read; evidence table has host/backend/stage/artifact/consumer columns and a measured loop timing; the TODO backlog is initialized with usr's `todo` tooling and node-build is read as the simpler release example, python-build for provenance/consumer patterns, buildlib for shared machinery, without importing their unrelated campaigns |
| `L1` | P1 parity | llvm-prebuilt-musl: `cmake/`, `scripts/package.sh`, `tests/`, `docs/validation.md` | `Z0` | `make test` passes new package-shape and installed-SDK compile/link fixtures for both Linux targets (the `libclang` C API and `lld` executable do not substitute for Clang's internal C++ API or LLD libraries), and an ABI-consistency check covers compiler flags, libc++, libc++abi, libunwind, compiler-rt, exception/RTTI, allocator and compression libraries with no host libstdc++/GNU runtime in the Linux bridge; full `make build && make verify` is a milestone |
| `L2` | P1 parity | llvm-prebuilt-musl: `Makefile`, `cmake/`, `scripts/build-darwin.sh`, `scripts/package.sh`, `tests/`, `docs/design.md` | `Z0` | on `m1-max` (macOS arm64), `make build TARGET=aarch64-apple-darwin && make verify TARGET=aarch64-apple-darwin` produces Mach-O compiler and `-dev` archives that link only libSystem and the OS libc++, with the SDK version and deployment target recorded in the manifest; Linux packages unchanged |
| `L3` | P1 parity | llvm-prebuilt-musl: `cmake/`, `patches/`, `tests/`, `docs/design.md` | `L1` | target inventory matches the enabled set and an excluded-target fixture yields a clear diagnostic with no unresolved symbol or false success |
| `L4` | P1 hardening | llvm-prebuilt-musl: `cmake/llvm-musl-distribution.cmake`, `patches/`, `TODO.md` (LLVM-1) | `L1` | rebuilt runtimes have no absolute build paths and no frame-registration imports; consumer audit passes; `make verify` milestone |
| `L5` | P1 release | llvm-prebuilt-musl: `.github/workflows/release.yml`, `README.md`; zig-build: `locks/` | `L1`,`L2`,`L3`,`L4`, publication rule | one published `release-<sha>` carries all three targets' compiler and `-dev` assets with matching manifests and `SHA256SUMS`; the release workflow change and a dry run land earlier; zig-build lock pins exact tag, asset names, sizes, digests |
| `C1` | P1 parity | zig-build: `sources.lock.json`, `.zig-version`, `build.zig.zon`, `patches/`, `docs/source-identity.md` | `Z0` | source archive digest and peeled commit verified against the 0.17.1 tag object; upstream attribution and licenses preserved; `.zig-version` is exactly `0.17.1`; patch series applies with zero fuzz |
| `C2` | P1 parity | zig-build: `patches/`, `tests/` | `C1`,`L5` | each LLVM 23 compatibility patch is separately reviewable with a regression test; aggregate functional build passes with the owned SDK |
| `C3` | P1 parity | zig-build: `Makefile`, `cmake/`, `scripts/`, `locks/` | `L5`,`C1` | `make fetch` verifies every lock; build uses explicit owned paths for CMake, Gluon/Ninja, Python and LLVM with a captured link-input receipt naming the pinned producer; a dependency table separates LLVM used to build Zig, LLVM linked into Zig, and the libc/compiler-rt/libc++ sources Zig uses for user programs |
| `C4` | P1 parity | zig-build: `scripts/`, `docs/bootstrap.md` | `C2`,`C3` | native two-stage bootstrap milestone: candidate rebuilds itself with the same backend from a clean checkout with no global Zig; stage identities and packaged stage recorded |
| `C5` | P1 parity | zig-build: compiler help/provenance patches, `tests/`, `docs/provenance.md` | `C4` | `zig version` is `0.17.1\n`; packaged `--help` carries the exact footer; machine identity and `zig env` resolve as valid machine-readable output; two builds sharing the version do not reuse compiler caches |
| `C6` | P1 parity | zig-build: `scripts/`, `Makefile`, `docs/bootstrap.md` | `C5`, aarch64 Linux producer build | `scripts/build.py`, packaging, and qualification accept `aarch64-linux-musl` on an arm64 Linux host; a stage 1 build in the producer's arm64 container on `m1-max` reports `0.17.1` with no ELF interpreter or dynamic dependency |
| `C7` | P1 parity | zig-build: `scripts/`, `Makefile`, `patches/`, `docs/bootstrap.md` | `C5`,`L2` | a native macOS build path links the `L2` SDK, uses the Xcode SDK only for libSystem/libc++, and a stage 1 build on `m1-max` reports `0.17.1` with only OS dylib dependencies |
| `S1` | P1 parity | zig-build: `Makefile`, `scripts/`, `locks/`, `docs/packaging.md` | `C1`,`C3` | root `Makefile` exposes `build`, `verify`, `lint`, `clean`, `fetch`, `package`, `test`, `repro`; schema-1 locks cover all inputs; `make package` is deterministic; independent native rebuild milestone: `make repro` compares binaries separately from repacking |
| `Q1` | P2 parity | zig-build: `tests/qual/`, `Makefile`, `docs/qualification.md` | `C5`,`S1` | functional aggregate derived from pinned 0.17.1 source excludes only `test-fmt` and recorded unsupported platforms; empty/filtered run fails the gate; oracle comparison wired |
| `Q2` | P2 proof — **x86-64 milestone** | zig-build: `docs/evidence.md` | `Q1` | one terminal report for one immutable x86-64 archive: `make qualify` writes per-lane receipts and `results.json` with `matrix_passed: true`, identical summaries, and identical failed step and test names against the oracle on the same fixture digest; the pinned post-fix `big-pile-of-zig` revision shows no candidate-specific failure by exact name |
| `Q3` | P2 proof | zig-build: `docs/evidence.md` | `C6`,`L2` producer for aarch64 Linux | native aarch64 Linux same matrix, run in an arm64 Linux container on `m1-max` (see Needs environment) |
| `Q4` | P2 proof | zig-build: `docs/evidence.md` | `C7` | native macOS arm64 same matrix on `m1-max` |
| `Q5` | P2 proof | zig-build: `tests/qual/extracted/` | `Q1` | extracted archive from relocated prefix and clean env passes compile/run/test, `zig cc`/`c++`/`translate-c`, the oracle's own rejection of `@cImport` (official 0.17.1 removed it; restoring it would change semantics), link and unwind fixtures, cross-target artifact inspection, musl+glibc execution, paths with spaces, and `usr` launcher invocation |
| `Q6` | P2 hardening | llvm-prebuilt-musl + zig-build audit evidence | `L4`,`Q2` | final audits show no build-path leakage or frame-registration imports; unwinding still qualified |
| `R1` | P3 release | zig-build: `.github/workflows/release.yml`, `.github/workflows/ci.yml` | `S1` (implement and dry-run); `Q2`,`Q3`,`Q4`,`Q5` before dispatch | dispatch-only from `master`; workflow refuses stale/dirty/mismatched inputs and an existing tag, assembles manifest + `SHA256SUMS` with shared release notes, smokes exact archive bytes; qualified bytes are what it publishes, never a rebuilt or relabeled artifact |
| `R2` | P3 release | GitHub release + zig-build `docs/release.md` | `R1`,`Q3`,`Q4` | verified prerelease `release-<full-sha>` exists with all three target archives/manifests; download from the release passes smoke |
| `B1` | P4 registries | buildlib: `src/buildlib/tools.py`, `tests/`; wheel publish | `C5` for code; `R2` for publish | `zig` ToolSpec and archive-layout tests pass against a fixture archive with the release layout; after `R2`, new wheel published to the Stuff PyPI registry and retrievable; Stuff's established pin-update process reconciles existing consumers' common buildlib version/action identity and their normal checks pass |
| `F1` | P4 registries | stuff: `repomod/buildlib_pins.py`, tools-lock tests | `B1` code | `zig` in `TOOLS_LOCK_TOOLS` and the tools-lock rule test passes |
| `S3` | P4 registries | stuff: `fleet/policy/owned-tools.toml`, owned-substitute/approved-tools/acquisition policies, generated docs | `C5` | `zig-build` registered in Stuff's catalog with build/fork/language classification and repomod violations fixed without new exemptions; `zig` in `owned-tools.toml` with tracked `help.source`/`help.test`; offline ownership resolver reports `laputa-systems/zig-build`; generated docs regenerated with the existing tool |
| `U1` | P4 delivery | usr: `tools/sync/installer.py`, `tools/sync/test_*.py` | `B1` code | `sh sync tools zig` passes isolated-home tests against fixture archives: cache reuse, idempotent reinstall, upgrade/rollback, corrupt payload rejection, foreign launcher refusal, PATH, plan/doctor, safe uninstall |
| `U2` | P4 delivery | usr: `tools/sync/tools.lock.json`, default tool sets, `docs/sync.md` | `U1`,`R2`,`F1`,`S3` | exact prerelease and all three assets pinned by size+sha; install record ties executable to release/payload/LLVM provenance; final delivery on an authorized host and smoke through PATH-installed `zig` |
| `X1` | P5 close | all repos; `docs/roadmap.md` Status | all above | no dead scaffolding, ultrareview P1/P2 fixed, final report with commit/release links and three-host table |

**Parallel sets.** `L1`–`L5` share llvm-prebuilt-musl files: serial. `C1`–`C5`, `S1`, `Q1`–`Q5`, `R1`–`R2` share zig-build files: serial in that order. `B1`, `F1`, `S3` own disjoint repositories and run in parallel once their inputs exist; `U1` waits on `B1`, `U2` waits on `R2`+`F1`+`S3`. `Q2` (Alpine x86_64, Docker available) can start as soon as `Q1` lands. `L2`, `C6`, `C7`, `Q3`, and `Q4` run on `m1-max` in parallel with x86-64 work, in separate checkouts from the local ones. Release, registry, and installer code (`R1`, `B1`, `F1`, `S3`, `U1`) proceeds before publication against fixtures.

## Campaign: owned Zig 0.17.1

### Goal

A source-built, unmistakably owned Zig **0.17.1** for Linux amd64, Linux arm64, and macOS arm64, whose real LLVM backend is the pinned `laputa-systems/llvm-prebuilt-musl` 23.1.5 implementation, qualified against official Zig 0.17.1, published as one verified prerelease, and installed through `sh sync tools zig` with safe rollback. This is an implementation campaign through the finish line, not a plan-only exercise.

### Decisions

No owner decision was required: the owner's draft already fixes intent, and the remaining choices were settled by the code and the evidence below. Every entry is recorded so the owner can overrule it.

**Prescribed** (reason; what reverses it):

1. **Three release products only.** Fleet targets `x86_64-unknown-linux-musl`, `aarch64-unknown-linux-musl`, `aarch64-apple-darwin`; Zig spellings `x86_64-linux-musl`, `aarch64-linux-musl`, `aarch64-macos`. No Windows, macOS Intel, or glibc product. Reversal: owner changes the support matrix.
2. **Version contract.** `zig version` stays exactly `0.17.1\n`; `.zig-version` and `minimum_zig_version` are `0.17.1`. Downstream identity lives in separate fields, not in this string. Reversal: owner changes the version contract.
3. **Backend.** LLVM 23.1.5 from the owned producer is the intended combination; no fallback to LLVM 22 or upgrade of Zig to make the build pass. Reversal: owner changes the backend.
4. **Default branch `master`.** Both existing owned repos use it; release dispatch is from `master`. Reversal: owner renames the branch.
5. **Source identity.** Codeberg `ziglang/zig` tag `0.17.1` (tag object `4fe56ac80cdd98e7cfb267acfebaaf9fc5255279`, peeled commit `be248cc1fdc3cc654f9ec8ba68514bcb93b204fe`, verified against the tag API). Own as a pinned archive + digest + ordered patch series in `zig-build`; no separate Zig fork. A mismatch stops the campaign. Reversal: official release metadata disagrees.
6. **CPU/OS baseline.** `-O3 -DNDEBUG`, no `-march=native` or native CPU tuning, consistent with the owned producer. Linux binaries statically linked with musl so they run on glibc hosts without a system musl loader; verify ELF interpreter/dependencies, not the suffix. The build machine, host running Zig, and compilation target are recorded separately. macOS deployment target and Apple SDK are recorded by `L2` from the actual build. Reversal: owner sets a higher baseline.
7. **Backend inventory.** X86 and AArch64 supported correctly, BPF retained, other targets excluded with a clear unsupported-target diagnostic. WebAssembly follows decision D21. Reversal: a required gate proves another target necessary.
8. **Bundling.** Static-link the owned LLVM/Clang/LLD components with their complete resource closure; any component that must be shared is carried privately and resolves relocatably. No full dev SDK in the end-user bundle, no globally exposed `clang`/`lld` aliases, no second owner record for `clang`. Linux LLVM executables are build inputs only; any that becomes a runtime dependency is qualified explicitly. Reversal: a shipped component cannot be statically linked.
9. **Archive and ToolSpec.** Archives are `zig-0.17.1-<fleet-target>.tar.xz` with one top-level directory containing `bin/zig` and the complete `lib`/resource tree. buildlib entry: `ToolSpec("zig", "laputa-systems/zig-build", "zig", "std", versioned=True, prefix="top", bin_dir="bin")`, matching `llvm`, `node`, `cpython`. Reversal: the built archive has a different root, in which case the spec is corrected before publication.
10. **Machine identity.** `share/zig-build/identity.json` schema 1 carries distinct fields for upstream Zig (tag, revision, archive digest), downstream (`zig-build` revision), LLVM (source revision, producer tag/release, component digests), host, and build (flags, owned CMake/Ninja/Python/LLVM paths and digests). Help footer is exactly `Maintained by Joshua Li: https://github.com/laputa-systems/zig-build` plus the current owned-tool support/procedure wording and a discoverable provenance path, following the precedent in `llvm-prebuilt-musl/patches/0002-clang-primary-help-footer.patch`. Reversal: owner changes the support wording.
11. **Cache isolation.** Fold the downstream identity into the compilation cache seed while preserving the `0.17.1` version string; namespace local, global, build-runner, and runtime caches; test invalidation and comparison runs with independent caches. Reversal: proven identical cache behavior across builds.
12. **Qualification oracle and parity.** Official Zig 0.17.1 is the behavior oracle on the same fixtures, host, targets, modes, and dependencies; the LLVM implementation is the intentional variable. The parity register covers upstream compiler cases, compile errors, std, compiler-rt, C ABI, link tests, standalone/build-system tests, CLI, traces, and IR/backend tests in Debug/ReleaseSafe/ReleaseFast/ReleaseSmall across LLVM and retained native backends. Stuff forbids formatter gates, so use a functional aggregate that omits `test-fmt` plus separately recorded unsupported-platform exclusions; never bulk-regenerate goldens. Use the upstream-supported compiler injection so the released executable, not a rebuilt one, is tested. Reversal: official binary unavailable — park with cause, never substitute.
13. **Failure rule.** Cause before retry; two attempts per item, then park on a named branch with cause and retry condition. No suite, test, guard, or threshold is weakened to pass. Reversal: none — this is a hard rule.
14. **Release order.** producer inputs → compiler + qualification → Zig prerelease → buildlib wheel → Stuff pins/policy → usr pins/install, so every consumer references an available, verified artifact. Reversal: none.
15. **Install contract.** Stage under `$XDG_DATA_HOME/zig/releases/<tag>-<triple>/`, select with `current`, link `~/.local/bin/zig` through it. Validate version, ownership help, identity, and a real compile/run before the atomic switch; preserve the previous install on any download, integrity, extraction, or smoke failure; refuse foreign launchers; retain provenance records; uninstall validates fingerprints. Reversal: none.
16. **Defaults.** Add `zig` to the normal developer target set on the three supported hosts, with server-profile choices kept explicit. Reversal: owner wants opt-in everywhere.
17. **Optimization.** Measure build time, binary size, and startup; log them in `docs/evidence.md`; no gating until the final phase. The repository defines no numeric gates yet, so the close records build-time and binary-size impact instead. Reversal: owner supplies gates.
18. **Cleanup.** Delete only temporary patch scaffolding and scratch; do not delete unrelated upstream source to shrink the support matrix and do not add deprecation shims. Reversal: none.
19. **Repository bootstrap.** No remote or `AGENTS.md` exists in this checkout; create public `laputa-systems/zig-build`, add `origin`, keep `master`, and add a one-line `AGENTS.md` link to this roadmap in `Z0`. Reversal: owner wants a different name or visibility.
20. **Bootstrap seeds.** A pinned official 0.17.1 binary may break the bootstrap cycle and serve as the oracle, recorded with size and SHA-256 in locks and receipts, never shipped or used as a fallback. Reversal: none.

**Delegated** (the executor decides inside the bound and logs the outcome):

21. **WebAssembly backend (`L3`):** retained. Zig 0.17.1's WASI standard-library and C ABI targets use LLVM in optimized modes. The pinned x86-64 oracle emits a WASM object in the forced-`LLVM` `ReleaseSmall` fixture. The producer records the decision in `docs/design.md`.
22. **Apple SDK/deployment target (`L2`):** record the actual SDK and minimum OS from the arm64 runner; no Homebrew or upstream LLVM dependency in the Darwin inputs.
23. **Compatibility patch boundaries (`C2`):** split by API/version check, keep each patch small with a regression test, and never bulk-regenerate expected output without semantic review.
24. **Exact qualification commands (`Q1`):** derive from the pinned 0.17.1 source, map to the functional aggregate, and record any exclusion by name; an empty or accidentally filtered run fails the gate.
25. **Loop timings and baseline reds (`Z0`):** measure the local loop and record named baseline failures; do not treat an absent check as a pass.

### Baseline

- `zig-build` at `0e4059c` contains only `plan.md`; no remote, no `AGENTS.md`, no checks, no Zig on PATH. Docker is usable on this Alpine x86_64 host, and `gh` is authenticated as `joshuarli`. These are facts, not passes.
- `llvm-prebuilt-musl` is local at `../`, on `master`, roadmap idle; pins LLVM 23.1.5, publishes Linux x86_64/aarch64 only, enables `X86;AArch64;BPF`, and has open TODO `LLVM-1` (libunwind build paths and compiler-rt frame-registration imports).
- Verified integration gaps: no `zig` ToolSpec in `buildlib/src/buildlib/tools.py`; no `zig` in `repomod/buildlib_pins.py:TOOLS_LOCK_TOOLS`; no Zig handler in usr `tools/sync/installer.py`; no `zig` entry in usr `tools/sync/tools.lock.json`.
- No baseline reds exist because no checks exist; `Z0` records the first measured timings and any inherited failures before new work is judged.

### Acceptance

- All three hosts have a source-built Zig 0.17.1 whose LLVM backend is the pinned producer, with complete native SDK inputs and no concealed upstream/system LLVM fallback.
- It rebuilds itself and passes the declared upstream/consumer matrix with no new functional failure; `big-pile-of-zig` is pinned by revision and its applicable gates run.
- Archives are relocatable, carry distinct upstream/downstream/LLVM identities, are checksummed, and are published in a real verified prerelease with matching source/lock/toolchain identities.
- Stuff recognizes the producer and installed command; compliance gates pass without new exemptions.
- The released buildlib and usr pins work; `sh sync tools zig` selects the tested compiler and retains safe failure/rollback behavior, verified on an authorized host.
- Code, docs, locks, and Status are committed and pushed; the final report gives exact commit and release links, a three-host results table, identities, install/rollback commands, and observed ownership/provenance output.

### Needs environment

Proof that cannot run in this checkout, with the command the owner or an authorized runner executes:

- **`m1-max` (macOS arm64 host, reachable as `ssh m1-max`):** macOS 27.2.1, Xcode SDK 27.2, 10 cores, 64 GiB, OrbStack Docker with native `linux/arm64` (9 CPUs, 63 GB). Non-interactive SSH needs `PATH=$HOME/.local/bin:$PATH` for `jaq`, `gh`, `ninja`, and the other owned tools; CMake comes from the pinned `cmake-build` release. Checkouts live in `~/repos/laputa-systems/`; the Linux aarch64 producer build runs in `llvm-prebuilt-musl` and the Darwin producer lane in `llvm-prebuilt-musl-darwin`. Long jobs run under `nohup caffeinate -i` with a log in the checkout's `.work/`.
- **Linux arm64 (`C6`, `Q3`):** the producer's `make build TARGET=aarch64-unknown-linux-musl && make verify TARGET=aarch64-unknown-linux-musl` on `m1-max`, then the Zig build and `make qualify TARGET=aarch64-linux-musl` inside an arm64 Linux container there. The arm64 container executes natively, not under emulation.
- **macOS arm64 (`L2`, `C7`, `Q4`):** the producer's native Darwin build and `make qualify TARGET=aarch64-macos` on `m1-max`. Never relabel cross-compilation as native.
- **Clean glibc host for the musl portability check (`Q5`):** run the extracted Linux archive on a glibc distribution and inspect the ELF interpreter.
- **Release publication (`R2`), buildlib wheel publish (`B1`), GitHub repo creation (`Z0`):** require the authenticated `gh`/registry credentials already present here but exercised on remote services.

### Execution boundary and non-goals

**Authorized:** create `laputa-systems/zig-build`; make focused changes and push on `master` in zig-build, llvm-prebuilt-musl, buildlib, stuff, and usr; run their authorized CI/release workflows; publish prereleases and the buildlib wheel to the Stuff registry; install through `sh sync tools zig` on an authorized host.

**Forbidden:** public PyPI; the abandoned GitHub Zig mirror; Windows/macOS-Intel/glibc products; upgrading to 0.18/master or changing Zig semantics; shipping an upstream prebuilt binary with a branding wrapper; a second `clang` owner; overwriting release assets under an existing tag; unrelated full-home synchronization or host resets; weakening tests or policies to pass.

**Non-goals:** the upstream entire-platform universe; fleet-wide migration to owned Zig; a separate Zig fork repository; shipping a full LLVM dev SDK to end users.

**Contract changes surfaced:** new public `sh sync tools zig` command; new `zig` buildlib ToolSpec; new `share/zig-build/identity.json` schema; new `zig` entries in buildlib's `TOOLS`, Stuff's `TOOLS_LOCK_TOOLS`, and fleet policy files; new pinned assets in usr `tools.lock.json`. Land code, tests, docs, and pins together.

### Reference

Verified at the cited revisions during preflight:

- `laputa-systems/llvm-prebuilt-musl@0f53cf4d70cd763315fac18edadff298453c0542` (local `../`): `AGENTS.md`, `sources.lock.json` (LLVM 23.1.5), `README.md` (dev package contents), `cmake/llvm-musl-distribution.cmake:25` (`X86;AArch64;BPF`), `TODO.md` (LLVM-1), `patches/0002-clang-primary-help-footer.patch`.
- `laputa-systems/buildlib@4ed2e0a1e0a5d23911ffccdd97349d30a7885f01`: `src/buildlib/tools.py` (`ToolSpec` fields and `TOOLS`).
- `laputa-systems/stuff@4eac20aa3ae558e3cadd6f8d87494455b687e0f4`: `repomod/buildlib_pins.py` (`TOOLS_LOCK_TOOLS`).
- `joshuarli/usr@f7fc582e526bf2858758c81c6faaa78cb0416df4`: `docs/sync.md`, `tools/sync/installer.py`, `tools/sync/tools.lock.json` (three target triples per asset).
- Codeberg `ziglang/zig` tag `0.17.1` → peeled commit `be248cc1fdc3cc654f9ec8ba68514bcb93b204fe`.
- Stuff `docs/zig-standard.md` Z1–Z6 apply if `zig-build` is catalogued `zig`: exactly `0.17.1` in `.zig-version` and `minimum_zig_version`, no formatter gate, immutable dependency URLs with `.hash`, and a fixed documented optimize mode/target/CPU baseline for every published artifact.
- `joshuarli/big-pile-of-zig` is **private** on `main` and builds/tests only through `./zig` (`docs/commands.md`); its consumer gate in `Q2` needs authenticated access and compiler injection through that wrapper.
- Node-build's fast controller gate (`make controller-test`) and buildlib's `make test`/`make lint` (7.5 s / under 1 s warm) are the loop examples; expense is kept in explicit, resumable native build milestones.
- The draft's requirements are mapped into **Decisions**, **Sequence**, and **Acceptance** above. The ChatGPT shared-library link to the original prompt is non-durable and superseded by this roadmap; no requirement was dropped in preflight.

## Campaign: ownership-checked Zig

The owner started this work as a research spike during the release campaign. `O1`–`O6` are complete. On 2026-12-02 the owner set the end state below, and `O6`–`O14` replace the spike's open-ended expansion decision. "Finish the ownership campaign" means run `O6` through `O14` to **Close acceptance**. Work continues on branch `spike/ownership`, with files under `spike/ownership/` until `O13`.

### Goal

An owned Zig 0.17.1 toolchain with a `-fownership` flag that rejects memory-unsafe programs at compile time. The guarantee has the shape of safe Rust's: code is checked unless it is marked unchecked, and the unchecked boundaries are listed and counted. Checking costs at most 20% of compile time and memory. The toolchain is qualified, released, and installed through `sh sync tools zig`.

### Guarantee

The checker claims that a program `-fownership` accepts has none of the following on any path. The claim holds under the checker's model and the program's listed unchecked boundaries.

| Rule | Violation | Mode |
| --- | --- | --- |
| R1 | Access through a pointer to dead storage: use after free, use after invalidation by growth, reset, step, or teardown | Default |
| R2 | Double free, free of non-heap storage, free of an interior pointer, free with the wrong allocator or extent | Default |
| R3 | Stack address that outlives its frame | Default |
| R5 | Read of uninitialized memory | Default |
| R4 | Write through one pointer while an overlapping borrow is in use | Strict |
| R6 | Unsynchronized access to storage that two threads can reach | Strict, `O14` |

Leaks are outside the guarantee, as they are in Rust. Bounds, null, and integer safety stay with Zig's existing safety checks.

### Boundary

The Zig release (`R2`) is published, so this campaign may land on `master`. Until `O13`, its compiler patches stay in `spike/ownership/patches/` and only the campaign's build entry point applies them. They do not enter `patches/` before `O13`, because any change there alters the qualified compiler's build ID. With `-fownership` off, the compiler's behaviour stays what qualification proved.

### Verdict contract

Every checked function instance ends as `accepted`, `rejected`, or `unproven`. `accepted` means accepted under the stated model and the listed contracts. Unknown provenance, a missing call effect, an unsupported operation, or an exhausted budget is `unproven`, never `accepted`. A green run is evidence about the implementation, not a soundness proof. Reports count checked function instances, including imported helpers and tests.

Under `-fownership`, `rejected` and `unproven` both fail the compilation, as a Rust program the borrow checker cannot prove fails. The two keep separate diagnostics. A `rejected` names the borrow, the invalidation, and the use. An `unproven` names its reason and location.

### Spike result (`O1`–`O5`)

The spike proved the pipeline and the discipline. It did not prove that the checker generalizes.

- **Proved:** A Sema-level fact export is deterministic, complete or absent, and carries source spans through inline calls and cleanup. Native Stage 2 matched the development build on all 112 exports. Unknowns fail closed. Two external reviews found eight incorrect acceptances, and each is now a regression. Lifetime checking alone found every client violation, and R4 added none. [Results](../spike/ownership/air/RESULTS.md) and [design](../spike/ownership/design.md) hold the record.
- **Not proved:** The 48 fixtures and eight clients are the programs the checker was built against. Contracts bind to byte offsets in pinned files and to exact types. `match_declaration` in `contracts.py` trusts `Allocator.create` for `*u8` alone, and the B-tree contract models a `u32` tree holding one entry. `structured_corpus.py` grants the print, panic, and intern contracts only when the corpus files hash to the reviewed inventory. The eight clients interpret 26 function bodies and trust 31 declarations.
- **Probe at `e77208a58`:** The accepted `btree_mutable_valid` client stays accepted from another path. With `u64` keys it is `unproven` with 11 reasons and exhausts a 100,000-visit budget. With a second `put` it is `unproven(btree-multi-entry-mutation)`. No variant was accepted wrongly.
- **Cost:** Canonical export takes 2.97 s where the ordinary warm compile takes 0.24 s, and writes 12–39 MB for a 20-line client. The Python checker re-interprets each callee at every call and needs up to 5.8 s for one client. The compiler change is 59 patch files, 5,469 patch lines, against 0.17.1 internals.

### Decisions

The owner set the goal. The entries below follow from it and from the spike result. Each is recorded so the owner can overrule it.

1. **Check invalidation effects, not exclusivity.** Rust derives lifetime safety from "shared or mutable, never both". This checker sees every body, so it knows which calls invalidate which storage. R1–R3 and R5 are the default guarantee and accept ordinary Zig aliasing. R4 and R6 are the strict mode. Reversal: `O9` shows that default mode cannot reach its gates without exclusivity.
2. **One summary per function instance.** The checker analyzes each instance once per call-graph fixpoint and records a summary: for each parameter, result, and reachable global, the storage the function requires live, may or must invalidate, allocates, frees, retains a borrow of, and returns an alias of. A call applies the callee's summary. The checker contains no code for a named API. Reversal: none; the cost and generality goals both depend on it.
3. **A contract is a declared summary.** Contracts use the summary vocabulary, live in data, and bind to a declaration by qualified name, signature, and body digest. A contract applies to every program that reaches the declaration. A contract stands where a body cannot be checked: extern functions, assembly, syscalls, allocator implementations, and interface vtables. Reversal: none.
4. **The checker is a Zig library inside the compiler.** It runs on in-memory facts after Sema. The same library reads the JSONL export, which stays as the corpus and debugging entry. The Python checker is the reference until `O8` proves parity, and `O13` deletes it. Reversal: `O8` cannot reach parity in two attempts.
5. **Checked source is valid Zig 0.17.1.** Contracts and unchecked markers in source are ordinary Zig that the official compiler builds unchanged. No grammar or semantics change. Reversal: owner accepts a language fork.
6. **Unchecked is explicit and counted.** A function the checker cannot prove passes only with an unchecked marker or a contract. Every report lists them. Their share of reachable instances is a gated measure, like `unsafe` in a Rust audit.
7. **Gates measure held-out programs.** The scoreboard splits each generated corpus into a development slice and a held-out slice by case-name hash. While changing the checker, read held-out results as counts and reason codes only, never as case sources.
8. **Thresholds belong to the owner.** A numeric gate in this section changes only by an owner decision recorded here. A gate that fails twice parks its item with the cause, per the Charter.

On 2026-12-05 the owner set the goal "finish the campaign" and delegated the decisions on the way. Entries 9–14 were made under that delegation.

9. **`O8` starts beside `O7`, on the stable core only.** The export reader, the abstract domain, joins, control flow and the non-call transfer functions are ported now, because `O7` does not change them. The call, contract and container code waits for the `O7` summary record. Reversal: an `O7` change forces a second rewrite of ported code.
10. **A summary is an ordered effect list per exit.** Each exit kind carries a guard over parameter scalars, a result expression, and events in program order (use, free, invalidate, allocate, store, call through a held table, diagnostic, unproven, trust), written as paths from parameters, globals and the result. A call replays the events in the caller's state. It falls back to interpreting the body, to depth two, when actuals alias across a store and a load, when the caller holds a concrete value the summary is sensitive to, or in strict mode across a parameter write. Whether a summary applies never depends on the remaining budget. A contract is the same record with a binding. [Design](../spike/ownership/design.md) holds the record's specification. Reversal: the corpus differential shows the fallback rate makes the cost gates unreachable.
11. **The visit budget is per function instance.** Computing a summary is charged to its instance in a fresh context. A root pays for its own body, the events it applies and its fallback interpretation, so a verdict never depends on root order or on what is cached.
12. **The API-name gate reads as intended.** The `O7` command escaped its alternation, so it matched nothing. The gate is: `rg -i -e btree -e swiss -e sqlite -e intern -e array_list -e arena -e debug_allocator` over the non-test modules of `spike/ownership/air/` prints nothing, and no module there holds an effect interpreter for a named library. Contract data under `spike/ownership/contracts/` may name declarations.
13. **The scoreboard time gate measures a replay.** "Under 30 minutes on one host" means `score.py --replay` of a full capture on one host, held-out `mutants` included. Capture time on native Linux is recorded beside it, not gated.
14. **Boundary contracts for `O7`.** The eight `sqlite` wrapper declarations are the external boundary, in place of about 18 C externs. `stdx.swiss` may keep a declared contract through `O7`; `O9`'s trusted-share gate decides whether its body must be checked. The span rule for a B-tree rejection found from bodies is decided when that slice runs, and the "keep their spans" gate then applies to the remaining exports.
15. **The API-name gate skips the word `internal`.** The `intern` alternative of decision 12 is `-e 'intern[^a]'`.
16. **Span anchors keep reviewed spans.** A finding inside a library file that is interpreted from its body is reported at the call that entered the file when a `span_anchors` data entry pins that file; the entry affects reporting only. Anchoring every file outside the root module instead would move the spans of `intern_destroy_invalid` from `intern.zig` to the client, so that general rule waits for the diagnostics work of `O10`.
17. **Juliet translates with an archived compiler.** The lock pinned a Stage 2 compiler that no host holds any more. Its translations had seemed to differ in every file; the cause was `build.py` leaving header paths relative to the working directory, which is fixed. The archived version 17 Stage 1 reproduces every pinned digest, so only the translator SHA-256 in the lock changed. Translation and scoring use separate compilers, so later export versions do not re-pin.
18. **One reviewed record moved on purpose.** The return check now reports R3 for a callee local stored into a live stack region of a calling frame. In `escape/callback_context_invalid` the fixture verdict stays rejected, and its `main` root goes from accepted to rejected with the R3 that the `set` root already reported: `main` reads `ctx.p` after `set` returned, so the old record was a wrong acceptance. The comparison baseline carries that one amendment (`base.fx.r3.json` beside the receipts); every other record is the `677c734` native record.

### Scoreboard

`make ownership-score` runs one checker revision over the corpora below, writes one record per case, and prints these measures. Later items gate on them.

| Corpus | Contents | Ground truth |
| --- | --- | --- |
| `fixtures`, `clients` | The 48 fixtures and eight clients | Declared expectations |
| `variants` | Mechanical edits of each valid client that keep it valid: element types, element counts, call order | Runs clean |
| `juliet` | Every C case of NIST Juliet 1.3 for CWE-415, 416, 562, 590, and 761, translated by the owned compiler's `translate-c` | `bad` functions are invalid, `good` functions valid |
| `rust-parity` | Zig analogs of the rustc error-index examples for E0381, E0382, E0499, E0502, E0503, E0505, E0506, E0515, E0597, E0713, and E0716, in valid and invalid pairs, plus the four problem cases of the non-lexical-lifetimes RFC | Declared, with rustc's verdict recorded beside each |
| `bpoz-modules` | Every library under pinned `big-pile-of-zig` `libs/`, built as its test executable, with every function instance of the library's own files as a root | Tests pass under `DebugAllocator`, so valid |
| `mutants` | Generated faults in valid programs from the other corpora: a free moved before a use, a duplicated free, a swapped teardown order, a returned local address, a dropped copy | A runtime fault under a page-per-allocation allocator on native x86-64 Linux. A mutant with no fault is discarded |

- **Wrong acceptances:** invalid cases with verdict `accepted`. The gate is zero from `O6` onward.
- **False rejections:** valid cases with verdict `rejected`. The gate is zero from `O7` onward.
- **Rejection rate:** invalid cases with verdict `rejected` under the right rule, over invalid cases.
- **Acceptance rate:** valid cases with verdict `accepted`, over valid cases.
- **Trusted share:** reachable function instances covered by a contract or unchecked marker, over reachable instances, reported for corpus-owned code and for `std` separately.
- **Cost:** wall time and peak resident memory with `-fownership` on, over the same compiler with it off.

### Sequence

Items run serially in this order. Each ends with the scoreboard at zero wrong acceptances.

| ID | Owns | Prereq | Acceptance |
| --- | --- | --- | --- |
| `O6` | `spike/ownership/score/`, `spike/ownership/corpora/`, corpus locks, `Makefile`, `RESULTS.md` | `O5` | The branch merges current `master`, and `test_compose.py` passes. `make ownership-score` runs checker `e77208a58` unchanged over all six corpora. Each corpus is pinned by digest. A case that cannot be translated or rooted is listed by name with its cause, and exclusions stay under 10% of a corpus. `rust-parity` and `variants` are written before any checker change. `mutants` holds at least 1,000 faulting cases. Tests show the command fails on an empty corpus, on a wrong acceptance, and on an unpinned input. `RESULTS.md` records the baseline measures and the `unproven` reasons by count. No file under `spike/ownership/air/` changes |
| `O7` | `spike/ownership/air/`, `spike/ownership/contracts/`, `spike/ownership/patches/`, `design.md` | `O6` | The export first: an unsupported identity marks its own function instance and the stream still completes, `zig test` builds export, and no scoreboard case ends on an `export:` reason. Then summaries and declared contracts per decisions 2 and 3, in the Python reference. Qualify ordered effects, receiver-specific views, dependency changes and trust provenance against the [summary migration oracle](../spike/ownership/design.md#o7-summary-application). `rg -i 'btree\|swiss\|sqlite\|intern\|array_list\|arena\|debug_allocator' checker.py` prints nothing, and `CorpusCapability` is deleted. An edit above a bound declaration keeps its contract, and an edit inside it makes its callers `unproven`. `std.ArrayList`, `stdx.intern.Pool`, and the multi-leaf `stdx.btree` are checked from their bodies. The eight clients trust at most 16 declarations, down from 31. All 112 exports keep their verdicts and spans. `variants` is 100% accepted. The `juliet` development slice reaches an 80% rejection rate and an 80% acceptance rate. No root in `bpoz-modules` ends on `budget:visits`. The full scoreboard, held-out `mutants` included, runs in under 30 minutes on one host. `score.py` and `structured_corpus.py` share one root selection and one capped process runner |
| `O8` | `spike/ownership/checker/` (Zig), `spike/ownership/patches/` | `O7` | The Zig checker library runs inside the compiler under `-fownership` and standalone over the JSONL export. Both entries give the Python reference's verdict, rule, and spans on every scoreboard case. Each difference is a named defect in one implementation, fixed there. Results are identical across fresh caches and across thread counts. A failed compilation prints no verdict. The emitted binary is byte-identical with the flag on and off. Cost is recorded, not gated |
| `O9` | `spike/ownership/checker/`, `spike/ownership/contracts/` | `O8` | Coverage in the Zig checker. The transfer function is an exhaustive `switch` over `Air.Inst.Tag`, and each tag has a rule or a named conservative effect. `std.mem.Allocator` and `std.Io` have interface contracts, and each implementation the corpora reach is checked against its interface or declared. R5 is implemented. Held-out `juliet` reaches a 99% rejection rate and a 99% acceptance rate. `rust-parity` is 100% in default mode, apart from the pairs marked strict. `bpoz-modules` reaches an 80% acceptance rate with no BPOZ source change. `mutants` holds at least 10,000 faulting cases |
| `O10` | `spike/ownership/checker/`, `spike/ownership/patches/`, `spike/ownership/README.md` | `O9` | Contracts and unchecked markers can be written in source per decision 5, and every corpus still builds and passes its tests with official 0.17.1. A body that breaks its own declared contract is rejected at the declaration, with a fixture pair. `-fownership` fails the compilation on `rejected` and on `unproven`, with a distinct exit status. A machine-readable audit lists every contract and unchecked marker a root reaches. Golden tests fix one diagnostic per rule and per `unproven` reason, each with its spans. `zig build` exposes the flag per compile step. R4 is `-fownership=strict` and passes the strict `rust-parity` pairs |
| `O11` | `spike/ownership/checker/`, `spike/ownership/patches/`, `docs/evidence.md` | `O10` | Cost on native x86-64 Linux, measured per `benchmark-checklist` on two workloads: the full BPOZ test build and the compiler's own Debug build. With the flag on, wall time and peak resident memory are each at most 1.20 times the flag-off run. With the flag off, wall time is at most 1.02 times release `9572e4f`. Under `-fincremental`, a one-function body edit re-analyzes that instance and the callers whose callee summary changed, checked by count, and the warm rebuild is at most 1.20 times the flag-off warm rebuild |
| `O12` | `big-pile-of-zig` branch `ownership-checked`, `spike/ownership/contracts/`, `RESULTS.md` | `O11` | Every BPOZ library and tool builds its tests under `-fownership` with no `rejected` and no `unproven`. This includes `apps/zxsh`: its tests and its executable build under `-fownership` with the same bar, and that executable passes `./zig build zxsh-parity`. The trusted share is at most 5% of BPOZ-owned instances and at most 15% of reached `std` instances. Each BPOZ source change is counted and classed as a defect fix, a contract, or a restructure. Each defect found is filed in BPOZ. The change is a pull request on BPOZ, and merging it is the owner's decision |
| `O13` | `patches/`, `locks/`, `docs/`, release assets, buildlib and usr pins | `O12` | Release. The compiler patches move into `patches/` as a reviewed series, and the Python reference and its tests are deleted. The candidate passes `Q2`–`Q5` on all three platforms with the flag off, against the same oracle. The scoreboard gives identical verdicts on the three native hosts and in the four optimize modes. A prerelease is published and pinned through `B1` and `U2`. On an authorized host, the `zig` installed by `sh sync tools zig` rejects `intern_destroy_invalid` and accepts `intern_growth_valid` |
| `O14` | `spike/ownership/checker/`, `spike/ownership/contracts/`, corpora | `O13` | R6 in strict mode. Thread-spawn APIs carry contracts that name what crosses to the new thread. Storage two threads reach is read-only while shared, or accessed under an identified lock or atomic protocol. `rust-parity` gains pairs for values that must not cross threads and for unsynchronized shared mutation, all passing. Mutants that remove a lock are not accepted, with `-fsanitize-thread` as the runtime oracle. A second prerelease passes the `O13` gates |

### `O7` plan

Three tracks run in parallel on branches cut from `spike/o7-stack-integration`. A lane lands by merge after `make ownership-test` and a differential replay of the captured exports.

| Track | Slices, in order | State on 2026-12-05 |
| --- | --- | --- |
| Evidence | Capture and replay for both matrices and the scoreboard; version 16 and version 17 captures; visit profile | Capture and replay landed for both matrices and the scoreboard. Both export versions are captured and archived, and replays match the baseline. Scoreboard captures are running for both versions. The visit profile landed |
| Contracts | Slice 0: every contract as data bound by declaration hash, one dispatch hook. Then: `memcpy` alias proof with one `defaultPanic` contract, `sqlite` to data, print and panic to data, allocator contracts at the vtable implementation, B-tree from its bodies, swiss by identity. Then `ArrayList` and the `mem.Allocator` wrappers from their bodies, the intern list contracts, the arena, and deleting `CorpusCapability` | Landed through swiss. B-tree insertion beyond a few entries and clearing a tree with internal nodes stay unproven (`budget:visits`, `recursive-summary`). `ArrayList(u8).deinit` is interpreted; the rest of `ArrayList` waits for export version 18 and a symbolic length. Capabilities left: `reviewed_fixtures` on `ArrayList(u8).append`, `intern_pool` on six intern list contracts |
| Summaries | S0 visit profile and S1 differential harness with a `summaries` flag; S2 record and algebra; S4 lazy input regions; S5 trace recording; S6 read-off; S7 apply; S7b precise sensitivity; S7c summaries keyed by argument shape; S8 call-graph order, cache and per-instance budget; S9 recursive families; S3 contract bridge; S11 declaration checking; S12 delete the two pattern shortcuts | S0–S2, S4–S8a and S7b landed, inert by default. S7c is running on `spike/o7-summaries` |

The corpus gates (`variants` at 100%, the `juliet` development slice at 80% and 80%, no `budget:visits` in `bpoz-modules`) are measured after each landed slice by replaying the scoreboard capture.

### Close acceptance

- The scoreboard shows zero wrong acceptances and zero false rejections on every corpus, with at least 10,000 faulting mutants.
- Held-out `juliet` is at a 99% rejection rate and a 99% acceptance rate. `rust-parity` is at 100%, and it accepts the non-lexical-lifetimes problem cases.
- All of BPOZ builds under `-fownership`, with a trusted share of at most 5% of its own instances and 15% of reached `std` instances.
- Checking costs at most 20% of wall time and peak memory, cold and after an incremental edit. With the flag off the compiler is within 2% of release `9572e4f`.
- Every rejection names its borrow, invalidation, and use in Zig source.
- The released toolchain passes the release qualification matrix on three platforms and installs through `sh sync tools zig`.

### Non-goals

Leak checking. A proof of soundness. Checking arbitrary existing Zig with no contracts or markers. A Zig grammar change. Targets and versions outside the release campaign's matrix.

### Background

- **Premise:** a borrow checker does not need Rust's syntax, because Rust checks MIR. This checker works on facts recorded during Sema: typed operands, control flow, source and cleanup context, call boundaries, and generic-instantiation identity. It does not work on emitted LLVM IR.
- **Zig semantics to respect:** constness is not a shared borrow (`stdx.btree` `getPtr(self: *const Self) ?*V`), and `*T` is not `&mut T`.
- **BorrIR (`fzakaria/borrir@5ba6b2f`) is a comparison implementation, not an oracle.** An external audit found five unsafe programs it accepts, kept as counterexample fixtures in `spike/ownership/llvm/`. Ownership facts stay in separate metadata, never in optimizer-visible attributes.

## Later

No future work is parked outside the campaigns. Any addition enters **Sequence** or a campaign table only through planning and preflight.
