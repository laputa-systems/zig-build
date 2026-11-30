# Ownership fixture corpus

Run on Linux x86-64 from the repository root:

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" TMPDIR="$PWD/.work/tmp" sh bootstrap/buildlib-run -- -B spike/ownership/run.py fixtures
```

The buildlib bootstrap provides Python and buildlib. The runner fetches and verifies the official `zig-oracle-x86_64-linux` from `sources.lock.json` using the repository's fetch and unpack functions. It runs each program in Debug with its own local and global compiler caches. Each run writes its table and per-fixture combined output under `.work/tmp/ownership/run-*/`. The table is sorted by category and fixture name. A mismatch, invalid header, missing reciprocal pair, compiler error, or empty corpus fails the run.

Every standalone fixture begins with four `// key: value` lines:

- `expect`: `accepted`, `rejected`, or `unproven` under the ownership model. These are checker expectations, not Zig compiler verdicts.
- `pair`: the counterpart's basename without `.zig`; pairs must point to each other.
- `property`: `none` for accepted fixtures; the violated rule for rejected fixtures. An unproven case must name the missing contract.
- `runtime`: `clean` requires exit zero without a safety or allocator report; any other text requires that substring in combined output; `invisible: reason` means Debug runtime checks cannot see the bug: the run must exit zero with no safety or allocator report, so a fixture that Debug does catch has to declare that diagnostic instead. Debug's allocator unmaps freed pages, so a stale heap read declares `Segmentation fault at address`. Every program emits a start marker; compilation errors and failure to reach `main` always fail.

The expected verdicts are the model's ground truth; the runtime result is supporting evidence, not an ownership checker. Accessing dead storage can crash or happen to succeed, depending on allocator and platform. Fixtures use `std.heap.DebugAllocator` and do not depend on a particular value from invalid memory.

| Category | Cases |
| --- | --- |
| `copies` | Local, field, slice and function-return aliases, and a pointer stored in a `var` and reloaded |
| `transfer` | Callee frees; caller double frees or reads |
| `control_flow` | Conditional free and loop free across a join |
| `cleanup` | Deferred use and error-path cleanup with an escaped alias |
| `escape` | Returned stack pointer, stack free and stored callback context |
| `calls` | Freeing call through a comptime-known function pointer, and a runtime function pointer that is `unproven` without a callback contract |
| `arena` | Deinit and reset invalidation, and deinit through a by-value copy, which is `unproven` without a copy contract |
| `container` | Element pointer and slice across a growing ArrayList |
| `disjoint` | Alternating writes to disjoint fields (accepted); writes through two runtime-indexed elements, which are `unproven` without an index-disjointness contract; and two live pointers to one field, which strict mode rejects |
| `constness` | Mutable value pointer from a const receiver |

## BorrIR comparison

Run from this worktree on Linux x86-64:

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" TMPDIR="$PWD/.work/tmp" sh bootstrap/buildlib-run -- -B spike/ownership/run.py borrir
```

The lane fetches the pinned BorrIR archive and official Zig compiler, verifies their digests, builds the BorrIR core and CLI with the recorded Rust compiler and locked dependencies, and runs the 14 core tests. It verifies the locally available owned SDK archive against its release manifest. The SDK omits `llvm-as` and `opt`, so its `clang -x ir -c` validates each module; the lane also requires it to reject `llvm/invalid/undefined.ll`. SDK archives must be present in the sibling `llvm-prebuilt-musl/dist/release` directory. Scratch artifacts go under `.work/tmp`.

Zig compiles each fixture in Debug, producing both `--verbose-llvm-ir` pre-pipeline text and `-femit-llvm-ir` post-pipeline text. The table reports whether the SDK's Clang accepts the pre-pipeline text, including its first path-free error, and validates the post-pipeline text, then builds the fixture again with `-fstrip` and sends that stripped post-pipeline module to BorrIR as `zig-O0-strip`. Stripping debug info removes the `#dbg_declare` records BorrIR's parser does not know; the stripped module is still validated before BorrIR sees it. In Zig 0.17.1, `src/Compilation.zig:3242-3263` assigns the pre- and post-IR paths, `src/codegen/llvm.zig:524-535` writes the former before conversion to bitcode, and `src/zig_llvm.cpp:380-413` runs the O0 pipeline before writing the latter.

The official compiler embeds LLVM 22.1.8. Its [O0 pipeline](https://github.com/llvm/llvm-project/blob/llvmorg-22.1.8/llvm/lib/Passes/PassBuilderPipelines.cpp#L2314) schedules entry/exit instrumentation, always-inlining without lifetime intrinsics, the conditional coroutine wrapper (CoroEarly, CoroSplit, CoroCleanup, and GlobalDCE), allocation-token processing for non-LTO, and annotation remarks; profiling, matrix, merge-functions, extension callbacks, and LTO passes are conditional. Zig's `zig_llvm.cpp:284-290,322-367` disables merge-functions, unrolling, and vectorization in Debug; its callbacks conditionally add the verifier and, when enabled, sanitizer coverage or thread-sanitizer passes. Thus O0 output may differ materially from the pre-pipeline module.

BorrIR sees the complete module, including library code; a parser error is reported as `parse-error`, not an ownership verdict. Notes show the first parse error without its path. `unproven` expectations have `n/a` agreement. Fixture expectations define the model; BorrIR is only a comparison implementation. Disagreements do not fail the lane.

### Results at `5ba6b2f`

On the hand-written LLVM fixtures, BorrIR agrees with the expected verdict for `direct_uaf` and `borrow_one_block`. It accepts the reloaded-slot use-after-free, the stack `free`, the identity alias, the helper free, and the borrow split across blocks. It rejects both valid patterns, the unannotated helper free and the sequential aliased writes. This reproduces the external audit.

It parses none of the 40 Zig modules. With debug info it fails on `#dbg_declare` records; stripped, it fails on `unclosed ( in function signature`. Each module carries the standard-library code the fixture pulls in, and BorrIR's hand-written IR parser does not cover what a real compiler emits. BorrIR therefore cannot serve even as a comparison for Zig programs; the Zig fixtures' only ground truth is their declared expectations and Debug runtime behaviour (O1).

All 40 pre-pipeline dumps from the official 0.17.1 compiler fail LLVM's parser with `expected metadata after comma`, the textual-IR printer bug that `zig-build` patch `0022` fixes.

The `disjoint` expectations assume the checker's strict mode (design rule R4). Zig itself permits aliasing writes, so `overlap_invalid` runs cleanly and is `rejected` only under that rule.
