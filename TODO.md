Prefix: ZIG
Next: 3

# Open work
### ZIG-1 · P3 · Define numeric build-time and binary-size gates for the distributed Zig

- **Area:** Performance
- **Where:** docs/roadmap.md (D17); docs/evidence.md
- **Problem:** The build-repo contract defines no numeric performance gates, so the campaign can only measure and log build time, binary size and startup rather than gate on them. A later regression in compile time or artifact size has no threshold to fail against, and each future change must re-derive a baseline.
- **Recommendation:** After the first verified prerelease, record median build time and binary size per target in docs/evidence.md and add explicit thresholds to the root Makefile.
- **Fix with:** make-it-fast
- **Effort:** S

### ZIG-2 · P3 · Zig's textual IR printer writes a double comma before a conditional branch's !prof

- **Area:** Compiler · LLVM text output
- **Where:** lib/std/zig/llvm/Builder.zig:11308 in the pinned 0.17.1 source (the br_cond case of the instruction printer)
- **Problem:** `--verbose-llvm-ir` writes `br i1 %8, label %Then1, label %Else1, , !prof !7, !dbg !6`, which LLVM's parser rejects with `expected metadata after comma`. The br_cond case sets `metadata_formatter.need_comma = true` and also passes the prefix `", !prof "`, so two commas are written; the switch case at line 11591 passes `"!prof "` and is correct. The official 0.17.1 compiler has the same defect. Only the textual dump is affected, not the bitcode Zig compiles from, but the ownership spike's pre-pipeline IR lane cannot use the dump. Reproduce: `export fn g(x: u8) u8 { return f(x) catch 1; }` with `fn f(x: u8) !u8 { if (x == 0) return error.Zero; return x; }`, then `zig build-obj -O Debug -fllvm t.zig --verbose-llvm-ir=pre.ll` and `clang -x ir -c pre.ll`.
- **Recommendation:** After the release is published, add a patch that changes the br_cond prefix to `"!prof "`. Its regression test should run `--verbose-llvm-ir` on the reproducer and require that the SDK's clang accepts the module. Leave an upstream draft in this repository for the Zig issue, without posting it.
- **Fix with:** none
- **Effort:** S

