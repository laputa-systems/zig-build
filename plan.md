Here’s a complete implementation prompt. **The main wrinkle is that this is a Zig 0.17.1 + LLVM 23 compatibility port:** your LLVM producer currently pins **23.1.5**, publishes Linux packages only, and its development package lacks the complete Clang/LLD development components Zig needs. I’ve included those producer changes—and native macOS arm64 support—in the campaign. [LLVM source lock](https://github.com/laputa-systems/llvm-prebuilt-musl/blob/0f53cf4d70cd763315fac18edadff298453c0542/sources.lock.json) · [Current package contents](https://github.com/laputa-systems/llvm-prebuilt-musl/blob/0f53cf4d70cd763315fac18edadff298453c0542/README.md)

I also checked the integration path: `usr` uses the shared buildlib installer, and **both buildlib and Stuff have explicit tool registries that need a Zig entry**. The prompt covers those changes, the required releases and policy updates, and actual installation through `sh sync tools zig`. [buildlib registry](https://github.com/laputa-systems/buildlib/blob/4ed2e0a1e0a5d23911ffccdd97349d30a7885f01/src/buildlib/tools.py) · [Stuff registry](https://github.com/laputa-systems/stuff/blob/4eac20aa3ae558e3cadd6f8d87494455b687e0f4/repomod/buildlib_pins.py) · [usr installation contract](https://github.com/joshuarli/usr/blob/f7fc582e526bf2858758c81c6faaa78cb0416df4/docs/sync.md)

The ownership design preserves `zig version` as exactly `0.17.1`, puts your custom-toolchain identity in compiled help and provenance, and explicitly handles cache isolation between different builds sharing that version.

[zig-build-campaign-prompt.md](https://chatgpt.com/library?file_id=libfile_fde3_f-4d614bf4ff0481918adc24d69467029f_c6613e489d2c8191b79f26486c730b26&account_id=personal)

Implement `laputa-systems/zig-build`, my custom Zig toolchain, following the established `laputa-systems/python-build` and `laputa-systems/node-build` model. Carry this through working builds, honest qualification, a real prerelease, and integration into `joshuarli/usr`. This is an implementation campaign, not a request to stop after writing a plan.

**Zig 0.17.1 only.** Keep the language/compiler/stdlib baseline at 0.17.1. Use my pinned, owned `laputa-systems/llvm-prebuilt-musl` as the actual LLVM/Clang/LLD implementation inside the distributed compiler. Make the custom ownership unmistakable to humans and verifiable by tooling.

You may create the repository, make the necessary focused changes in the repositories below, commit and push them, run their authorized release workflows, publish prereleases, and wire the verified release into `usr`. Follow existing branch protections and release gates. Preserve unrelated work and existing consumers.

## 1. Read the live contracts and establish the campaign

Refresh these repositories and read their applicable `AGENTS.md` files before editing:

- [laputa-systems/stuff](https://github.com/laputa-systems/stuff)
- [laputa-systems/node-build](https://github.com/laputa-systems/node-build)
- [laputa-systems/python-build](https://github.com/laputa-systems/python-build)
- [laputa-systems/llvm-prebuilt-musl](https://github.com/laputa-systems/llvm-prebuilt-musl)
- [laputa-systems/buildlib](https://github.com/laputa-systems/buildlib)
- [joshuarli/usr](https://github.com/joshuarli/usr)
- [joshuarli/big-pile-of-zig](https://github.com/joshuarli/big-pile-of-zig) as a substantial downstream qualification consumer.

In Stuff, read `docs/build-repos.md`, `docs/zig-standard.md`, `docs/fleet.md`, `docs/tagging.md`, and the relevant policies for buildlib, actions, owned tools, owned substitutes, tools locks, and Linux musl builders. In `usr`, read `docs/sync.md`, `tools/sync/installer.py`, `tools/sync/main.py`, `tools/sync/tools.lock.json`, and `dotfiles/base/.agents/instructions/owned-tools.md`.

Use Node-build as the simpler controller/release example, Python-build for useful provenance and consumer verification patterns, and buildlib for shared machinery. Do not import their unrelated campaigns, product-specific restrictions, or minimum OS/CPU requirements.

Create one concise campaign/resume document, preferably `docs/roadmap.md`, and initialize the normal TODO backlog using `usr`’s current `todo` tooling. Track concrete producer gaps in their owning repositories. Maintain an evidence table for each host, backend, bootstrap stage, release artifact, and consumer gate. Missing evidence remains open.

## 2. Fix the scope and source identity

Release exactly these host platforms:

| Host | Fleet archive target | Zig target spelling |
| --- | --- | --- |
| Linux amd64 | `x86_64-unknown-linux-musl` | `x86_64-linux-musl` |
| Linux arm64 | `aarch64-unknown-linux-musl` | `aarch64-linux-musl` |
| macOS arm64 | `aarch64-apple-darwin` | `aarch64-macos` |

No Windows, macOS Intel, or separate glibc release products. Linux binaries should be statically linked with musl so the installed Zig also runs on ordinary glibc distributions without requiring a system musl loader. Test that property; the archive name does not prove it. Set and document realistic CPU and minimum OS/kernel baselines, with no host-native CPU optimization in distributed artifacts.

Distinguish the build machine, the host running Zig, and the compilation target. Guarantee compilation for the three platforms above where the required SDK is available. Other target support may remain incidental; do not expand the qualification campaign to upstream’s entire platform universe or delete unrelated source merely to reduce the support matrix.

Use the active [Zig upstream on Codeberg](https://codeberg.org/ziglang/zig), not the abandoned GitHub mirror. The 0.17.1 tag resolved during preparation to peeled commit `be248cc1fdc3cc654f9ec8ba68514bcb93b204fe`; independently verify it against the official 0.17.1 release and checksum/signature information before locking it. Stop a source-identity mismatch rather than substituting another version. Set `.zig-version` to exactly `0.17.1` and match `build.zig.zon.minimum_zig_version` wherever applicable.

Own a reproducible 0.17.1 source fork in `zig-build`: a pinned upstream source archive plus a small, ordered, reviewed patch series fits the existing build-repository model. Preserve upstream attribution and licenses. Record the exact base revision, source archive digest, patch identities, and resulting source identity. A separate Zig fork repository is unnecessary unless there is a concrete maintenance advantage.

Do not ship an upstream prebuilt binary with branding wrappers. Do not upgrade to 0.18/master, add a multi-version manager, or quietly alter Zig language/stdlib semantics. Isolated upstream fixes may be backported when necessary, with their original identity, justification, and regression tests.

## 3. Close the owned LLVM prerequisites first

The starting producer state is important: `llvm-prebuilt-musl` currently pins LLVM **23.1.5**, while Zig 0.17.1 expects LLVM **22**. Its published host packages cover only Linux x86_64/aarch64. Its `llvm-dev` package supplies LLVM development components but does not yet provide the complete Clang C++/LLD SDK that Zig needs. Its enabled LLVM targets are `X86;AArch64;BPF`, whereas upstream Zig’s discovery logic expects many more.

Refresh these facts from the live sources. Treat the intended combination as **Zig 0.17.1 with the owned LLVM 23.1.5 implementation**. Do not quietly revert to upstream LLVM 22 or upgrade Zig to make the build pass.

Make the narrowly necessary producer changes in `llvm-prebuilt-musl`:

1. Inventory the exact headers, static libraries, generated headers, exports, resource files, and symbols required by Zig’s CMake discovery, `build.zig`, C++ bridge, LLVM bindings, and linker integration. Expand the development package accordingly. `libclang.so`’s C API and the `lld` executable do not replace Clang’s internal C++ API or LLD libraries. Add an installed-SDK compile/link test that exercises those interfaces.
2. Produce native macOS arm64 LLVM/Clang/LLD development inputs from the same owned source version and applicable patch set. Keep this producer as the canonical owner; extend its host matrix explicitly and preserve existing Linux names/contracts. Build Darwin libraries as Darwin libraries. Record the Apple SDK/deployment target and legitimate system dependencies. Never substitute a Linux ELF/musl archive, or hide a Homebrew/upstream LLVM dependency in the Darwin release.
3. Preserve ABI consistency: compiler flags, libc++, libc++abi, libunwind, compiler-rt, exception/RTTI settings, allocator choices, and required compression libraries must agree with the bridge and final linkage. Do not accidentally link the Linux bridge against host libstdc++ or GNU runtimes.
4. Resolve the backend inventory deliberately. Support X86 and AArch64 correctly; retain the producer’s existing BPF support. Determine whether an auxiliary backend such as WebAssembly is needed by bootstrapping, generated documentation, or selected tests. Adapt discovery, library lists, and initialization to the actual enabled set, or add only justified producer components. Record and expose backend availability truthfully. Test an excluded LLVM target: it must give a clear unsupported-target diagnostic, not an unresolved symbol, assertion, crash, or false success. Removing a version/backend check without making the implementation coherent is not a fix.
5. Qualify and publish the updated producer inputs through its real release process, then pin exact release tags, archive names, sizes, and SHA-256 digests in Zig-build. Do not use floating “latest” downloads or unreleased checkout-only inputs in a published Zig artifact.

**Define bundling precisely:** prefer statically linking the owned LLVM/Clang/LLD components into the distributed Zig, with the complete required resource/runtime closure and provenance. Required shared components must instead be carried privately and resolve relocatably. A redundant unused LLVM directory is not proof of integration; a full development SDK need not be shipped to every end user merely to call it bundled.

The existing Linux LLVM tools themselves are dynamically linked to the system musl loader. They can be build inputs inside the musl builder, but do not assume they run on a clean glibc host. If any such executables become runtime dependencies of the Zig bundle, resolve and qualify that dependency explicitly. Do not globally expose bundled `clang`/`lld` aliases through the Zig installer or create competing ownership records for commands already owned by the LLVM producer.

## 4. Build and adapt the actual compiler

Implement the smallest understandable LLVM 23 compatibility patch set. Inspect version checks, API/signature/enum changes, C++ bridge code, IR/bitcode emission, target initialization, Clang integration, resource headers, and LLD interfaces. Keep the patch boundaries small enough to maintain and bisect. If LLVM 23 legitimately changes textual IR or diagnostics, review narrowly scoped expected-output changes and retain semantic assertions; never bulk-regenerate goldens to conceal failures.

Keep a dependency table separating LLVM used to build Zig, LLVM linked into Zig, and the libc/compiler-rt/libc++ sources Zig uses when compiling user programs. Swapping the backend does not automatically upgrade every vendored runtime or sysroot in Zig’s `lib/`; change those only when required and test the resulting combination.

Use owned CMake, Gluon/Ninja, Python, LLVM and other applicable inputs through buildlib. A pinned official Zig 0.17.1 binary or upstream bootstrap seed may be used to break the initial bootstrap cycle and as a comparison oracle. Identify every such seed in the locks and build receipts. It must not become the distributed compiler or a concealed fallback.

Establish a real dogfood loop: build the candidate from the pinned source; use that candidate to rebuild the same patched compiler with the same owned backend; then qualify the rebuilt result. Record which executable built each stage and which one is packaged. Ensure a clean checkout can reproduce the process without a preexisting globally installed Zig. Do not create a dependency cycle that requires the unreleased compiler to bootstrap itself.

Keep `zig version` exactly `0.17.1\n` for existing version checks. Give the downstream build a separate immutable identity containing the Zig-build revision and LLVM producer identity. Audit Zig’s cache identity: upstream `src/Compilation.zig` seeds the common compilation hash with `build_options.version`, so preserving that string requires special care. Two custom builds or an official build sharing the language version must not reuse incompatible compiler-generated caches. Test the actual invalidation behavior; namespace caches or incorporate the downstream identity where needed, including local, global, build-runner, and runtime caches. Test and comparison runs must use independent caches regardless.

Publish fixed build flags and optimization choices. Use explicit owned paths and verify their provenance rather than trusting whichever `llvm-config`, CMake, compiler, or linker appears first on PATH. Capture the actual link inputs sufficiently to prove the shipped backend came from the pinned producer.

## 5. Make qualification mean what it says

Run native qualification on **all three release hosts** using available local machines and repository-authorized CI runners. Cross-compilation, emulation, successful configuration, and `zig version` are useful intermediate evidence but do not replace native runtime qualification.

Use official Zig 0.17.1 as the behavior oracle on the same fixtures, host, targets, optimization modes, and user-project dependencies. The LLVM implementation is an intentional variable. Keep upstream-baseline failures separate from downstream regressions. Do not compare unrelated compiler versions or let cached official outputs mask the candidate.

Derive the exact test commands from the pinned 0.17.1 source. Cover the applicable upstream compiler cases, compile errors, behavior, standard library, compiler-rt, libc and C ABI, link tests, standalone/build-system tests, CLI, stack/error traces, and LLVM IR/backend tests. Exercise Debug, ReleaseSafe, ReleaseFast, and ReleaseSmall where applicable, plus both the LLVM backend and retained native backends. Do not disable LLVM or release-mode tests to obtain a green result.

Stuff forbids repository formatter gates. Upstream 0.17.1’s aggregate `test` depends on `test-fmt`: build an explicit equivalent functional aggregate or a minimal transparent build patch that omits this formatting gate. Record that exclusion and the unsupported-platform exclusions separately from functional test failures. Do not use a small filtered subset and call it the full suite.

Verify which compiler the harness actually runs. Some upstream test commands rebuild a compiler internally; invoking them with a candidate on PATH alone does not prove the released binary was tested. Use the upstream-supported compiler injection where available, or a narrow harness adaptation, and retain executable identities. Distinguish source-built suite qualification from direct tests of the packaged compiler.

Also test the **extracted release compiler**, from a relocated prefix and clean environment, for:

- Zig build, run, test, package/dependency resolution, build scripts, and an incremental rebuild.
- `zig cc`, `zig c++`, `translate-c`, and `@cImport`, with substantive ABI/linking fixtures rather than only Hello World.
- Static and dynamic linking where supported, archives, debug information, and C++ exceptions/unwinding in generated programs. The compiler’s own no-exceptions build must not silently disable user-program exception support.
- Cross-compiling the supported Linux targets; inspect the emitted artifacts and run them on their native hosts. Qualify macOS linkage natively with its SDK; report any cross-host Apple SDK dependency honestly.
- Complete library/resource discovery without the build checkout, host LLVM installation, or unrecorded sysroot. Test paths containing spaces and invocation through the eventual `usr` launcher.
- On Linux, execution on both musl and ordinary glibc hosts without a system musl loader, confirming ELF interpreter/dependencies rather than inferring portability from the suffix. On macOS, inspect dylib/rpath dependencies, deployment target, and signing requirements.
- A pinned checkout of `joshuarli/big-pile-of-zig`, including its existing applicable build/test gates and substantial C/C++/SQLite integration where present. Record the consumer revision and commands; fix compiler regressions at their source.

Keep structured results with host/target, backend, mode, compiler digest, expected/pass/fail/skip counts, command, exit status, and retained logs. An empty or accidentally filtered run must fail the qualification gate. Any newly introduced functional failure on a supported configuration blocks release. Existing upstream failures require exact named evidence and matching baseline reproduction; never blanket-disable a suite.

Investigate inherited LLVM producer defects if they appear in final audits, including the currently tracked libunwind build-path leakage and compiler-rt frame-registration imports. Fix them in the producer and release new inputs when necessary. A flag that silences an audit is acceptable only after the actual required runtime behavior, especially unwinding, remains qualified.

Add focused tests for the new producer SDK, build/lock boundaries, compatibility patches, installed help/provenance, installer transactions, and release identity. Reuse existing helper tests instead of duplicating buildlib’s internals.

## 6. Implement Stuff compliance and owned-tool messaging

Use the real build-repository contract:

- Root `Makefile`: `build`, `verify`, `lint`, `clean`, plus useful standard `fetch`, `package`, `test`, and `repro` entrypoints. Keep expensive qualification explicit and resumable.
- Schema-1 source locks for all downloaded inputs; record size and SHA-256, target and role. Pin bootstrap/compiler/SDK/container inputs and buildlib’s approved wheel/action/shim identities consistently.
- Reuse buildlib for acquisition, locks, target mapping, reproducible archives, manifests, checksums, and ELF/Mach-O inspection. Keep product-specific compiler recipes local. Keep pristine upstream source outside mechanical fleet rewrites.
- Provide reproducible packaging, deterministic timestamps/order, path normalization, and a meaningful reproduction check. Report binary reproducibility separately from repacking identical binaries.
- Register the repository in Stuff’s catalog with the appropriate build/fork/language classification. Apply relevant repomod rules and fix real violations; do not add unjustified exemptions or weaken policies.

Patch the compiler’s primary human help so it clearly identifies **Joshua Li’s custom Zig 0.17.1 toolchain**, attributes upstream Zig, and contains the exact required footer:

`Maintained by Joshua Li: https://github.com/laputa-systems/zig-build`

Include the current canonical owned-tool support/procedure wording and a discoverable provenance location. The installed bundle must carry machine-readable identity for the upstream source, downstream revision, LLVM source/producer release, host, component hashes, and build configuration. A help banner alone is insufficient proof of ownership.

Test the actual packaged help, version and machine interfaces. Keep `zig env` valid machine-readable output; preserve ordinary compiler/protocol output and exit behavior. Do not insert branding into generated code or general diagnostic streams.

Register `zig` in `fleet/policy/owned-tools.toml` with actual tracked `help.source` and `help.test` paths. Update the owned-substitute and approved-tools policies to use this producer once its assets exist, and update Zig acquisition guidance while retaining explicit bootstrap/oracle exceptions. Regenerate derived documentation with the existing tool. Keep fleet-wide consumer migration outside this campaign.

## 7. Publish a verified prerelease

Implement `.github/workflows/release.yml` using the current Node-build/Stuff pattern:

1. Manual `workflow_dispatch` only, from the default branch, with successful required CI for the exact source commit.
2. Native build and qualification for all three platforms; persist useful failure evidence.
3. Assemble only artifacts with matching source/lock/toolchain identities and successful qualification receipts. Reject stale, missing, dirty, or mismatched inputs.
4. Produce `zig-0.17.1-<fleet-target>.tar.xz` and the matching `.manifest.json` for each target. Manifest `source_revision` is the full **Zig-build** commit; record upstream Zig and LLVM revisions in distinct fields.
5. Produce sorted `SHA256SUMS` covering every other release asset and verify it. Include the qualification/provenance material needed to audit the release.
6. Smoke the exact assembled archive bytes from fresh extraction paths; do not rebuild a different binary between qualification and publication.
7. Refuse an existing `release-<full-commit-sha>` tag, create it at the exact tested commit, generate the shared release notes, and publish with `--prerelease --verify-tag` through the prescribed workflow.
8. Wait for completion, verify the published asset inventory/checksums/manifests, and test a download from the actual release. A dispatch, tag, or uploaded workflow artifact is not a finished prerelease.

Do not overwrite release assets under an existing tag. Document the real supported scope, LLVM compatibility changes, bootstrap exceptions, and any reproduced upstream limitations.

## 8. Finish the buildlib → Stuff → usr integration

There is currently no Zig ToolSpec in buildlib’s closed registry and no Zig handler in `usr`’s current sync installer. Stuff also has a separate tool-name allowlist in `repomod/buildlib_pins.py:TOOLS_LOCK_TOOLS`. Register `zig` there and test the tools-lock rule as well. Adding only policy and lock entries will not work.

Add a narrow `zig` specification and archive-layout tests to buildlib, preserving existing tools. Build and publish its new wheel to the existing Stuff PyPI registry through its documented process, and verify retrieval; do not invent a GitHub release pipeline or publish to public PyPI. Update the necessary approved wheel/action/bootstrap pins and consumer locks. A source checkout with the new entry does not update consumers importing the old pinned wheel.

Stuff approves a common buildlib version/action identity, so use its established pin-update process to reconcile affected existing consumers and run their normal checks. Keep this to necessary pin/shim changes, distinct from migrating the fleet to owned Zig. Order releases and policy updates so every consumer references an available, verified artifact.

In `usr`, implement the public command **`sh sync tools zig`** using `buildlib.tools` and the existing installer/DAG/ownership helpers. Pin the actual Zig prerelease, product/version, and all three asset names, sizes and digests in `tools/sync/tools.lock.json`; align them with Stuff’s approved-tools policy. Do not create another downloader or revive the retired public `dl` flow.

Keep the complete compiler/library/resource tree together in the content-addressed payload. Stage and validate version, ownership help, identity, and a real compile/run before atomically selecting the new launcher/current installation. The generic helper’s file-existence test is insufficient for a compiler.

On download, integrity, extraction, or smoke failure, preserve the previously working installation. Refuse foreign launchers. Test cache reuse, idempotent reinstall, an upgrade and rollback, corrupted payload rejection, PATH resolution, plan/doctor behavior, and safe owned uninstall using isolated scratch homes. Include Zig in the appropriate normal developer defaults for the three supported hosts; keep server-profile choices explicit.

Retain verified install records tying the resolved executable to the release, payload digest, and LLVM provenance. Confirm Stuff’s offline ownership resolver reports `zig` as owned by `laputa-systems/zig-build`, with the correct checkout/origin and executable, rather than upstream or ambiguous. Do not add a second owner for `clang`.

Use the public one-tool sync command for final delivery on an available authorized host, then rerun the consumer smoke through the installed `zig` on PATH. Do not perform unrelated full-home synchronization or host resets. CI/scratch-home integration remains necessary for the other supported platforms; do not claim deployment to machines you did not access.

## 9. Persist to the actual finish line

Work in dependency order: producer SDK/native-host prerequisites; compiler adaptation/bootstrap; functional qualification; Zig release; buildlib/Stuff approvals as required; usr installation and end-to-end proof. Independent small code/docs work may proceed in parallel, while obeying repository resource and concurrency policies for expensive builds.

Use available native runners and continue through slow builds and fixable failures. If a real access or infrastructure limitation prevents a gate, complete the remaining independent work, retain a reproducible failing command and evidence, and identify the precise blocker. Do not relabel emulation as native testing, a partial matrix as complete, or an unverified artifact as released.

Done means all of the following are true:

- A source-built, clearly owned Zig **0.17.1** exists for all three supported host platforms.
- Its actual LLVM backend is the pinned owned producer, with complete native SDK inputs and no concealed upstream/system LLVM fallback.
- It rebuilds itself and passes the declared supported upstream/consumer qualification matrix without new functional failures.
- All final archives are relocatable, correctly identified, checksummed, and published in a real verified prerelease.
- Stuff recognizes the producer and installed command, and relevant compliance gates pass.
- The released buildlib and `usr` pins/install path work; a real installation selects the tested compiler and retains safe failure/rollback behavior.
- Code, documentation, locks, and status are committed and pushed through the required workflow.

Finish with exact commit and prerelease links, an honest three-host results table, the Zig/LLVM identities, the install and rollback commands, the observed ownership/provenance output, and any specifically evidenced remaining limitations. Do not stop at a plan or hand back prerequisite work that you can complete.
