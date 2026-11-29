# Qualify the Linux x86-64 compiler

Run `make qualify BUILD_DIR=<build-directory> TARGET=x86_64-linux-musl GDB=<absolute-gdb-path>` after packaging. The command verifies the archive and runs the upstream functional test graph with the compiler extracted from those bytes.

The qualification step inherits the tests in the pinned Zig 0.17.1 `test` aggregate. It omits the formatter gate and the prerequisite that would build another compiler. The upstream test graph uses the invoking executable through `b.graph.zig_exe`.

The Linux run retains the X86, AArch64, BPF, and WebAssembly target markers and every optimize mode. The upstream target matrices apply the Darwin, FreeBSD, NetBSD, OpenBSD, SPIR-V, and Windows exclusions. The same target filters omit the standalone `compile_asm` and `install_raw_hex` cases, which need LLVM's ARM32 backend. Standalone Windows entry and resource cases still exercise the retained x86 code generator and COFF tooling. The command does not accept fixture-name filters, skip-LLVM switches, or reduced optimization matrices.

The official x86-64 Zig 0.17.1 archive supplies the oracle. Both compilers run the same patched test source and platform selection with independent local and global caches. The report records the archive and debugger digests, exact options, compiler digests, exit statuses, and test counts. A missing summary, empty run, failure, or differing summary leaves the matrix open for review.

The functional child processes use umask `022`. The upstream tar test checks group and other execute bits on extracted files.

Run `make qualify-extracted` separately for the relocated installation and glibc consumer fixtures.

The downstream consumer checkout is `joshuarli/big-pile-of-zig@c3890acf91b00b5b9f766c7ae620aaa29cb56068`. Its `./zig` launcher verifies its bundled archive and extracted payload and selects that compiler unconditionally. Candidate qualification requires a verified compiler input through the launcher.
