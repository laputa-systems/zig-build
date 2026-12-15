Prefix: ZIG
Next: 5

# Open work
### ZIG-4 · P1 · Owned Zig rejects ARM NEON bfloat16 loads

- **Area:** Clang resource headers
- **Where:** scripts/build.py, cmake/arm_neon.h, tests/qual/extracted/smoke.sh, and joshuarli/ghostty pkg/highway
- **Problem:** Ghostty at d67649370f fails make lint with zig-build release-9572e4f3f4438a9abb2a97fb33c78e8488ad1e25. Compile a C file containing #include <arm_neon.h> and bfloat16x8_t load(const bfloat16_t *p) { return vld1q_bf16(p); } with zig cc -target aarch64-macos.13.0 -mcpu=apple_m1+bf16 -c fixture.c -o fixture.o. Upstream Zig 0.17.1 succeeds. The released compiler fails on __builtin_neon_vld1q_bf16 in its bundled arm_neon.h. Commit 53323f4 stages the LLVM SDK headers for Clang and adds an extracted fixture in tests/qual/extracted/smoke.sh, but no release contains it yet.
- **Recommendation:** Qualify all supported release targets with 53323f4, publish a new release, then rerun Ghostty make lint before changing its compiler pin.
- **Fix with:** root-cause
- **Effort:** M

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

