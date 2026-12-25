Prefix: ZIG
Next: 6

# Open work
### ZIG-1 · P3 · Define numeric build-time and binary-size gates for the distributed Zig

- **Area:** Performance
- **Where:** docs/roadmap.md (item 17, Optimization); docs/evidence.md
- **Problem:** The build-repo contract defines no numeric performance gates, so the campaign can only measure and log build time, binary size and startup rather than gate on them. A later regression in compile time or artifact size has no threshold to fail against, and each future change must re-derive a baseline.
- **Recommendation:** After the first verified prerelease, record median build time and binary size per target in docs/evidence.md and add explicit thresholds to the root Makefile.
- **Fix with:** make-it-fast
- **Effort:** S

### ZIG-3 · P3 · Zig 0.17.1's self-hosted backend exhausts memory on aarch64 macOS

- **Area:** Compiler
- **Where:** tests/provenance.sh (backend selection); upstream src/codegen/aarch64
- **Problem:** `zig build-exe main.zig -fno-llvm` with `pub fn main() void {}` grows past 2 GB within 5 s on m1-max (macOS 27.2.1, arm64) with the official 0.17.1 seed and the zig-build compiler alike; left running, memorystatus killed it at 80 GB of compressed memory and one run made the host reboot. provenance.sh therefore uses -fllvm off x86-64, so the non-LLVM backend is unqualified there.
- **Recommendation:** Reduce the empty-program case under a hard RSS cap, find the looping stage (codegen or MachO link), fix it in a laputa-systems/zig fork with an upstream draft, then restore -fno-llvm coverage on aarch64 hosts.
- **Fix with:** root-cause
- **Effort:** M

### ZIG-5 · P3 · Zig version output omits the maintainer footer, and --version fails

- **Area:** Owned-tool CLI
- **Where:** `patches/0008-identify-the-owned-compiler.patch`; https://github.com/joshuarli/usr/blob/728d4a2b/dotfiles/base/.agents/standards/design-cli.md#owned-tools
- **Problem:** `zig version` prints its version without the maintainer footer that the owned-tool contract asks for on a terminal, and `zig --version` exits 1.
- **Recommendation:** Make `zig --version` print what `zig version` prints. On a terminal, end the version output with the maintainer footer once. Keep the redirected output as it is, because scripts read it. Test both on a PTY and redirected. Build scripts parse `zig version`.
- **Acceptance:** A PTY test and a redirected test cover the version output, and the next release prints it.
- **Fix with:** none
- **Effort:** S

