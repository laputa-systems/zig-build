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
| `copies` | Local, field, slice and function-return aliases |
| `transfer` | Callee frees; caller double frees or reads |
| `control_flow` | Conditional free and loop free across a join |
| `cleanup` | Deferred use and error-path cleanup with an escaped alias |
| `escape` | Returned stack pointer, stack free and stored callback context |
| `calls` | Indirect freeing call |
| `arena` | Deinit and reset invalidation |
| `container` | Element pointer and slice across a growing ArrayList |
| `disjoint` | Alternating writes to disjoint fields (accepted), and writes through two runtime-indexed elements, which are `unproven` without an index-disjointness contract |
| `constness` | Mutable value pointer from a const receiver |
