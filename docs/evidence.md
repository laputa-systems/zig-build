# Evidence

One row per host, backend, bootstrap stage, release artifact, and consumer gate. A missing row is open; an empty or filtered run never passes a gate. Logs live under `.work/logs/` and are disposable.

| ID | Kind | Host | Backend | Stage | Artifact / gate | Command | Result | Evidence | Slice |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E-001 | loop timing | Alpine x86_64 (local) | — | Z0 ground | `mdtool check docs/roadmap.md` | `/usr/bin/time -f '%e' mdtool check docs/roadmap.md` | pass — 0 errors, 0.19 s elapsed | output captured in Z0 working notes | Z0 |
| E-002 | host | Alpine x86_64 (local) | — | Z0 ground | Docker usable; `gh` authenticated as `joshuarli` | `docker info`; `gh auth status` | pass | output captured in Z0 working notes | Z0 |
| E-003 | proof | x86_64 Linux | LLVM 23.1.5 owned | native qualification | full functional matrix vs official 0.17.1 | `make qualify TARGET=x86_64-linux-musl` | open | — | Q2 |
| E-004 | proof | aarch64 Linux | LLVM 23.1.5 owned | native qualification | full functional matrix vs official 0.17.1 | `make qualify TARGET=aarch64-linux-musl` | open — needs arm64 runner | — | Q3 |
| E-005 | proof | macOS arm64 | LLVM 23.1.5 owned | native qualification | full functional matrix vs official 0.17.1 | `make qualify TARGET=aarch64-macos` | open — needs arm64 macOS runner | — | Q4 |
| E-006 | artifact | extracted prefix | both | relocated clean-env smoke | `zig build/run/test`, `zig cc/c++`, `translate-c`, `@cImport`, cross-target, musl+glibc | `make qualify-extracted` | open | — | Q5 |
| E-007 | artifact | all three | — | prerelease | archives, manifests, `SHA256SUMS`, download smoke | `gh release view release-<sha>` | open | — | R2 |
| E-008 | consumer | installed PATH | LLVM 23.1.5 owned | usr delivery | `sh sync tools zig` then PATH compile/run | `sh sync tools zig && zig version && zig build-exe hello.zig` | open | — | U2 |
| E-009 | stage | Alpine x86_64 (local) | — | LLVM dev SDK shape | Clang/LLD headers, static libs and ABI cache accepted only when complete | `cd ../llvm-prebuilt-musl && make test && make lint` | pass — shape and ABI fixtures reject every missing entry | `llvm-prebuilt-musl@9e4f0f0`, `tests/dev-sdk.sh` | L1 |
| E-010 | artifact | x86_64 Linux | LLVM 23.1.5 owned | native producer build | installed-SDK compile/link, backend inventory, runtime audit and clean-container validation | `cd ../llvm-prebuilt-musl && make build && make verify` | running | `llvm-prebuilt-musl@0f0d1ec`, branch `zig-linux-x86-64` | L1, L3, L4 |
| E-011 | input | x86_64 Linux | — | source identity | size, digest, tag and peeled revision | Compare the release archive and tag tree as described in [Zig source identity](source-identity.md) | pass | `zig-build@8264804` | C1 |
| E-012 | input | x86_64 Linux | LLVM 23.1.5 headers | bridge | patch application, version selection, frontend, assembler and optimizer API syntax | `make test`, then `clang++ -std=c++17 -fno-rtti -fno-exceptions -fsyntax-only` with producer source and generated headers | pass for source and syntax. Native candidate link and runtime checks remain open | `zig-build@e891bc1` | C2 |
| E-013 | input | x86_64 Linux | — | build tools | pinned source, seed, headers, buildlib, Python, CMake, and Gluon/Ninja | `make fetch` | pass for available pins | `zig-build@bc92b95`. Published LLVM pin remains open | C3 |
| E-014 | proof | x86_64 Linux | official Zig | functional graph | same invoking compiler entrypoint and filtered-run rejection | Run the pinned compiler on the patched source's `test-functional` step with `-Dtest-filter=foo` | pass — rejects fixture-name filtering. Full oracle matrix running | `zig-build@4ce7fc9` | Q1 |
| E-015 | consumer | x86_64 Linux | bundled Zig | baseline | pinned big-pile-of-zig checkout | `./zig version` and `./zig build check` | pass with bundled compiler. Owned compiler injection remains open | `big-pile-of-zig@c3890acf91b00b5b9f766c7ae620aaa29cb56068` | Q2 |
