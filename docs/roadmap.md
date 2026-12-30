# Roadmap

This is the single plan for this repository: all current and future work, and the handoff for resuming it. Campaigns are sections below, and their items interleave in **Sequence**. "Resume the roadmap" means continue from **Status**.

## Status

**Audit experiment finished 2026-12-22; the ownership research stays paused.** The owner allowed one experiment: can a checker find memory bugs in our Zig that the existing tests miss? The cases were 11 past fixes in big-pile-of-zig, covering about 14 bugs, chosen before any tool ran. Each tool then ran on current code.

| | Version 19 checker | Zwanzig 0.18.0 | Tests under `DebugAllocator` |
| --- | --- | --- | --- |
| Known bugs caught | 0 of the 10 fixes it could be given | 2, one of them still reported after the fix | 5 of the 5 fixes that shipped with a test |
| New bugs in current code | 1, fixed in [#91](https://github.com/joshuarli/big-pile-of-zig/pull/91) | 1 in a product, fixed in [#88](https://github.com/joshuarli/big-pile-of-zig/pull/88), and 2 in tests | Not measured |
| False alarms in current code | 0 of 2 rejections | Most of 52 findings; not every one was read in detail | Not measured |

- **Version 19's new bug is real but latent.** ZXSH's `ParallelWorker.run` left a pointer to its stack in a structure that cleanup used later. Current `std` ignores that pointer, so nothing failed. Both rejections were this bug, under R3.
- **Coverage is what limits version 19.** On current code it left unproven 1,597 of 1,728 functions in ZXSH's core and the libraries it calls, 620 of 895 in its linter, and 517 of 782 in the HTTP client. The leading reasons are unknown provenance, unsupported operations and exhausted budgets. Every function that held a known bug was unproven, or was accepted because the mistake was in its caller.
- **Not covered.** Version 19 checked the ZXSH evaluator, types and linter, the `process`, `walk` and `http` libraries, and the parts of `stdx` the HTTP client uses. It did not check the rest. One fix, `4a700361a`, no longer applies to the exported revision, so version 19 never saw that bug.
- **The exporter is larger than R1–R3 need.** By reading, stock AIR and the `InternPool` already hold every fact that decides those verdicts except where a stack slot's scope ends (`lifetime_end`). That one needs AstGen, ZIR and AIR support. Source spans, inline frames and cleanup markers serve diagnostics, and identities can be derived inside the compiler.
- **Recommendation, needing the owner.** Keep O7b paused. If it resumes, make these cases its gate: it must catch bugs in them that it misses today, not only accept more pilot code. A smaller export hook would cut maintenance but not raise coverage, so it should wait for that decision.

The 2026-12-16 decision governs everything else: O7–O14, exporter and checker changes, preview delivery and ownership gates have no active queue. Preserve branches, captures, receipts and acceptance limits; none are accepted merely by parking them. The historical next steps below are resumption evidence only. Resume them only on a new explicit owner decision naming a substantial Zig consumer and bounded scope. Ordinary Zig distribution, security and compatibility maintenance remain eligible; ZXSH parity and its existing compiler requirements remain active independently.

- **Ownership delivery staged 2026-12-12.** O1–O6 are complete; O7 is unqualified. The next commitment is a reproducible generalization checkpoint and an internal R1–R3 compiler preview on a fixed BPOZ pilot. The full O7–O14 acceptance targets remain in force for the broader product. Use the [delivery stages](#delivery-stages) and [coordination rules](#coordination-with-zxsh); ownership was planned alongside ZXSH; that research is now paused without blocking parity. Compiler work stays here on `spike/ownership` and the preserved O7/O8 branches. BPOZ supplies consumers; do not create a second checker.
- **Candidate inventory, not acceptance.** `7a703a01df` and its passing version 8 matrices are historical. The later `spike/ownership` checkpoint `6e9eea385697d3c50e9efd29db14d245cbe779b1` records version 18 matrices and a partial Zig port. Its broader scoreboard still fails: six wrong acceptances against the declared mode (five strict R4, one default R1), 5/10 development and 26/47 held-out variants accepted, and 23 trusted client declarations against O7's ceiling of 16. `spike/o7-export-v19` at `0c1b5d7cbab6c29ebc8f0479bf811552bcb79774` adds candidate facts for the lifetime and borrow gaps; it needs native qualification. The recorded 625/625 Zig-port agreement covers in-scope roots only. Reconcile these immutable candidates and their receipts before selecting the next integrated baseline; neither a focused matrix nor this inventory closes O7 or O8.
- **Linux replay checkpoint.** The historical `stdx.intern.Pool` pair replayed with checker `5c56979e72d85a1e25af51dd2a88b6c4188db5f5` and BPOZ `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`: pool growth is accepted, and use after teardown reports R1. The saved manifest refuses the newer checker `6e9eea3`; do not regenerate it to hide revision drift. The qualified checker passed 375 AIR and 34 scoreboard tests on Linux, and the pinned BPOZ Zig ran 41 checker tests, but that ordinary compiler does not implement `--ownership-export`.
- **Parked wip, 2026-12-12.** Edits left uncommitted since 2026-12-05 are pushed as unverified `wip(ownership)` commits: `spike/o7-loop-acceleration` (relational fixed point for loops that call functions), `spike/o7-summaries` (unmerged summary exits and poison shape keys) and `spike/o8-values` (declared contract effects in the Zig checker). Run and review each before integrating.
- **O7a reproducible baseline, 2026-12-12.** `spike/ownership` at `f78be0d35ca9c183f823174bc8b8f3cc5a6651f6` adds the [pilot manifest](https://github.com/laputa-systems/zig-build/blob/f78be0d35ca9c183f823174bc8b8f3cc5a6651f6/spike/ownership/pilot/v1.json) and its [replay recipe](https://github.com/laputa-systems/zig-build/blob/f78be0d35ca9c183f823174bc8b8f3cc5a6651f6/spike/ownership/pilot/README.md). The complete version 18 bundle (96 fixture and 16 client exports with both native receipts) survived in threadripper's exporter worktree. Verified private copies are at `~/.local/share/campaign-archives/zig-build/2026-12-05/capture-v18.tar` on Lisa and the coordinator Mac, SHA-256 `efb52b41f2b0454782592d491edff5bf78216cf2d756cd1e83193887905c07a0`; the archived Stage 1 is `bca0c499…`. The recipe passed on the coordinator Mac for the recorded checker `7107467` and the candidate `6e9eea3`. All 112 exports matched their receipts. The candidate corrects one historical wrong acceptance (`escape/callback_context_invalid.main` now rejects under R3) and otherwise preserves every verdict, rule and span. In the pilot, all six valid cases are accepted and all six invalid ones reject under R1. Trust stays at 23 client declarations against the ceiling of 16. The variants and rust-parity scoreboard captures are not in this bundle, so 5/10 development and 26/47 held-out variants remain the recorded result.
- **O7b facts, 2026-12-12.** Lisa built the version 19 Stage 1 from `spike/o7-export-v19` (`0c1b5d7c`) offline in 21 minutes, SHA-256 `b9c5866b…`, preserved on Lisa as `stage1-v19-b9c5866b`. `spike/ownership` at `d8410abf9f338b0498c9cd0e790625cda72bbab5` adds the [version 2 manifest and comparison recipe](https://github.com/laputa-systems/zig-build/blob/d8410abf9f338b0498c9cd0e790625cda72bbab5/spike/ownership/pilot/v2.md). The new bundle is `capture-v19.tar` next to v18 on both hosts, SHA-256 `5551ffd685e7561258b763f296fff3f4a5a8c3145e7b2b2719df654a0f76fa4f`. Against the v18 candidate replay, all 112 exports kept their roots, verdicts, trusted declarations and unproven reasons. Two cases gained a correct R1 diagnostic alongside their R3 (`escape/callback_context_invalid` and `escape/stack_invalid`), with no regressions or unresolved differences. The focused scorer shows that v19 fixes the default R1 block-scope wrong acceptance; the five strict R4 wrong acceptances remain mandatory controls. Client trust is still 23 against 16. The coordinator Mac reran both recipes end to end with exit 0.
- **Next ownership gate: O7b core.** Make the multi-leaf pilot body-derived: reusable summaries instead of named-API branches or corpus permissions, the independent client passing without a special case, and trust brought under the ceiling. Keep the five strict R4 failures and every existing negative control.

This default-branch roadmap governs current scope and scheduling. Before resuming
a preserved implementation branch, reconcile its roadmap with this one while
retaining its implementation, design work and receipts. Historical branch notes
that pause ZXSH or name an older "next" gate do not override the current stages.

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
| `Z0` | P0 ground | zig-build: `AGENTS.md`, `docs/roadmap.md`, `work/tickets/`, `docs/evidence.md`, `.gitignore`, `.git/info/exclude`, git remote | — | `gh repo view laputa-systems/zig-build --json nameWithOwner` returns the repo and `git remote get-url origin` matches; every named repo is refreshed and its `AGENTS.md` read before editing, with Stuff's `docs/build-repos.md`, `docs/zig-standard.md`, `docs/fleet.md`, `docs/tagging.md` and relevant policies plus usr's `docs/sync.md`, `tools/sync/{main,installer}.py`, `tools/sync/tools.lock.json` and `owned-tools.md` read; evidence table has host/backend/stage/artifact/consumer columns and a measured loop timing; the TODO backlog is initialized with usr's `todo` tooling and node-build is read as the simpler release example, python-build for provenance/consumer patterns, buildlib for shared machinery, without importing their unrelated campaigns |
| `L1` | P1 parity | llvm-prebuilt-musl: `cmake/`, `scripts/package.sh`, `tests/`, `docs/validation.md` | `Z0` | `make test` passes new package-shape and installed-SDK compile/link fixtures for both Linux targets (the `libclang` C API and `lld` executable do not substitute for Clang's internal C++ API or LLD libraries), and an ABI-consistency check covers compiler flags, libc++, libc++abi, libunwind, compiler-rt, exception/RTTI, allocator and compression libraries with no host libstdc++/GNU runtime in the Linux bridge; full `make build && make verify` is a milestone |
| `L2` | P1 parity | llvm-prebuilt-musl: `Makefile`, `cmake/`, `scripts/build-darwin.sh`, `scripts/package.sh`, `tests/`, `docs/design.md` | `Z0` | on `m1-max` (macOS arm64), `make build TARGET=aarch64-apple-darwin && make verify TARGET=aarch64-apple-darwin` produces Mach-O compiler and `-dev` archives that link only libSystem and the OS libc++, with the SDK version and deployment target recorded in the manifest; Linux packages unchanged |
| `L3` | P1 parity | llvm-prebuilt-musl: `cmake/`, `patches/`, `tests/`, `docs/design.md` | `L1` | target inventory matches the enabled set and an excluded-target fixture yields a clear diagnostic with no unresolved symbol or false success |
| `L4` | P1 hardening | llvm-prebuilt-musl: `cmake/llvm-musl-distribution.cmake`, `patches/`, `work/tickets/` (LLVM-1) | `L1` | rebuilt runtimes have no absolute build paths and no frame-registration imports; consumer audit passes; `make verify` milestone |
| `L5` | P1 release | llvm-prebuilt-musl: `.github/workflows/release.yml`, `README.md`; zig-build: `locks/` | `L1`,`L2`,`L3`,`L4`, publication rule | one published `release-<sha>` carries all three targets' compiler and `-dev` assets with matching manifests and `SHA256SUMS`; the release workflow change and a dry run land earlier; zig-build lock pins exact tag, asset names, sizes, digests |
| `C1` | P1 parity | zig-build: `sources.lock.json`, `.zig-version`, `build.zig.zon`, `patches/`, `docs/source-identity.md` | `Z0` | source archive digest and peeled commit verified against the 0.17.1 tag object; upstream attribution and licenses preserved; `.zig-version` is exactly `0.17.1`; patch series applies with zero fuzz |
| `C2` | P1 parity | zig-build: `patches/`, `tests/` | `C1`,`L5` | each LLVM 23 compatibility patch is separately reviewable with a regression test; aggregate functional build passes with the owned SDK |
| `C3` | P1 parity | zig-build: `Makefile`, `cmake/`, `scripts/`, `locks/` | `L5`,`C1` | `make fetch` verifies every lock; build uses explicit owned paths for CMake, Gluon/Ninja, Python and LLVM with a captured link-input receipt naming the pinned producer; a dependency table separates LLVM used to build Zig, LLVM linked into Zig, and the libc/compiler-rt/libc++ sources Zig uses for user programs |
| `C4` | P1 parity | zig-build: `scripts/`, `docs/bootstrap.md` | `C2`,`C3` | native two-stage bootstrap milestone: candidate rebuilds itself with the same backend from a clean checkout with no global Zig; stage identities and packaged stage recorded |
| `C5` | P1 parity | zig-build: compiler help/provenance patches, `tests/`, `docs/provenance.md` | `C4` | `zig version` is `0.17.1\n`; packaged `--help` carries the exact footer; machine identity and `zig env` resolve as valid machine-readable output; two builds sharing the version do not reuse compiler caches |
| `C6` | P1 parity | zig-build: `scripts/`, `Makefile`, `docs/bootstrap.md` | `C5`, aarch64 Linux producer build | [build tooling](../scripts/build.xsh), packaging, and qualification accept `aarch64-linux-musl` on an arm64 Linux host; a stage 1 build in the producer's arm64 container on `m1-max` reports `0.17.1` with no ELF interpreter or dynamic dependency |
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
6. **CPU/OS baseline.** `-O3 -DNDEBUG`, built for the fleet CPU floor (see [the bootstrap CPU floor](bootstrap.md#cpu-floor)) and never for `-march=native` or native CPU tuning, consistent with the owned producer. Linux binaries statically linked with musl so they run on glibc hosts without a system musl loader; verify ELF interpreter/dependencies, not the suffix. The build machine, host running Zig, and compilation target are recorded separately. macOS deployment target and Apple SDK are recorded by `L2` from the actual build. Reversal: owner sets a higher baseline.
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

- `laputa-systems/llvm-prebuilt-musl@0f53cf4d70cd763315fac18edadff298453c0542` (local `../`): `AGENTS.md`, `sources.lock.json` (LLVM 23.1.5), `README.md` (dev package contents), `cmake/llvm-musl-distribution.cmake:25` (`X86;AArch64;BPF`), `work/tickets/` (LLVM-1), `patches/0002-clang-primary-help-footer.patch`.
- `laputa-systems/buildlib@4ed2e0a1e0a5d23911ffccdd97349d30a7885f01`: `src/buildlib/tools.py` (`ToolSpec` fields and `TOOLS`).
- `laputa-systems/stuff@4eac20aa3ae558e3cadd6f8d87494455b687e0f4`: `repomod/buildlib_pins.py` (`TOOLS_LOCK_TOOLS`).
- `joshuarli/usr@f7fc582e526bf2858758c81c6faaa78cb0416df4`: `docs/sync.md`, `tools/sync/installer.py`, `tools/sync/tools.lock.json` (three target triples per asset).
- Codeberg `ziglang/zig` tag `0.17.1` → peeled commit `be248cc1fdc3cc654f9ec8ba68514bcb93b204fe`.
- Stuff `docs/zig-standard.md` Z1–Z6 apply if `zig-build` is catalogued `zig`: exactly `0.17.1` in `.zig-version` and `minimum_zig_version`, no formatter gate, immutable dependency URLs with `.hash`, and a fixed documented optimize mode/target/CPU baseline for every published artifact.
- `joshuarli/big-pile-of-zig` is **private** on `main` and builds/tests only through `./zig` (`docs/commands.md`); its consumer gate in `Q2` needs authenticated access and compiler injection through that wrapper.
- Node-build's fast controller gate (`make controller-test`) and buildlib's `make test`/`make lint` (7.5 s / under 1 s warm) are the loop examples; expense is kept in explicit, resumable native build milestones.
- The draft's requirements are mapped into **Decisions**, **Sequence**, and **Acceptance** above. The ChatGPT shared-library link to the original prompt is non-durable and superseded by this roadmap; no requirement was dropped in preflight.

## Campaign: ownership-checked Zig

The owner started this work as a research spike during the release campaign. `O1`–`O6` are complete. On 2026-12-02 the owner set the broad end state below. On 2026-12-12 the owner authorized staged delivery: first establish generalization and deliver a useful internal compiler preview on a fixed consumer scope, then expand toward the full product. "Resume the ownership campaign" follows **Status** and the delivery stages below. "Finish the ownership campaign" still requires `O6` through `O14` and **Close acceptance**; a preview does not close those milestones. Work continues on `spike/ownership`, with files under `spike/ownership/` until `O13`.

### Goal

An owned Zig 0.17.1 toolchain with a `-fownership` flag that checks the lifetime, allocation and initialization properties listed below at compile time. Accepted code satisfies those properties under the documented model and its listed contracts; unsupported cases fail closed. Contracts and unchecked boundaries are explicit and counted. This is a scoped property guarantee, not a claim to prevent every kind of undefined behavior. The full product costs at most 20% of compile time and memory, is qualified and released, and installs through `sh sync tools zig`.

### First product contract

The first useful deliverable is an **internal, experimental R1–R3 preview** on
native x86-64 Linux in Debug mode, using a single-threaded pilot. A developer
enables checking for a selected compile step, receives a source diagnostic when
the build is blocked, and can inspect a machine-readable report of the checked
roots and trusted boundaries.
Both `rejected` and `unproven` block that checked build. The source remains valid
ordinary Zig 0.17.1; annotations and contracts use ordinary Zig or declared
sidecar data. The installed compiler and consumer pins remain unchanged during
the preview. It is a source/candidate-build and CI deliverable, not a published
prerelease or an assertion of O13 qualification.

The preview reports its profile and enabled rules explicitly. It makes no R5
initialization claim until O9 qualifies that capability, and no strict R4 or R6
claim without their own acceptance. Preserve all existing strict controls while
developing the default core; removing a rule from a preview's advertised scope
does not turn that rule's known failures into passes or qualify the full mode.
Unknown pointer provenance still blocks R1–R3 checking. Bounds, null, integer,
alignment and other properties outside the stated rules remain subject to Zig's
semantics, safety configuration and the declared trust boundary.

**Pilot inventory.** Begin at BPOZ
`391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`, preserving existing replay identities.
Cover `std.ArrayList`, `stdx.intern.Pool` and multi-leaf `stdx.btree`, retaining the
existing SQLite client pairs as explicit foreign-library boundary cases. O7a
records the exact source cases, generic instances, compilation roots, imported
closure, target, mode and contracts in a versioned pilot manifest. Retain valid
and invalid pairs and variations in element types, element counts and call order.
An independently authored client of a supported API must be checked without a
new checker special case or a larger trusted boundary. Changes to the inventory
require a versioned explanation and comparison against its previous contents.

This pilot does not require all BPOZ libraries/tools or `apps/zxsh` to pass, and
it does not depend on ZXSH parity completion. Later O12 adoption covers every
library and tool in its separately frozen inventory. O12-ZXSH retains the
implementation branch's existing requirement to check the pinned application's
tests and executable and run its parity gate before O13. That is qualification
of a fixed ZXSH revision, not a dependency on finishing every XSH feature first.
Other application expansions must identify their roots and acceptance gates.
Results cover the declared instantiated builds, not every possible future use
of a public generic API.

### Delivery stages

The added substeps make the next commitment reviewable. They do not lower the
existing numerical O7–O14 gates or mark any implementation work complete.

| Stage | Deliverable | Done when |
| --- | --- | --- |
| `O7a` — product contract and reproducible baseline | Versioned pilot/profile manifest, candidate identity and complete replay bundle | One report names the compiler binary and patches, checker, contracts, BPOZ pin, roots, targets, modes and budgets. All recorded fixture/client exports and receipts are present, verified and replayable on a fresh executor with the pinned tools. Missing input is a failure, not an exclusion. Preserve archived baseline verdicts, rules and spans immutably; classify candidate differences without rewriting the original receipt or requiring a candidate to retain a known wrong verdict. Record a durable location and digest for captures so a private directory on one host is not the only recovery path. |
| `O7b` — generalized lifetime core | Body-derived results and reusable summaries on the fixed pilot | Every valid case in the fixed R1–R3 pilot is accepted and every invalid one is rejected under the right rule, with no unproven result or known wrong acceptance in that inventory. Do not shrink the inventory or mark a failing pilot case unsupported to pass. The selected compiler supplies complete lifetime facts. No pilot result depends on corpus-hash permissions or named-API branches in the checker; real opaque boundaries remain declared and audited. The independent client passes without a special case or extra trust. Measure summary reuse, fallbacks, visits, wall time and peak memory as the pilot grows; inspect remaining limitations before widening scope. |
| `O7c` — full O7 qualification | Complete scoreboard and explicit O7 gate report | Every requirement in the O7 row below passes on one immutable candidate, including 112 verdict/span controls, the 16-declaration ceiling, 100% variants, 80% development Juliet acceptance and rejection, no BPOZ root ending on `budget:visits`, and the under-30-minute full scoreboard. Enforce the milestone profile explicitly; a green generic scorer exit or a familiar client pair is insufficient. Only this substep closes O7. |
| `O8a` — integrated developer preview | Compiler and standalone entries for the fixed R1–R3 pilot, usable in a selected CI build | After O7b, both entries match the reference for every pilot root; rejected/unproven builds fail with a nonzero status and a compiler failure emits no accepted certificate. Pilot results agree across fresh caches and emitted binaries are byte-identical with checking on and off. Diagnostics and the audit expose source sites, reasons, contracts and unchecked boundaries. Exercise the proposed annotation workflow on a real consumer; retain ordinary-compiler source compatibility. Report measured cost and supported features. This may proceed while unrelated O7c corpus gaps remain, but cannot advertise full parity, publish artifacts, change pins, or close O8. |
| `O8`–`O13` — full product | Complete native checker, R5 and strict R4 qualification, broad library/tool adoption and release | The original sequence and all coverage, trust, cost and three-platform qualification gates pass. Bring the preview's proven diagnostics and contract workflow forward into O10; do not build a second interface. O13 is the first published ownership toolchain and retains its existing prerequisites. |
| `O14` — concurrency extension | A separately qualified strict-mode race-safety capability and second release | The thread-sharing, lock/atomic protocol, negative controls and release gates in O14 pass. This capability is not required for the R1–R3 preview or O13 release and must not be implied by either. |

O7a and O7b establish feasibility before broad adoption. If unfamiliar clients
still demand checker special cases, trust grows to cover ordinary visible
bodies, or summary reuse does not improve scaling, apply the existing two-attempt
stop rule to that slice and record its cause and retry condition. Do not expand
the consumer scope or begin full-BPOZ migration to compensate. The owner can
revise a gate explicitly; a preview label cannot silently relax one.

All existing R1–R3 negative regressions, including the recorded default R1
wrong acceptance, remain mandatory safety controls independent of the chosen
consumer pilot. A known violation of an advertised rule blocks that preview.
Unsupported operations must produce `unproven` or an explicit declared boundary,
never an implicit `accepted` verdict because they are outside the documentation's
scope. Preserve strict-mode controls and report their status separately.

### Coordination with ZXSH

Run ownership alongside the [ZXSH campaign](https://github.com/joshuarli/big-pile-of-zig/blob/main/docs/roadmap.md#zig-ownership-consumer-lane).
The dependency is a pinned BPOZ consumer snapshot, not a finished XSH port. Keep
ZXSH as the primary consumer-delivery lane and ownership as one bounded analysis
and integration lane. Coordinate on shared resources and interfaces rather than
waiting for global completion of either campaign.

- Use separate worktrees, compiler artifacts, local/global caches, manifests and
  gates. Ownership results do not change ZXSH's oracle, ratchets or milestones;
  XSH ownership parity does not qualify the Zig checker.
- Freeze ownership's consumer revision while ZXSH advances. Queue shared library,
  build or API edits behind the relevant ZXSH slice, then replay the ownership
  pilot and run the affected consumer gates before an explicit pin advance.
  Adopt checking one dependency closure at a time after its checker gate passes.
- Prefer cloud capacity for checker development, unit tests, contract data and
  replay of verified captures. Reference/replay changes with an unchanged exporter
  can reuse existing captures. Changes to the integrated Zig checker require an
  affected compiler rebuild, but not fresh captures if the exported facts and
  consumer inputs are unchanged. Changed exporter facts or consumer inputs need
  corresponding native Linux captures; platform/release qualification still needs its specified
  native hosts. Record an unavailable input or executor and continue independent
  work; do not claim the blocked gate passed or substitute emulation for native
  qualification.
- Give ZXSH priority when both need the same native capacity. Use one owner for
  native ownership jobs and the selected recipe's explicit memory/CPU limits;
  do not overlap a heavy ownership build with a heavy ZXSH qualification on the
  same constrained host. Recover and replay existing evidence before scheduling
  a rebuild. Pause the competing operation rather than the whole campaign.

At each ownership stage, report candidate identities, pilot build acceptance,
known wrong acceptances, unproven reasons, trust and cost, plus the next smallest
gate. This keeps the lane useful without making it a dependency of ZXSH delivery.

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
7. **Gates measure held-out program families.** The historical scoreboard splits by case-name hash; retain those records under their original corpus identity. Before claiming independent generalization, version a split by parent/template family so valid/invalid twins and sibling mutations stay together, and reserve an independently selected consumer. Record the new baseline beside the historical one; do not relabel old results or discard difficult cases. While changing the checker, read held-out results as counts and reason codes only, never as case sources. Use a fresh sealed family set for final evaluation after repeated development feedback.
8. **Thresholds belong to the owner.** A numeric gate in this section changes only by an owner decision recorded here. A gate that fails twice parks its item with the cause, per the Charter.

### Scoreboard

`make ownership-score` runs one checker revision over the corpora below, writes one record per case, and prints these measures. Later items gate on them.

| Corpus | Contents | Ground truth |
| --- | --- | --- |
| `fixtures`, `clients` | The 48 fixtures and eight clients | Declared expectations |
| `variants` | Mechanical edits of each valid client that keep it valid: element types, element counts, call order | Expected valid from the intended transformation and clean runtime; adjudicate a finding before changing the label |
| `juliet` | Every C case of NIST Juliet 1.3 for CWE-415, 416, 562, 590, and 761, translated by the owned compiler's `translate-c` | `bad` functions are invalid, `good` functions valid |
| `rust-parity` | Zig analogs of the rustc error-index examples for E0381, E0382, E0499, E0502, E0503, E0505, E0506, E0515, E0597, E0713, and E0716, in valid and invalid pairs, plus the four problem cases of the non-lexical-lifetimes RFC | Declared, with rustc's verdict recorded beside each |
| `bpoz-modules` | Every library under pinned `big-pile-of-zig` `libs/`, built as its test executable, with every function instance of the library's own files as a root | Expected valid consumer code; passing `DebugAllocator` tests is supporting evidence, not an all-path proof |
| `mutants` | Generated faults in valid programs from the other corpora: a free moved before a use, a duplicated free, a swapped teardown order, a returned local address, a dropped copy | A runtime fault under a page-per-allocation allocator on native x86-64 Linux. A mutant with no fault is discarded |

- **Wrong acceptances:** invalid cases with verdict `accepted`. The gate is zero from `O6` onward.
- **False rejections:** valid cases with verdict `rejected`. The gate is zero from `O7` onward.
- **Rejection rate:** invalid cases with verdict `rejected` under the right rule, over invalid cases.
- **Acceptance rate:** valid cases with verdict `accepted`, over valid cases.
- **Valid builds blocked:** expected-valid cases with `rejected` or `unproven`, over expected-valid cases, split by rule, missing effect, unsupported operation and budget. Lead product-readiness reports with acceptance and blocked-build rates; zero false rejections alone does not mean valid code builds.
- **Trusted share:** reachable function instances covered by a contract or unchecked marker, over reachable instances, reported for corpus-owned code and for `std` separately.
- **Cost:** wall time and peak resident memory with `-fownership` on, over the same compiler with it off.

Report rates per rule, semantic feature and family as well as pooled totals;
large mutation counts do not substitute for coverage. Publish a trust inventory
alongside the percentage: declaration identity, promised effects, assumed versus
body-checked status, and affected roots. One allocator or foreign-library contract
can carry more responsibility than many checked instances.

Adjudicate a finding in an expected-valid consumer as a consumer defect, checker
defect or unsupported boundary. Version any corrected label with the evidence;
retain a confirmed consumer defect as a negative regression and file its fix in
BPOZ. Do not suppress a real finding merely because runtime tests passed.

Implement explicit machine-readable milestone profiles for the existing numeric
and semantic gates. A report names its selected profile and corpus digest and
fails if a required measure or input is missing. The generic scorer's exit code
is not O7/O9 qualification. Separately report changed labels, exclusions and
family splits, preserving comparable historical results.

### Sequence

Full-product items retain this order and their existing gates. The delivery
stages above permit the bounded O8a preview after O7b while O7c completes; this
does not satisfy O8's O7 prerequisite. Each completed item ends with the
scoreboard at zero wrong acceptances under its declared mode and scope. Known
failures outside a preview's scope remain visible and block the applicable full
milestone. Early cost measurements guide feasibility; O11's numeric gates stay
unchanged.

| ID | Owns | Prereq | Acceptance |
| --- | --- | --- | --- |
| `O6` | `spike/ownership/score/`, `spike/ownership/corpora/`, corpus locks, `Makefile`, `RESULTS.md` | `O5` | The branch merges current `master`, and `test_compose.py` passes. `make ownership-score` runs checker `e77208a58` unchanged over all six corpora. Each corpus is pinned by digest. A case that cannot be translated or rooted is listed by name with its cause, and exclusions stay under 10% of a corpus. `rust-parity` and `variants` are written before any checker change. `mutants` holds at least 1,000 faulting cases. Tests show the command fails on an empty corpus, on a wrong acceptance, and on an unpinned input. `RESULTS.md` records the baseline measures and the `unproven` reasons by count. No file under `spike/ownership/air/` changes |
| `O7` | `spike/ownership/air/`, `spike/ownership/contracts/`, `spike/ownership/patches/`, `design.md` | `O6` | The export first: an unsupported identity marks its own function instance and the stream still completes, `zig test` builds export, and no scoreboard case ends on an `export:` reason. Then summaries and declared contracts per decisions 2 and 3, in the Python reference. Retain the implementation branch's qualification of ordered effects, receiver-specific views, dependency changes and trust provenance against the [summary migration oracle](https://github.com/laputa-systems/zig-build/blob/6e9eea385697d3c50e9efd29db14d245cbe779b1/spike/ownership/design.md#o7-summary-application). `rg -i 'btree\|swiss\|sqlite\|intern\|array_list\|arena\|debug_allocator' checker.py` prints nothing, and `CorpusCapability` is deleted. An edit above a bound declaration keeps its contract, and an edit inside it makes its callers `unproven`. `std.ArrayList`, `stdx.intern.Pool`, and the multi-leaf `stdx.btree` are checked from their bodies. The eight clients trust at most 16 declarations, down from 31. All 112 exports keep their verdicts and spans. `variants` is 100% accepted. The `juliet` development slice reaches an 80% rejection rate and an 80% acceptance rate. No root in `bpoz-modules` ends on `budget:visits`. The full scoreboard, held-out `mutants` included, runs in under 30 minutes on one host. `score.py` and `structured_corpus.py` share one root selection and one capped process runner |
| `O8` | `spike/ownership/checker/` (Zig), `spike/ownership/patches/` | `O7` | The Zig checker library runs inside the compiler under `-fownership` and standalone over the JSONL export. Both entries give the Python reference's verdict, rule, and spans on every scoreboard case. Each difference is a named defect in one implementation, fixed there. Results are identical across fresh caches and across thread counts. A failed compilation prints no verdict. The emitted binary is byte-identical with the flag on and off. Cost is recorded, not gated |
| `O9` | `spike/ownership/checker/`, `spike/ownership/contracts/` | `O8` | Coverage in the Zig checker. The transfer function is an exhaustive `switch` over `Air.Inst.Tag`, and each tag has a rule or a named conservative effect. `std.mem.Allocator` and `std.Io` have interface contracts, and each implementation the corpora reach is checked against its interface or declared. R5 is implemented. Held-out `juliet` reaches a 99% rejection rate and a 99% acceptance rate. `rust-parity` is 100% in default mode, apart from the pairs marked strict. `bpoz-modules` reaches an 80% acceptance rate with no BPOZ source change. `mutants` holds at least 10,000 faulting cases |
| `O10` | `spike/ownership/checker/`, `spike/ownership/patches/`, `spike/ownership/README.md` | `O9` | Contracts and unchecked markers can be written in source per decision 5, and every corpus still builds and passes its tests with official 0.17.1. A body that breaks its own declared contract is rejected at the declaration, with a fixture pair. `-fownership` fails the compilation on `rejected` and on `unproven`, with a distinct exit status. A machine-readable audit lists every contract and unchecked marker a root reaches. Golden tests fix one diagnostic per rule and per `unproven` reason, each with its spans. `zig build` exposes the flag per compile step. R4 is `-fownership=strict` and passes the strict `rust-parity` pairs |
| `O11` | `spike/ownership/checker/`, `spike/ownership/patches/`, `docs/evidence.md` | `O10` | Cost on native x86-64 Linux, measured per `benchmark-checklist` on two workloads: the full BPOZ test build and the compiler's own Debug build. With the flag on, wall time and peak resident memory are each at most 1.20 times the flag-off run. With the flag off, wall time is at most 1.02 times release `9572e4f`. Under `-fincremental`, a one-function body edit re-analyzes that instance and the callers whose callee summary changed, checked by count, and the warm rebuild is at most 1.20 times the flag-off warm rebuild |
| `O12` | `big-pile-of-zig` branch `ownership-checked`, `spike/ownership/contracts/`, `RESULTS.md` | `O11` | Freeze the BPOZ revision and complete library/tool inventory, roots, generic instances, targets and configurations before adoption; every library and tool in that inventory builds its tests under `-fownership` with no `rejected` and no `unproven`. Do not remove a difficult library/tool to close the gate. Retain the existing application requirement in O12-ZXSH; neither adoption gate is a preview prerequisite. The trusted share is at most 5% of BPOZ-owned instances and at most 15% of reached `std` instances. Each BPOZ source change is counted and classed as a defect fix, a contract, or a restructure. Each defect found is filed in BPOZ. The change is a pull request on BPOZ, and merging it is the owner's decision |
| `O12-ZXSH` | `apps/zxsh` in the pinned BPOZ adoption inventory, `RESULTS.md` | `O11`, fixed ZXSH dependency closure | Preserve the implementation branch's application gate: the pinned `apps/zxsh` tests and executable build under `-fownership` with no `rejected` or `unproven`, and that executable passes `./zig build zxsh-parity` against its declared oracle and ratchets. Apply O12's trust and source-change accounting. This gates O13, not the preview or ongoing ownership research, and does not require completion of later ZXSH feature milestones. |
| `O13` | `patches/`, `locks/`, `docs/`, release assets, buildlib and usr pins | `O12`, `O12-ZXSH` | Release. The compiler patches move into `patches/` as a reviewed series, and the Python reference and its tests are deleted. The candidate passes `Q2`–`Q5` on all three platforms with the flag off, against the same oracle. The scoreboard gives identical verdicts on the three native hosts and in the four optimize modes. A prerelease is published and pinned through `B1` and `U2`. On an authorized host, the `zig` installed by `sh sync tools zig` rejects `intern_destroy_invalid` and accepts `intern_growth_valid` |
| `O14` | `spike/ownership/checker/`, `spike/ownership/contracts/`, corpora | `O13` | R6 in strict mode. Thread-spawn APIs carry contracts that name what crosses to the new thread. Storage two threads reach is read-only while shared, or accessed under an identified lock or atomic protocol. `rust-parity` gains pairs for values that must not cross threads and for unsynchronized shared mutation, all passing. Mutants that remove a lock are not accepted, with `-fsanitize-thread` as the runtime oracle. A second prerelease passes the `O13` gates |

### Close acceptance

These are full-campaign requirements, not the internal preview's completion
criteria. R4 and R6 remain separately advertised capabilities; the O10 and O14
checks that qualify them are unchanged.

- The scoreboard shows zero wrong acceptances and zero false rejections on every corpus, with at least 10,000 faulting mutants.
- Held-out `juliet` is at a 99% rejection rate and a 99% acceptance rate. `rust-parity` is at 100%, and it accepts the non-lexical-lifetimes problem cases.
- Every BPOZ library and tool in O12's complete pinned inventory and the O12-ZXSH application build under `-fownership`, with a trusted share of at most 5% of their own instances and 15% of reached `std` instances. Name other applications and uninstantiated configurations separately rather than describing this as all possible BPOZ code.
- Checking costs at most 20% of wall time and peak memory, cold and after an incremental edit. With the flag off the compiler is within 2% of release `9572e4f`.
- Every rejection names its borrow, invalidation, and use in Zig source.
- The released toolchain passes the release qualification matrix on three platforms and installs through `sh sync tools zig`.

### Non-goals

Leak checking. A proof of soundness. Checking arbitrary existing Zig with no contracts or markers. A Zig grammar change. Targets and versions outside the release campaign's matrix.

### Background

- **Premise:** a borrow checker does not need Rust's syntax, because Rust checks MIR. This checker works on facts recorded during Sema: typed operands, control flow, source and cleanup context, call boundaries, and generic-instantiation identity. It does not work on emitted LLVM IR.
- **Zig semantics to respect:** constness is not a shared borrow (`stdx.btree` `getPtr(self: *const Self) ?*V`), and `*T` is not `&mut T`.
- **BorrIR (`fzakaria/borrir@5ba6b2f`) is a comparison implementation, not an oracle.** An external audit found five unsafe programs it accepts, kept as counterexample fixtures in `spike/ownership/llvm/`. Ownership facts stay in separate metadata, never in optimizer-visible attributes.

### Recovery of historical checkpoints

This is the retained recovery record for the earlier version 16/17 integration
attempts and December 3 archives. Its descriptions of "next", "production" and
host state apply to those checkpoints, not the current candidate. Preserve the
commands and receipts for comparison; use **Status** to select current work and
verify host/input availability before running an archived recipe. The newer
version 18 capture locations and version 19 qualification requirement are above.

- **First gate.** Read the native receipts on Lisa with `ssh Lisa 'ls -R ~/.local/share/campaign-archives/zig-build/2026-12-03'`. Compare all 96 fixture and 16 client verdicts, rules and source spans against the saved native baseline in both modes. A partial run needs the missing exports rerun. The full history of controls and reproduction commands is in `git show 37039374b2:docs/roadmap.md`.
- **Rebuild order on Lisa.** From the repository root run `git worktree add --detach .work/wt/native16 77799a89b9 && cd .work/wt/native16 && mkdir -p .work/tmp`. In the pinned offline Linux build container with 10 GiB RAM and zero swap, run `python3.15 -B spike/ownership/build.py "$LLVM_RELEASE_DIR" --patched --stage1-only --maxrss 9663676416`. Use LLVM SDK producer `79a87118ebaa6b68726504cd2e65522c18da149d` and the printed Stage 1 executable as `OWNERSHIP_ZIG`. Follow `spike/ownership/build-entry.md` on that branch for the release inputs. Keep binary-emitting Zig commands on native Linux.
- **Matrix commands.** With BPOZ at `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa` and each process capped at 4 GiB, run `python3.15 -B spike/ownership/air/structured_corpus.py fixtures --compiler "$OWNERSHIP_ZIG" --check` and `python3.15 -B spike/ownership/air/structured_corpus.py clients --compiler "$OWNERSHIP_ZIG" --bpoz "$BPOZ" --check`. Compare the JSON records using the saved `compare.jaq`. Version 16 Stage 1 passed both focused controls, executable SHA-256 `2d7a36631b791c610e2651fc9f2951d17aa5d6666579786ca38142a7496a6ec3`.
- **Qualification order.** Start with `spike/o7-native-integration`, then rebuild and qualify `spike/o7-byte-count` using the same recipe. The latter removed the Row.dupe contract. All 16 version 17 development client exports matched the baseline, with 25 distinct trusted declarations across eight stripped clients in each mode. The O7 ceiling is 16. `spike/o7-enum-membership` and `spike/o7-declared-barrier` await full comparisons. The latter passed four pointer-barrier fixture exports.
- **Next checker slice.** `spike/o7-empty-slice` at `a3c115e872` has the empty byte-slice reconstruction and its focused Python regression. Inspect the eight container fixture comparisons, run the AIR and scorer suites, and review before integrating. The list destructor contract is still enabled in production. The other O7 candidate branches preserve prerequisite commits. Their names and tips are in `git show origin/archive/ownership-scratch:README.md`. Keep the `spike/o4-*` branches for producer and oracle history.
- **Remote attempts at winddown.** Lisa retained the version 17 build (`zig-o7-byte-native-0cbb913`), version 16 fixture matrices (`wise_dijkstra`, `zig-o7-owned-13ae34a-fixtures`), client replays (`zig-o7-enum-64f26d0-clients`, `zig-o7-declared-6c57f6e-clients`), container fixtures (`zig-o7-empty-slice-containers`) and scoreboard (`zig-o7-fe84496-{dev,juliet,mutants}`). The receipt directory above holds the baseline, growing reports, build log and score outputs as they finish. Resume native qualification and deferred timing explicitly after checking those results.
- **Recovery.** Coordinator scratch was removed on 2026-12-03. Both the coordinator Mac and Lisa use `~/.local/share/campaign-archives/zig-build/2026-12-03` for their respective private archives. On the Mac, `shasum -a 256 -c ~/.local/share/campaign-archives/zig-build/2026-12-03/SHA256` verifies the compressed snapshot; use `tar -xf ~/.local/share/campaign-archives/zig-build/2026-12-03/scratch.tar.zst .work/tmp/o7-contract-study` to recover diagnostic inputs if needed. Recreate checkouts from the pushed branches. The archive branch contains the portable replay probes. O8–O14 remain open.

## Later

No future work is parked outside the campaigns. Any addition enters **Sequence** or a campaign table only through planning and preflight.
