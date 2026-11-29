# Roadmap

This is the single plan for this repository: all current and future work, and the handoff for resuming it. Campaigns are sections below, and their items interleave in **Sequence**. "Resume the roadmap" means continue from **Status**.

## Status

- **State:** `active`; local Linux x86-64 work is wrapped up and pushed. The remaining gates are parked below with their causes.
- **Campaign:** `zig` — owned Zig 0.17.1 toolchain with the pinned `laputa-systems/llvm-prebuilt-musl` LLVM/Clang/LLD implementation.
- **Local x86-64 result:** the `ebdbf07` archive rebuilds itself, matches an independent rebuild and two deterministic repacks byte for byte, passes the runtime and provenance scans, and passes extracted smoke on Alpine and Debian (E-033). All 301 image unit tests pass with that exact archive. The consumer's static check passes with both the bundled compiler and the owned archive, and the loopback DNS counter race reproduces on both compilers (E-034). The consumer's `BPOZ-77` segfault was a use-after-free: `drained` was published outside the runtime mutex, so a concurrent final ref release could free an operation before `runOperation` reclaimed it. Ref release, drain publication, and reclamation now share one critical section in `big-pile-of-zig@ea23499`; 100 stress runs of the focused test with the owned compiler and the full `libs/net` suite with both compilers pass (E-035).
- **Last accepted revision:** `zig-build@92259a9` carries the `ebdbf07` archive and the final qualification evidence. `big-pile-of-zig@ea23499` carries the verified-candidate launcher and the runtime reclamation fix. `llvm-prebuilt-musl@185796c` passed 232 x86-64 package checks and the pinned player passed 24 Linux audit checks with the compiler archive. `LLVM-1` was closed at `llvm-prebuilt-musl@456cf68`. Publication, delivery, and multi-host gates remain open.
- **Red / parked:** the full native matrix never reached a terminal summary in this checkout: an earlier run ended when a newer archive took over, and the two `ebdbf07` jobs were still running at handoff. `Q2` therefore stays unproven, and the consumer comparison retains its baseline reds plus the DNS race shared by both compilers. `L2` and `Q4` need an arm64 macOS runner; `Q3` needs a native Linux arm64 runner; `L5` still needs published producer inputs for both Linux targets. `R1`, `R2`, `U1`, and `U2` need release publication and an authorized install host. A positive `@cImport` fixture in `Q5` conflicts with official 0.17.1 behavior and the no-semantics-change boundary. The local fixture checks the oracle's rejection and exercises the supported C translation paths.
- **First command:** if resumed, inspect the terminal status of both `ebdbf07` matrix jobs before starting a new comparison, and rerun the consumer comparison with the reclamation fix. Reproduction commands and exact input and output digests are recorded in [Evidence](evidence.md).
- **Resume prompt:** "resume the roadmap".

## Charter

These rules bind every campaign here; a campaign section states only its departures.

- Decide and keep going. Record a decision only when a later slice depends on it.
- Within the owner's execution grant, proceed without waiting for approval. A plan does not supply missing permission. Park only what needs authority outside the grant.
- Hard stops are few: an irreversible or outside-the-repo action the grant does not cover, a boundary this roadmap forbids, or a loop that cannot check anything. Each parks the item. Pushing is always forbidden.
- Fix an egregious problem met on the way in its own commit; a local acceptance command over 15 minutes is egregious and must be split or moved to a named milestone. Record anything else and leave it.
- Parity before optimization. Optimization, size, and polish are the last phase; until then measure and log, never gate.
- Parallel lanes own disjoint files and run in worktrees at `.work/wt/<lane>`, never `/tmp`, following the `orchestrate` worktree lifecycle. Sets that share files run serially.
- Every commit is a Conventional Commit with `zig` as scope and the item ID in the body. Code comments never cite this roadmap.
- A failing item gets a cause before a retry: two attempts, then park on a named branch with cause and retry condition. Never weaken a test, gate, or guard to pass. A shared environment blocker gets one owner.
- The loop has two speeds: a slice ends on its acceptance command plus the narrowest affected suite on the integrated tree; the full suite runs at the qualification and release milestones and at close. Red work never lands on `master`.

## Sequence

| ID | Phase | Owns (disjoint set) | Prereq | Acceptance (local, minutes unless marked milestone) |
| --- | --- | --- | --- | --- |
| `Z0` | P0 ground | zig-build: `AGENTS.md`, `docs/roadmap.md`, `TODO.md`, `docs/evidence.md`, `.gitignore`, `.git/info/exclude`, git remote | — | `gh repo view laputa-systems/zig-build --json nameWithOwner` returns the repo and `git remote get-url origin` matches; every named repo is refreshed and its `AGENTS.md` read before editing, with Stuff's `docs/build-repos.md`, `docs/zig-standard.md`, `docs/fleet.md`, `docs/tagging.md` and relevant policies plus usr's `docs/sync.md`, `tools/sync/{main,installer}.py`, `tools/sync/tools.lock.json` and `owned-tools.md` read; evidence table has host/backend/stage/artifact/consumer columns and a measured loop timing; the TODO backlog is initialized with usr's `todo` tooling and node-build is read as the simpler release example, python-build for provenance/consumer patterns, buildlib for shared machinery, without importing their unrelated campaigns |
| `L1` | P1 parity | llvm-prebuilt-musl: `cmake/`, `scripts/package.sh`, `tests/`, `docs/validation.md` | `Z0` | `make test` passes new package-shape and installed-SDK compile/link fixtures for both Linux targets (the `libclang` C API and `lld` executable do not substitute for Clang's internal C++ API or LLD libraries), and an ABI-consistency check covers compiler flags, libc++, libc++abi, libunwind, compiler-rt, exception/RTTI, allocator and compression libraries with no host libstdc++/GNU runtime in the Linux bridge; full `make build && make verify` is a milestone |
| `L2` | P1 parity | llvm-prebuilt-musl: `cmake/`, `docker/`, `.github/workflows/ci.yml`, `docs/design.md` | `Z0` | Darwin inputs build as Mach-O with recorded SDK/deployment target; shape check passes; native build is a milestone on an arm64 macOS runner |
| `L3` | P1 parity | llvm-prebuilt-musl: `cmake/`, `patches/`, `tests/`, `docs/design.md` | `L1` | target inventory matches the enabled set and an excluded-target fixture yields a clear diagnostic with no unresolved symbol or false success |
| `L4` | P1 hardening | llvm-prebuilt-musl: `cmake/llvm-musl-distribution.cmake`, `patches/`, `TODO.md` (LLVM-1) | `L1` | rebuilt runtimes have no absolute build paths and no frame-registration imports; consumer audit passes; `make verify` milestone |
| `L5` | P1 release | llvm-prebuilt-musl: `.github/workflows/release.yml`, `README.md`; zig-build: `locks/` | `L1`,`L3`,`L4`, and `L2` or parked | published `release-<sha>` has both targets' compiler and `-dev` assets with matching manifests and `SHA256SUMS`; zig-build lock pins exact tag, asset names, sizes, digests |
| `C1` | P1 parity | zig-build: `sources.lock.json`, `.zig-version`, `build.zig.zon`, `patches/`, `docs/source-identity.md` | `Z0` | source archive digest and peeled commit verified against the 0.17.1 tag object; upstream attribution and licenses preserved; `.zig-version` is exactly `0.17.1`; patch series applies with zero fuzz |
| `C2` | P1 parity | zig-build: `patches/`, `tests/` | `C1`,`L5` | each LLVM 23 compatibility patch is separately reviewable with a regression test; aggregate functional build passes with the owned SDK |
| `C3` | P1 parity | zig-build: `Makefile`, `cmake/`, `scripts/`, `locks/` | `L5`,`C1` | `make fetch` verifies every lock; build uses explicit owned paths for CMake, Gluon/Ninja, Python and LLVM with a captured link-input receipt naming the pinned producer; a dependency table separates LLVM used to build Zig, LLVM linked into Zig, and the libc/compiler-rt/libc++ sources Zig uses for user programs |
| `C4` | P1 parity | zig-build: `scripts/`, `docs/bootstrap.md` | `C2`,`C3` | native two-stage bootstrap milestone: candidate rebuilds itself with the same backend from a clean checkout with no global Zig; stage identities and packaged stage recorded |
| `C5` | P1 parity | zig-build: compiler help/provenance patches, `tests/`, `docs/provenance.md` | `C4` | `zig version` is `0.17.1\n`; packaged `--help` carries the exact footer; machine identity and `zig env` resolve as valid machine-readable output; two builds sharing the version do not reuse compiler caches |
| `S1` | P1 parity | zig-build: `Makefile`, `scripts/`, `locks/`, `docs/packaging.md` | `C1`,`C3` | root `Makefile` exposes `build`, `verify`, `lint`, `clean`, `fetch`, `package`, `test`, `repro`; schema-1 locks cover all inputs; `make package` is deterministic; independent native rebuild milestone: `make repro` compares binaries separately from repacking |
| `Q1` | P2 parity | zig-build: `tests/qual/`, `Makefile`, `docs/qualification.md` | `C5`,`S1` | functional aggregate derived from pinned 0.17.1 source excludes only `test-fmt` and recorded unsupported platforms; empty/filtered run fails the gate; oracle comparison wired |
| `Q2` | P2 proof | `docs/evidence.md` rows + `.work/logs/` | `Q1` | native x86_64 Linux full matrix milestone: structured results pass with no new functional failure vs the oracle, including a pinned `big-pile-of-zig` checkout and its applicable gates |
| `Q3` | P2 proof | `docs/evidence.md` rows + `.work/logs/` | `Q1` | native aarch64 Linux same matrix (host/CI runner — see Needs environment) |
| `Q4` | P2 proof | `docs/evidence.md` rows + `.work/logs/` | `Q1` | native macOS arm64 same matrix (host/CI runner — see Needs environment) |
| `Q5` | P2 proof | zig-build: `tests/qual/extracted/` | `Q1` | extracted archive from relocated prefix and clean env passes compile/run/test, `zig cc`/`c++`/`translate-c`/`@cImport`, link and unwind fixtures, cross-target artifact inspection, musl+glibc execution, paths with spaces, and `usr` launcher invocation |
| `Q6` | P2 hardening | llvm-prebuilt-musl + zig-build audit evidence | `L4`,`Q2` | final audits show no build-path leakage or frame-registration imports; unwinding still qualified |
| `R1` | P3 release | zig-build: `.github/workflows/release.yml` | `Q2`,`Q5`,`S1` | dispatch-only from `master`; workflow refuses stale/dirty/mismatched inputs and an existing tag, assembles manifest + `SHA256SUMS` with shared release notes, smokes exact archive bytes |
| `R2` | P3 release | GitHub release + zig-build `docs/release.md` | `R1`,`Q3`,`Q4` | verified prerelease `release-<full-sha>` exists with all three target archives/manifests; download from the release passes smoke |
| `B1` | P4 registries | buildlib: `src/buildlib/tools.py`, `tests/`; wheel publish | `R2` | `zig` ToolSpec and archive-layout tests pass; new wheel published to the Stuff PyPI registry and retrievable; Stuff's established pin-update process reconciles existing consumers' common buildlib version/action identity and their normal checks pass |
| `F1` | P4 registries | stuff: `repomod/buildlib_pins.py`, tools-lock tests | `R2` | `zig` in `TOOLS_LOCK_TOOLS` and the tools-lock rule test passes |
| `S3` | P4 registries | stuff: `fleet/policy/owned-tools.toml`, owned-substitute/approved-tools/acquisition policies, generated docs | `C5`,`R2` | `zig-build` registered in Stuff's catalog with build/fork/language classification and repomod violations fixed without new exemptions; `zig` in `owned-tools.toml` with tracked `help.source`/`help.test`; offline ownership resolver reports `laputa-systems/zig-build`; generated docs regenerated with the existing tool |
| `U1` | P4 delivery | usr: `tools/sync/installer.py`, `tools/sync/test_*.py` | `B1` | `sh sync tools zig` passes isolated-home tests: cache reuse, idempotent reinstall, upgrade/rollback, corrupt payload rejection, foreign launcher refusal, PATH, plan/doctor, safe uninstall |
| `U2` | P4 delivery | usr: `tools/sync/tools.lock.json`, default tool sets, `docs/sync.md` | `U1`,`R2`,`F1`,`S3` | exact prerelease and all three assets pinned by size+sha; install record ties executable to release/payload/LLVM provenance; final delivery on an authorized host and smoke through PATH-installed `zig` |
| `X1` | P5 close | all repos; `docs/roadmap.md` Status | all above | no dead scaffolding, ultrareview P1/P2 fixed, final report with commit/release links and three-host table |

**Parallel sets.** `L1`–`L5` share llvm-prebuilt-musl files: serial. `C1`–`C5`, `S1`, `Q1`–`Q5`, `R1`–`R2` share zig-build files: serial in that order. `B1`, `F1`, `S3` own disjoint repositories and run in parallel once their inputs exist; `U1` waits on `B1`, `U2` waits on `R2`+`F1`+`S3`. `Q2` (Alpine x86_64, Docker available) can start as soon as `Q1` lands; `Q3`/`Q4` are host-gated.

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

- **Linux arm64 native matrix (`Q3`):** repository-authorized `ubuntu-26.04-arm` runner; `make qualify TARGET=aarch64-linux-musl`.
- **macOS arm64 native matrix and Darwin LLVM build (`Q4`, `L2`):** repository-authorized arm64 macOS runner with Apple SDK; `make qualify TARGET=aarch64-macos` and the producer's native build. If no such runner is authorized, park `L2`/`Q4` with cause; never relabel cross-compilation as native.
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
