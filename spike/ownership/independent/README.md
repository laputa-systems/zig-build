# Independently authored pilot client

Six small Zig programs, three APIs, one valid and one invalid file each. They
were written by an independent Claude agent that did not see the checker, its
contracts, corpora, fixtures or scores. The agent read only the public API
sources of the BPOZ libraries and the Zig 0.17.1 standard library. Each invalid
file differs from its valid partner by the position of one statement, and has
one intended lifetime violation. No file marks the violation in a comment.

BPOZ pin: `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa` (library `libs/stdx`,
root `libs/stdx/src/root.zig`). Toolchain: Zig 0.17.1.

## Build and run

Set `BPOZ` to a checkout of the pin. Run from any scratch directory. Every file
is a single-threaded executable with a `main`.

```sh
# std.ArrayList: plain Zig, no dependency
zig build-exe spike/ownership/independent/arraylist_valid.zig
zig build-exe spike/ownership/independent/arraylist_invalid.zig

# stdx.intern.Pool and stdx.btree: add the stdx module
zig build-exe --dep stdx -Mroot=spike/ownership/independent/intern_valid.zig \
    -Mstdx=$BPOZ/libs/stdx/src/root.zig
```

The same two-line form applies to `intern_invalid`, `btree_valid` and
`btree_invalid`. The pin's launcher (`$BPOZ/zig`) is a pass-through to its
pinned 0.17.1 compiler.

## Expected verdicts

`expected.json` is the machine-readable form.

| File | API | Verdict | Violation (line) |
| --- | --- | --- | --- |
| arraylist_valid.zig | std.ArrayList | accepted | none |
| arraylist_invalid.zig | std.ArrayList | rejected | use-after-invalidation (40) |
| intern_valid.zig | stdx.intern.Pool | accepted | none |
| intern_invalid.zig | stdx.intern.Pool | rejected | use-after-free (42) |
| btree_valid.zig | stdx.btree.Auto | accepted | none |
| btree_invalid.zig | stdx.btree.Auto | rejected | use-after-invalidation (35) |

## Observed under ordinary Zig 0.17.1, Debug, DebugAllocator

| File | Exit | What happened |
| --- | --- | --- |
| arraylist_valid | 0 | prints `initial=88 grown=20004000 first=7 len=2000` |
| arraylist_invalid | 134 | segmentation fault reading `first.value` (line 40) |
| intern_valid | 0 | prints `interned=3008 name=return` |
| intern_invalid | 134 | segmentation fault in `std.mem.eql` on `return_name` (line 42) |
| btree_valid | 0 | prints `checked=300 removed=100 left=200` |
| btree_invalid | 1 | no crash; the write through the stale pointer is lost, so `error.Mismatch` at line 36 |
