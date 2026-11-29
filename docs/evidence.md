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
| E-010 | artifact | x86_64 Linux | LLVM 23.1.5 owned | native producer build | installed-SDK compile/link fixture and clean-container validation | `cd ../llvm-prebuilt-musl && make build && make verify` | open — multi-hour native milestone | — | L1 |
