# Package and verify the native build

Run `make package BUILD_DIR=<build-directory>` after the [bootstrap](bootstrap.md) completes. Pass the scratch directory printed by the build. The package contains stage 2's `bin/zig`, `lib/zig` resource tree, notices, and `share/zig-build/identity.json`. The ARM NEON resource header selects the LLVM SDK implementation for Clang 23 and the Zig source implementation for the C translator.

On macOS arm64, run the same command after the native two-stage build. The archive target is `aarch64-apple-darwin`.

The default output is `dist/release`. The archive is named `zig-0.17.1-x86_64-unknown-linux-musl.tar.xz` and contains one directory named after the asset without its suffix. The manifest binds the archive's byte size and SHA-256 to the stage 2 build identity. `SHA256SUMS` covers the release files.

Run `make verify BUILD_DIR=<build-directory>` to extract the archive under a path containing spaces. The gate compares the extracted executable and identity to stage 2 and runs the LLVM backend, Clang bridge, and provenance fixtures. On Linux, it checks static ELF linkage.

On macOS, the linkage check uses `otool` and the same Mach-O dependency allow-list as the build.

Run `make qualify-extracted BUILD_DIR=<build-directory>` for the additional native consumer fixtures. The fixtures exercise `zig build`, `zig run`, `zig test`, `zig cc`, `zig c++`, C++ exception unwinding, `translate-c`, and `addTranslateC`. The official 0.17.1 compiler rejects `@cImport`, so the fixture checks for the same rejection. On Linux, the fixtures inspect a cross-compiled object and run the compiler and both libc variants in a Debian glibc container pinned by digest.

On macOS, the fixtures compile and run native C and C++ programs, inspect a cross-compiled x86-64 Linux object with the SDK's `llvm-readelf`, and do not run a container.

Run two independent builds before `make repro BUILD_DIR=<first> REPRO_BUILD_DIR=<second>`. This gate requires the same input identity, then compares the two compilers and the two archives packed from each build's installation tree. Archive creation sorts entries and fixes ownership, modes, and timestamps. The build fails if any installed file records the checkout path. The package omits `doc/langref.html`: its generated examples record random test seeds, heap addresses, and cache paths, so it cannot be reproduced.
