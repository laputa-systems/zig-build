# Roadmap

This is the single plan for this repository: all current and future work, and the handoff for resuming it. Campaigns are sections below, and their items interleave in **Sequence**. "Resume the roadmap" means continue from **Status**.

## Status

- **State:** `active`. Milestone in progress: **x86-64 qualified (`Q2`)**. The macOS and Linux arm64 ports both build a working stage 1 (`C6` E-038, `C7` E-039, merged at `e3669e9`). Nothing is published until all three platforms pass (publication rule in **Charter**).
- **Campaign:** `zig` — owned Zig 0.17.1 toolchain with the pinned `laputa-systems/llvm-prebuilt-musl` LLVM/Clang/LLD implementation.
- **x86-64:** the milestone driver `.work/tmp/milestone-20d4005/run.sh` built, repro-checked, packaged, and extracted-smoked `20d4005` and is running `make qualify` (result in `.work/tmp/milestone-20d4005/result`, receipts beside `qualify.log`). The harness at run time is `6019652`. Its archive is superseded: `818c53c` changed the build ID and package contents (E-040), so its matrix result is development evidence for the compiler behaviour of `0019`, not the qualification of a release archive. Next: record its terminal result, then run the consumer comparison on `big-pile-of-zig@ea23499` with both compilers by exact failure name.
- **Final revision:** freeze it after the arm64 and macOS development matrices show no candidate-only failures, together with the producer revision that includes `llvm-prebuilt-musl@4d8a8df`. Then build, `make repro`, package, and qualify all three platforms at that one revision and record the digests in `qualified.lock.json` (see [release](release.md)). Evidence never transfers to differently identified bytes.
- **Linux arm64 (`Q3`):** the development matrix shows no compiler-attributable difference (E-041). Its candidate-only failures are x86_64 executables that Rosetta refuses to load, and the oracle's binaries trap the same way. Qualification of record needs an arm64 Linux host where x86_64 binaries are not executed, as on the x86-64 host where aarch64 binaries are not: OrbStack with Rosetta and QEMU emulation disabled, or another arm64 Linux machine. That choice belongs to the owner.
- **macOS arm64 (`Q4`):** the development matrix runs on `m1-max` from `09a81e8` with the E-039 stage 1 (`~/repos/laputa-systems/zig-build-darwin/.work/tmp/macos-matrix.sh`; receipts in `.work/tmp/macos-dev-matrix/{oracle,candidate}.json`, `finished` when both end). `88296d3` and `09a81e8` gave the macOS lane its own skip set (linux instead of darwin) and LLDB. Packaging and `verify` still assume ELF; they need a Mach-O path before `make qualify` can run on macOS.
- **Release (`R1`):** landed at `c6d1236`: `ci.yml`, `release.yml`, `.github/actions/build`, `scripts/release.py`, and an empty `qualified.lock.json`. Not run on GitHub yet; CI fails until `qualified.lock.json` names a published producer revision (`L5`). `actionlint` was unavailable; the YAML parses and the assembly fixtures pass, including mutation of the digest check.
- **Delivery code landed before publication:** `B1` ToolSpec at `buildlib@467441d` (wheel not published), `F1`/`S3` registration at `stuff@b5e28420`, and `U1` installer at `usr@2bcd60b4`. Stuff's owned-substitution entry for Zig waits for the first release, because the substitution rule would otherwise flag setup-zig consumers with no replacement. Open baseline reds filed in their repositories: `BLIB-10`, `STUF-137`, and `USR-153`.
- **Red / parked:** none in zig-build. `R2`, `L5`, `U2`, and the buildlib wheel wait on the publication rule.
- **`m1-max` setup:** tools in `~/.local/bin` (prepend it to `PATH` over non-interactive SSH); OrbStack Docker with native `linux/arm64`; checkouts `~/repos/laputa-systems/{zig-build,zig-build-darwin,llvm-prebuilt-musl,llvm-prebuilt-musl-darwin}`. Image `zig-build-arm64` is `FROM llvm-prebuilt-musl-build:aarch64`, `USER root`, `RUN apk add --no-cache curl gdb` (curl 8.23.0-r0, gdb 16.3-r4).
- **First command:** `cat .work/tmp/milestone-20d4005/result` locally, then `ssh m1-max 'ls ~/repos/laputa-systems/zig-build/.work/tmp/arm64-dev-matrix/'`.
- **Resume prompt:** "resume the roadmap".

## Charter

These rules bind every campaign here; a campaign section states only its departures.

- Decide and keep going. Record a decision only when a later slice depends on it.
- Within the owner's execution grant, proceed without waiting for approval. A plan does not supply missing permission. Park only what needs authority outside the grant.
- Hard stops are few: an irreversible or outside-the-repo action the grant does not cover, a boundary this roadmap forbids, or a loop that cannot check anything. Each parks the item. Pushes and publications follow the **Execution boundary** grant and the publication rule below.
- Fix an egregious problem met on the way in its own commit; a local acceptance command over 15 minutes is egregious and must be split or moved to a named milestone. Record anything else and leave it.
- Parity before optimization. Optimization, size, and polish are the last phase; until then measure and log, never gate.
- Parallel lanes own disjoint files and run in worktrees at `.work/wt/<lane>`, never `/tmp`, following the `orchestrate` worktree lifecycle. Sets that share files run serially.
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

## Later

No future work is parked outside the campaign. Any addition enters **Sequence** only through `campaign-plan` and preflight.
