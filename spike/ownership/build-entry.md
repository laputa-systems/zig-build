# Ownership compiler build

Run `python3.15 -B spike/ownership/build.py LLVM_RELEASE_DIR` for the qualified release recipe, or add `--patched` for the ownership exporter. Both use release revision `9572e4f3f4438a9abb2a97fb33c78e8488ad1e25` and LLVM producer `79a87118ebaa6b68726504cd2e65522c18da149d`. `--stage1-only` limits the bootstrap to its first stage; `--maxrss BYTES` forwards the build memory limit. The command prints the checkout and build directories under `.work/tmp`.

The patched build composes the ordered ownership patch groups with the release series against the pinned source and verifies a generated release-first overlay against the composed tree. The ordinary release builder includes the overlay digest in the patched build ID and writes the installed identity. The unpatched checkout stays clean and uses the release patch series unchanged. Export requires `--ownership-export -fno-incremental -fno-emit-bin` and no compiler server or probe.

For an independent unpatched reproduction, run two full unpatched builds and then run `make repro BUILD_DIR=<first-build> REPRO_BUILD_DIR=<second-build>` from either printed release checkout. Compare the packaged archive to the platform asset in `qualified.lock.json` and the published `release-9572e4f3f4438a9abb2a97fb33c78e8488ad1e25`.

For a patched build, run the native identity and export checks.

1. Set `TMPDIR` under `.work/tmp`. From the printed release checkout, run `sh tests/provenance.sh <stage1-prefix> <stage2-prefix> 0.17.1`.
2. Compare the Stage 2 `zig env` identity and compiler SHA-256 with the installed `share/zig-build/identity.json`.
3. Run `zig build -j1` on the same minimal executable with both compilers. Share the same `--cache-dir` and `ZIG_GLOBAL_CACHE_DIR` across the two builds. Each build ID should have a local `<build-id>/h` directory and a global `<build-id>/o` directory.
4. Use both compilers to compile `air/regressions/export_specializations.zig` with `build-obj -target x86_64-linux -O Debug -fno-llvm -fno-emit-bin -fno-incremental -fstrip`. Expect empty stdout from both. Add `--ownership-export` with the patched compiler and validate the stream with `read_export` in `air/structured.py`.

To check composition without a compiler build, set `OWNERSHIP_SOURCE_ARCHIVE` to the verified pinned Zig source archive and run `sh bootstrap/buildlib-run -- -B spike/ownership/test_compose.py`. The test applies both patch series with real tools in two independent paths, including a checkout that already holds a generated ownership overlay. Composition replaces that overlay atomically after verifying the complete composed tree.

On native Apple Silicon, the unpatched entry point reproduced the qualified macOS package. Stage 1 matched the qualified builder digest `4c4e6e516abd061def40685413facf52a5fe3a8a966178806614bdeb82c2588f`. Stage 2 and its installed identity file matched the release installation byte for byte. The compiler SHA-256 was `f8471d0deafcfceef54c881f4bff66cecd0380bb4e36732ff171d2aeff4c7b44`. The 51,171,660-byte archive had SHA-256 `de95c09fc7219f07bd263d99cd4090c29b95c9f141dede6426989949e6a9618d`, the macOS asset in [the qualification lock](../../qualified.lock.json).

On native x86-64 Linux, the patched build at `677c734d2` passed both-stage provenance, compile-and-run, and floating-point tests. The Stage 2 compiler SHA-256 was `7557614db9788f108dc50d16301e997e3b70532893d8b849988130aa422c09d7`. Its installed build ID was `7cef23aea2e27fe8311eac99afedf9f8564b8a2db4e09a319865d5a91a5f12fb`. The published compiler used build ID `6e1bcb43d29b52e8fa04e9c10801c5f807f45ea68e8ef81640c5e184bed50c49`. Each compiler wrote to its own namespace within the shared caches. Both compiled the specialization fixture with empty stdout by default. The patched compiler produced a valid stream that identified its binary when export was requested.
