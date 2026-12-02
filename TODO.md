Prefix: ZIG
Next: 7

# Open work
### ZIG-4 · P1 · Owned Zig rejects ARM NEON bfloat16 loads

- **Area:** Clang resource headers
- **Where:** scripts/build.py, tests/qual/extracted/smoke.sh, and joshuarli/ghostty pkg/highway
- **Problem:** Ghostty at d67649370f fails make lint with zig-build release-9572e4f3f4438a9abb2a97fb33c78e8488ad1e25. Compile a C file containing #include <arm_neon.h> and bfloat16x8_t load(const bfloat16_t *p) { return vld1q_bf16(p); } with zig cc -target aarch64-macos.13.0 -mcpu=apple_m1+bf16 -c fixture.c -o fixture.o. Upstream Zig 0.17.1 succeeds. The owned compiler fails on __builtin_neon_vld1q_bf16 in its bundled arm_neon.h. Using the linked LLVM 23.1.5 SDK's arm_neon.h, arm_bf16.h and arm_vector_types.h with -I makes the pinned compiler pass.
- **Recommendation:** Stage matching NEON resource headers from the verified LLVM SDK, add an extracted compiler fixture, qualify all supported release targets, then rerun Ghostty make lint before changing its compiler pin.
- **Fix with:** root-cause
- **Effort:** M

### ZIG-6 · P2 · Enforce a memory limit on compiler children in the build, qualification and test scripts

- **Area:** Tooling
- **Where:** scripts/qualify.py:107; scripts/build.py:165-283; scripts/package.py:140-147; tests/llvm-backends.sh, tests/provenance.sh, tests/clang-bridge.sh, tests/llvm-version.sh, tests/qual/extracted/smoke.sh; spike/ownership/air/structured_corpus.py:74, air/runner.py:42,162, air/check_*.py, air/regressions/check_probe_inputs.py
- **Problem:** These scripts start the Zig compiler or programs it built with no enforced memory limit. scripts/build.py passes Zig --maxrss, which declares a bound and does not kill a process that exceeds it; the qualification matrix relies on an outer container limit. On 2026-12-02 a native zig translate-c on macOS arm64 hit the ZIG-3 runaway and forced a reboot. Only the ownership scoreboard (spike/ownership/score/score.py run_capped) and the O6 corpus builders enforce a limit today.
- **Recommendation:** Give scripts/process.py run_owned an enforced resident-memory limit modelled on run_capped in spike/ownership/score/score.py, use it for every compiler and test child, add a ulimit line to each tests/*.sh entry, and route the spike/ownership/air runners through the same helper when O7 opens that directory. State the limit and the host it was sized for in docs/bootstrap.md.
- **Fix with:** isolate-effects
- **Effort:** M

### ZIG-1 · P3 · Define numeric build-time and binary-size gates for the distributed Zig

- **Area:** Performance
- **Where:** docs/roadmap.md (D17); docs/evidence.md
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

### ZIG-5 · P3 · Harden the ownership corpus builder scripts against interrupts and bad input

- **Area:** Tooling
- **Where:** spike/ownership/corpora/juliet/build.py; spike/ownership/corpora/mutants/oracle.py; spike/ownership/corpora/mutants/generate.py
- **Problem:** The standards review of the O6 corpus builders found that build.py and oracle.py keep running queued work after a failure or Ctrl-C and have no signal policy; an interrupted build.py leaves a partial output directory that the next run refuses; oracle.py records a child killed by Ctrl-C as a compile error or abnormal exit and treats it as done on resume, fails on a partial trailing results line, leaks its tar process when ssh fails, and interpolates the remote scratch path unquoted; build.py never checks the archive digest in juliet.lock.json; generate.py and oracle.py lack CLI help and generate.py lacks input annotations. The scripts ran correctly once to build the pinned corpora, and the scoreboard verifies their output by digest, so the defects affect only a future rebuild. corpora/variants/verify.py hard-codes the host lisa and corpora/mutants/oracle.py defaults --host to it, which is one machine's name.
- **Recommendation:** Route both tools through scripts/process.py run_cli and run_owned, cancel queued futures on the first failure, write outputs through a temporary directory with an atomic rename, verify the Juliet archive digest before translating, quote the remote path, and add help text and annotations.
- **Fix with:** isolate-effects
- **Effort:** M

