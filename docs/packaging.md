# Package and verify the Linux build

Run `make package BUILD_DIR=<build-directory>` after the [Linux x86-64 bootstrap](bootstrap.md) completes. Pass the scratch directory printed by the build. The package contains stage 2's `bin/zig`, `lib/zig` resource tree, notices, and `share/zig-build/identity.json`.

The default output is `dist/release`. The archive is named `zig-0.17.1-x86_64-unknown-linux-musl.tar.xz` and contains one directory named after the asset without its suffix. The manifest binds the archive's byte size and SHA-256 to the stage 2 build identity. `SHA256SUMS` covers the release files.

Run `make verify BUILD_DIR=<build-directory>` to extract the archive under a path containing spaces. The gate compares the extracted executable and identity to stage 2, checks static ELF linkage, and runs the LLVM backend, Clang bridge, and provenance fixtures.

Run `make qualify-extracted BUILD_DIR=<build-directory>` for the additional native consumer fixtures. The fixtures exercise `zig build`, `zig run`, `zig test`, `zig cc`, `zig c++`, C++ exception unwinding, `translate-c`, and `addTranslateC`. They inspect a cross-compiled AArch64 object and run the compiler and both libc variants in a Debian glibc container pinned by digest. The official 0.17.1 compiler rejects `@cImport`, so the fixture checks for the same rejection.

Run two independent builds before `make repro BUILD_DIR=<first> REPRO_BUILD_DIR=<second>`. This gate compares binaries built with the same input identity. It separately compares two archives made from the first build's unchanged installation tree. Archive creation sorts entries and fixes ownership, modes, and timestamps.
