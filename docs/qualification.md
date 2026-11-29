# Qualify the native compiler

Run `make qualify BUILD_DIR=<build-directory> TARGET=<native-zig-target> DEBUGGER=<absolute-debugger-path>` after packaging. The debugger is GDB on Linux and LLDB on macOS. Each host skips the other host's OS and the remaining non-native operating systems. The command verifies the archive and runs the upstream functional test graph with the compiler extracted from those bytes.

On macOS arm64, run `make qualify BUILD_DIR=<build-directory> TARGET=aarch64-macos DEBUGGER=/usr/bin/lldb`.

The qualification step inherits the tests in the pinned Zig 0.17.1 `test` aggregate. It omits the formatter gate and the prerequisite that would build another compiler. The upstream test graph uses the invoking executable through `b.graph.zig_exe`.

The Linux run retains the X86, AArch64, BPF, and WebAssembly target markers and every optimize mode. The upstream target matrices apply the Darwin, FreeBSD, NetBSD, OpenBSD, SPIR-V, and Windows exclusions. The same target filters omit the standalone `compile_asm` and `install_raw_hex` cases, which need LLVM's ARM32 backend. Standalone Windows entry and resource cases still exercise the retained x86 code generator and COFF tooling. The command does not accept fixture-name filters, skip-LLVM switches, or reduced optimization matrices.

The official x86-64 Zig 0.17.1 archive supplies the oracle. Both compilers run the same patched test source and platform selection with independent local and global caches.

Each lane writes `<lane>-inputs.json` before it starts: compiler, archive, fixture tree, and debugger digests, options, umask, and start time. When the lane ends, `<lane>.json` adds its exit status, test counts, failed step and test names, and finish time, so an interrupted comparison keeps every finished lane's result. `results.json` follows the candidate lane and lists any candidate-only failures. A missing summary, empty run, failure, differing summary, or differing set of failed steps and tests leaves the matrix open for review. Matching counts alone never pass: a candidate can trade one failure for another.

The functional child processes use umask `022`. The upstream tar test checks group and other execute bits on extracted files.

Run `make qualify-extracted BUILD_DIR=<build-directory>` separately for the relocated installation and native consumer fixtures. Linux also runs the glibc container fixture.

The downstream consumer baseline is `joshuarli/big-pile-of-zig@c3890acf91b00b5b9f766c7ae620aaa29cb56068`. Use the launcher change at `03ea7fea9e9b3349fb4d0c16c722ba0817effb03` for the candidate. Verify and extract the stage 2 archive, then set `ZIG_CANDIDATE_PREFIX` and `ZIG_CANDIDATE_PAYLOAD_SHA256` as described in the consumer's `docs/commands.md`. The launcher verifies the extracted file contents and the compiler's version before executing the command with matching `ZIG_EXE` and `ZIG_LIB_DIR`.

Run `VERIFY_EXECUTION=native ./zig build verify` on the same host with independent caches for the bundled compiler and the owned candidate. Compare reported test failures by lane. Confirm which compiler each gate used, including any isolated consumer it constructs.
