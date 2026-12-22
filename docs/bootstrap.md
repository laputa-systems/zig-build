# Linux x86-64 bootstrap

## macOS arm64 stage 1

On macOS, the build uses the owned Darwin SDK's Clang and Clang++ for the C++ bridge, with Xcode's SDK 27.2 for system headers, libSystem and libc++. The seed's Mach-O linker adds a direct libobjc dependency when resolving Apple frameworks, so the build replays its compiler link with the owned SDK's ld64.lld and the Xcode libc++ stub. The SDK provides no musl or compiler-rt; the native platform supplies the system runtime. The deployment target is 13.0, matching both producer manifests. Clang's directory watcher requires the CoreServices and CoreFoundation frameworks. The source and development archive manifests must agree on the producer revision, source lock, SDK and deployment versions, and each archive is checked against its manifest before extraction.

On an arm64 Mac with Xcode SDK 27.2 installed, run `make fetch` followed by `make build-stage1 LLVM_RELEASE_DIR=/path/to/llvm-release LLVM_PRODUCER_REVISION=<full-producer-revision>`. The resulting path is printed as `stage1`; its compiler is checked for the permitted system dylibs and its exact version.

Run `make fetch` to acquire the source archive, seed compiler, musl headers, and owned build tools. The XSH bootstrap lock selects the XSH runtime and the Buildlib module archive. The tools lock selects CMake and Gluon, whose archive supplies Ninja.

Build and verify the x86-64 packages in the LLVM producer checkout. Then run the local Zig build with the producer's artifact directory and full commit ID.

```sh
make build LLVM_RELEASE_DIR=../llvm-prebuilt-musl/dist/release \
    LLVM_PRODUCER_REVISION="$(git -C ../llvm-prebuilt-musl rev-parse HEAD)"
```

For an existing SDK, use the commit recorded in its verified manifests as `LLVM_PRODUCER_REVISION`. The producer checkout may have advanced since packaging.

The build checks that both producer manifests name the same clean revision, target, LLVM version, musl version, and source lock. It verifies each archive's digest and size before extracting the compiler and development archives together. The official Zig seed builds the compiler with LLVM enabled and links it to the extracted SDK. The producer's Clang compiles the C++ bridge with the pinned musl headers.

| Role | Input |
| --- | --- |
| Build the Zig executable | Official Zig 0.17.1 seed, owned Clang and LLD, CMake, Gluon/Ninja, and the pinned XSH runtime |
| Link into the Zig executable | Static LLVM, Clang, LLD, libc++, libunwind, compiler-rt, zlib, and musl from the LLVM producer |
| Compile programs with the Zig executable | Target headers, libc, compiler-rt, and libc++ sources in the Zig release's resource tree |

Zig declares an 8 GB memory bound for compiling itself and refuses to start on a host that reports less. Set `ZIG_MAXRSS` to a byte count to pass Zig's `--maxrss` and override the reported memory; the CI action sets `ZIG_MAXRSS=8000000000` on hosted macOS runners, which report 7 GB. The value schedules build steps only and does not enter the build identity. A failed build preserves each stage log under `.work/tmp` and prints its last 40 lines.

For diagnosis, `make build-stage1` with the same arguments builds only stage 1. Packaging rejects that build because it has no stage 2. Run the full build once a candidate is selected.

Stage 1 uses the official seed. Stage 2 uses the stage 1 compiler and starts with freshly extracted and patched source, a fresh CMake build, and independent local and global Zig caches. Both stages use the same SDK and build flags. Stage 2 is the packaging input.

## XSH bootstrap

`bootstrap/buildlib-tasks` is Buildlib's consumer entry copied verbatim, and `bootstrap/buildlib-tasks.lock` pins the per-target XSH runtime URL, byte count, SHA-256 and source revision, the Buildlib `buildlib-xsh.zip` URL, size and digest, and every extracted module digest. `bootstrap/xsht` reuses that entry's acquisition and `bootstrap/xsht-runtime.lock` pins the matching `xsht` binary used by `make lint` and `make test`; both verify the cached runtime and archive before use and need no network on a warm cache under `${XDG_CACHE_HOME:-$HOME/.cache}/buildlib-xsh` (or `$RUNNER_TEMP/buildlib-xsh`).

To update the bootstrap, copy Buildlib's `bootstrap/buildlib-tasks` verbatim and replace the runtime, archive and module rows in `bootstrap/buildlib-tasks.lock` with the released lock rows and `bootstrap/xsht-runtime.lock` with the matching `xsht` rows, changing the runtime revision on every row together; test each supported target and check the digests against the release's `SHA256SUMS` before committing. Never vendor or edit the module files.

## CPU floor

Both stages build for the fleet CPU floor, set per target in `NATIVE_TARGETS` in `scripts/build_lib.xsh`. Zig names a CPU as a model plus features, so `-Dcpu` uses Zig's spelling of the same floor that Clang spells with `-march` or `-mcpu`:

| Target | Zig `-Dcpu` | Clang flags for the C++ bridge |
| --- | --- | --- |
| `x86_64-unknown-linux-musl` | `x86_64_v3+adx+aes+pclmul` | `-march=x86-64-v3 -madx -maes -mpclmul` |
| `aarch64-unknown-linux-musl` | `generic+aes+sha2` | `-march=armv8-a+crypto` |
| `aarch64-apple-darwin` | `apple_m1` | `-mcpu=apple-m1` |

Zig's `crypto` feature on AArch64 is `aes` plus `sha2`, as Clang's `+crypto` is on Armv8.0-A. CMake receives the same Zig CPU as `ZIG_TARGET_MCPU`, but the build runs only its `zigcpp` target, which does not read it. LLVM, Clang, LLD, libc++ and zlib arrive prebuilt from the LLVM producer, which sets their CPU flags. Stage 1 runs only on the build host, which meets the floor.

With the owned musl SDK, the compiler evaluates `f32` `@exp` and `@log` at compile time using Zig's compiler-rt implementations. This preserves official 0.17.1 rounding where musl's `expf` or `logf` differs from the Zig runtime. The C++ bridge uses the SDK's libm.

The build prints a scratch directory that holds each executable, build log, and receipt. The receipt lists each builder and output digest, the producer commit, SDK archive digests, and CMake's static link inputs. A local producer build has no release tag. The build checks each executable's version, ELF interpreter, and dynamic dependencies before it writes the receipt.

A failed or interrupted build preserves any compiler logs and removes its partial installation and caches. Retry the command to use the same pinned inputs in a fresh build directory.

Ctrl-C cancels the active compiler subprocess or stops after the current file operation. A second Ctrl-C forces exit. The shell reports 130 after Ctrl-C and 143 after SIGTERM.
