# AIR ownership prototype results

The corpus is `big-pile-of-zig` at `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`. The dumps were made at `05c8ef933a0bce9150c8f4fd87ea54b5c0ffad47`; `libs/stdx/src` has the same Git tree ID, `21cdd73d6ed0dd112e29678ae9cccf6b9da2c1b7`, at both revisions. All runs use the qualified-callee patch and the debug-extensions Zig 0.17.1 compiler described in the [rebuild instructions](../README.md#run-the-air-prototype). They use Debug and the self-hosted backend. The fixture verdicts use trusted contracts; they are not compiler verdicts.

The tables below use regular-expression contract identities from [contracts.py](contracts.py). The checker does not check contract bodies. `accepted` relies on those trusted boundaries and on inferred live or free-capable parameter requirements. An unknown instruction, missing effect, unresolved callee, recursive summary, or exhausted budget makes the affected function unproven. A known rule violation takes precedence over an unproven reason.

The prototype interprets visible root callees in the caller's state and carries separate normal and error exits. It does not implement the design's SCC summary fixpoint, loop widening, or recency split. It marks recursive summaries and repeated allocations unproven. The corpus results therefore measure this bounded prototype, not the design's ultimate false-positive or contract requirements. The results do not justify writing the Sema patch without further work.

## Commands

From the worktree, set the scratch variables and run the fixture command twice:

```sh
export TMPDIR="$PWD/.work/tmp"
export BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache"
sh bootstrap/buildlib-run -- -B spike/ownership/run.py air > "$TMPDIR/airzig/final-proof-1.log" 2> "$TMPDIR/airzig/final-proof-1.err"
sh bootstrap/buildlib-run -- -B spike/ownership/run.py air > "$TMPDIR/airzig/final-proof-2.log" 2> "$TMPDIR/airzig/final-proof-2.err"
cmp "$TMPDIR/airzig/final-proof-1.log" "$TMPDIR/airzig/final-proof-2.log"
```

Compile and analyze the corpus test roots:

```sh
ZIG="$PWD/.work/tmp/airzig/out/bin/zig"
CORPUS=/home/josh/repos/joshuarli/big-pile-of-zig
SRC="$CORPUS/libs/stdx/src"
git -C "$CORPUS" rev-parse HEAD
git -C "$CORPUS" rev-parse 05c8ef933a0bce9150c8f4fd87ea54b5c0ffad47:libs/stdx/src HEAD:libs/stdx/src
ZIG_GLOBAL_CACHE_DIR="$TMPDIR/airzig/bpoz-cache" "$ZIG" test -O Debug -fno-llvm \
  --verbose-air -fno-emit-bin "$SRC/intern.zig" > "$TMPDIR/airzig/intern-patched.log" 2>&1
ZIG_GLOBAL_CACHE_DIR="$TMPDIR/airzig/bpoz-cache-btree" "$ZIG" test -O Debug -fno-llvm \
  --verbose-air -fno-emit-bin --test-filter 'pointer stability guard' \
  "$SRC/btree.zig" > "$TMPDIR/airzig/btree-narrow.log" 2>&1
AIR_PROGRESS=1 python3 -B spike/ownership/air/runner.py module "$TMPDIR/airzig/intern-patched.log" \
  "$SRC/intern.zig" "$SRC" --visit-budget=20000 > "$TMPDIR/airzig/intern-v4-final.log" 2> "$TMPDIR/airzig/intern-v4-final.progress"
AIR_PROGRESS=1 python3 -B spike/ownership/air/runner.py module "$TMPDIR/airzig/btree-narrow.log" \
  "$SRC/btree.zig" "$SRC" --visit-budget=20000 > "$TMPDIR/airzig/btree-v4-final.log" 2> "$TMPDIR/airzig/btree-v4-final.progress"
```

The corpus budget is 20,000 instruction visits per checked root, including its callees. It is lower than the prototype's default 2,000,000. `budget:visits` is reported rather than accepted, so the cap contributes to the unproven count. Reasons can overlap within a function. The missing-effect count is distinct callee instances, not a count of contract declarations: a single contract pattern can cover several instances, and a body summary could replace a contract.

## Fixture tables

mode: strict
fixture | expected | checker | agreement | reason | trusted contracts used
--- | --- | --- | --- | --- | ---
arena/copy_deinit_unproven | unproven | unproven | yes | arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
arena/copy_deinit_valid | accepted | unproven | no | arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
arena/deinit_invalid | rejected | rejected | yes | R1(borrow=13:43,invalidated=15:17,use=6:42), arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?
arena/deinit_valid | accepted | unproven | no | arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?
arena/reset_invalid | rejected | rejected | yes | R1(borrow=13:43,invalidated=15:20,use=6:42), arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.ArenaAllocator\.reset, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?
arena/reset_valid | accepted | unproven | no | arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.ArenaAllocator\.reset, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?
calls/indirect_invalid | rejected | rejected | yes | R1(borrow=13:27,invalidated=7:55,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
calls/indirect_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
calls/runtime_pointer_unproven | unproven | unproven | yes | unresolved-callee | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
calls/runtime_pointer_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
cleanup/defer_invalid | rejected | rejected | yes | R1(borrow=12:27,invalidated=15:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
cleanup/defer_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
cleanup/errdefer_invalid | rejected | rejected | yes | R1(borrow=9:27,invalidated=11:23,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
cleanup/errdefer_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
constness/mutable_value_invalid | rejected | rejected | yes | R1(borrow=16:27,invalidated=19:14,use=6:42), unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
constness/mutable_value_valid | accepted | unproven | no | unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
container/element_invalid | rejected | unproven | no | missing-effect, unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError
container/element_valid | accepted | unproven | no | missing-effect, unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError
container/slice_invalid | rejected | unproven | no | missing-effect, unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError
container/slice_valid | accepted | unproven | no | missing-effect, unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError
control_flow/branch_join_invalid | rejected | rejected | yes | R1(borrow=12:27,invalidated=14:30,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
control_flow/branch_join_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
control_flow/loop_join_invalid | rejected | rejected | yes | R1(borrow=12:27,invalidated=14:31,use=6:42), R2(borrow=12:27,invalidated=14:31,use=14:31) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
control_flow/loop_join_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/field_invalid | rejected | rejected | yes | R1(borrow=14:27,invalidated=17:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/field_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/local_invalid | rejected | rejected | yes | R1(borrow=14:27,invalidated=17:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/local_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/return_invalid | rejected | rejected | yes | R1(borrow=14:27,invalidated=17:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/return_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/slice_invalid | rejected | unproven | no | unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/slice_valid | accepted | unproven | no | unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/var_reload_invalid | rejected | rejected | yes | R1(borrow=12:27,invalidated=17:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
copies/var_reload_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
disjoint/dynamic_index_unproven | unproven | unproven | yes | possible-overlap | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.alloc(?:__func_\d+)?, mem\.Allocator\.free(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
disjoint/fields_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit
disjoint/overlap_invalid | rejected | rejected | yes | R4(borrow=11:21,invalidated=14:9,use=15:5), R4(borrow=11:21,invalidated=14:9,use=15:9), R4(borrow=11:21,invalidated=14:9,use=6:42), R4(borrow=12:21,invalidated=13:9,use=14:5), R4(borrow=12:21,invalidated=13:9,use=14:9) | debug\.print(?:__func_\d+)?
disjoint/overlap_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?
escape/callback_context_invalid | rejected | rejected | yes | R3(borrow=8:39,invalidated=8:61,use=8:61), unresolved-callee | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit
escape/callback_context_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
escape/stack_free_invalid | rejected | rejected | yes | R2(borrow=12:5,invalidated=14:14,use=14:14) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, mem\.Allocator\.destroy(?:__func_\d+)?
escape/stack_free_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
escape/stack_invalid | rejected | rejected | yes | R3(borrow=8:27,invalidated=8:42,use=8:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit
escape/stack_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
transfer/double_free_invalid | rejected | rejected | yes | R2(borrow=13:27,invalidated=7:55,use=16:14) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
transfer/double_free_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
transfer/read_invalid | rejected | rejected | yes | R1(borrow=13:27,invalidated=7:55,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
transfer/read_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
agreement: 38/48

mode: default
fixture | expected | checker | agreement | reason | trusted contracts used
--- | --- | --- | --- | --- | ---
arena/copy_deinit_unproven | unproven | unproven | yes | arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
arena/copy_deinit_valid | accepted | unproven | no | arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
arena/deinit_invalid | rejected | rejected | yes | R1(borrow=13:43,invalidated=15:17,use=6:42), arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?
arena/deinit_valid | accepted | unproven | no | arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?
arena/reset_invalid | rejected | rejected | yes | R1(borrow=13:43,invalidated=15:20,use=6:42), arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.ArenaAllocator\.reset, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?
arena/reset_valid | accepted | unproven | no | arena-origin | debug\.print(?:__func_\d+)?, heap\.ArenaAllocator\.allocator, heap\.ArenaAllocator\.deinit, heap\.ArenaAllocator\.init, heap\.ArenaAllocator\.reset, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?
calls/indirect_invalid | rejected | rejected | yes | R1(borrow=13:27,invalidated=7:55,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
calls/indirect_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
calls/runtime_pointer_unproven | unproven | unproven | yes | unresolved-callee | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
calls/runtime_pointer_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
cleanup/defer_invalid | rejected | rejected | yes | R1(borrow=12:27,invalidated=15:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
cleanup/defer_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
cleanup/errdefer_invalid | rejected | rejected | yes | R1(borrow=9:27,invalidated=11:23,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
cleanup/errdefer_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
constness/mutable_value_invalid | rejected | rejected | yes | R1(borrow=16:27,invalidated=19:14,use=6:42), unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
constness/mutable_value_valid | accepted | unproven | no | unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
container/element_invalid | rejected | unproven | no | missing-effect, unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError
container/element_valid | accepted | unproven | no | missing-effect, unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError
container/slice_invalid | rejected | unproven | no | missing-effect, unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError
container/slice_valid | accepted | unproven | no | missing-effect, unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError
control_flow/branch_join_invalid | rejected | rejected | yes | R1(borrow=12:27,invalidated=14:30,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
control_flow/branch_join_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
control_flow/loop_join_invalid | rejected | rejected | yes | R1(borrow=12:27,invalidated=14:31,use=6:42), R2(borrow=12:27,invalidated=14:31,use=14:31) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
control_flow/loop_join_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/field_invalid | rejected | rejected | yes | R1(borrow=14:27,invalidated=17:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/field_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/local_invalid | rejected | rejected | yes | R1(borrow=14:27,invalidated=17:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/local_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/return_invalid | rejected | rejected | yes | R1(borrow=14:27,invalidated=17:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/return_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/slice_invalid | rejected | unproven | no | unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/slice_valid | accepted | unproven | no | unknown-provenance | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
copies/var_reload_invalid | rejected | rejected | yes | R1(borrow=12:27,invalidated=17:14,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
copies/var_reload_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
disjoint/dynamic_index_unproven | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.alloc(?:__func_\d+)?, mem\.Allocator\.free(?:__func_\d+)?, mem\.doNotOptimizeAway(?:__func_\d+)?
disjoint/fields_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit
disjoint/overlap_invalid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?
disjoint/overlap_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?
escape/callback_context_invalid | rejected | rejected | yes | R3(borrow=8:39,invalidated=8:61,use=8:61), unresolved-callee | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit
escape/callback_context_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
escape/stack_free_invalid | rejected | rejected | yes | R2(borrow=12:5,invalidated=14:14,use=14:14) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, mem\.Allocator\.destroy(?:__func_\d+)?
escape/stack_free_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
escape/stack_invalid | rejected | rejected | yes | R3(borrow=8:27,invalidated=8:42,use=8:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit
escape/stack_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
transfer/double_free_invalid | rejected | rejected | yes | R2(borrow=13:27,invalidated=7:55,use=16:14) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
transfer/double_free_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
transfer/read_invalid | rejected | rejected | yes | R1(borrow=13:27,invalidated=7:55,use=6:42) | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
transfer/read_valid | accepted | accepted | yes | - | debug\.print(?:__func_\d+)?, heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator, heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit, lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
agreement: 38/48


Both fixture commands exited 0. `cmp` exited 0. Both outputs have SHA-256 `ca17db0ca126d6ba606cf75178b89456f6185dfcc3ee0c8029298b7e83edef18`.

The ten disagreements in each mode are prototype limitations:

- `arena/copy_deinit_valid`, `arena/deinit_valid`, and `arena/reset_valid`: the prototype cannot establish the by-value arena origin and marks it unproven. The intended origin rule is in [design §4.1](../design.md#41-format).
- `constness/mutable_value_valid`: the prototype loses the returned value pointer through an aggregate and marks it unproven. The intended pointer provenance is in [design §1.4](../design.md#14-constness-getptrself-const-self-v).
- `container/element_invalid`, `container/element_valid`, `container/slice_invalid`, and `container/slice_valid`: the prototype lacks the ArrayList contracts and the full container-slot model. The intended contracts and call instantiation are in [design §4.1](../design.md#41-format) and [§5.3](../design.md#53-calls).
- `copies/slice_invalid` and `copies/slice_valid`: the prototype loses slice provenance. The model requires memory round trips to retain tokens in [design §5.2](../design.md#52-per-function-state-and-transfer).

None of these disagreements establishes a flaw in the model. They do establish that the prototype cannot answer those fixture cases.

## Corpus measurements


| Root | Instances | Accepted | Rejected | Unproven | Distinct trusted contracts | Distinct missing-effect callees | Unresolved call sites |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `intern.zig` and its relative imports | 230 | 33 | 2 | 195 | 3 | 41 | 0 |
| `btree.zig` and its relative imports | 51 | 6 | 0 | 45 | 3 | 4 | 0 |

Both compiler commands and both module checks exited 0. Both module checks used default mode, with R4 disabled. The counts are function instances, including relative imports in each root module. The unproven reason counts overlap. The following output includes every missing-effect callee and unresolved-call count:

```text
root: /home/josh/repos/joshuarli/big-pile-of-zig/libs/stdx/src/intern.zig
instances: 230
instruction visit budget per root including callees: 20000
verdicts: accepted=33, rejected=2, unproven=195
unproven reasons (overlapping): allocator-handle=1, budget:loop=16, budget:visits=45, error-refinement=21, inline-effects=24, loop-allocation-reuse=128, memory-copy=8, missing-effect=127, unknown-provenance=188, unsupported:add=126, unsupported:add_with_overflow=134, unsupported:array_elem_val=132, unsupported:bit_and=130, unsupported:bit_or=135, unsupported:cmp_eq=133, unsupported:cmp_gt=15, unsupported:cmp_gte=12, unsupported:cmp_lt=136, unsupported:cmp_lte=126, unsupported:ctz=128, unsupported:div_trunc=16, unsupported:errunion_payload_ptr_set=58, unsupported:int_cast=138, unsupported:is_non_err_ptr=58, unsupported:legalize_vec_elem_val=132, unsupported:legalize_vec_store_elem=132, unsupported:max=18, unsupported:mul_with_overflow=7, unsupported:mul_wrap=10, unsupported:optional_payload_ptr_set=4, unsupported:ptr_add=129, unsupported:ptr_slice_len_ptr=119, unsupported:shl=20, unsupported:shl_exact=132, unsupported:shr=117, unsupported:slice=9, unsupported:slice_elem_val=11, unsupported:splat=128, unsupported:sub_with_overflow=126, unsupported:xor=18
distinct contracts: 3
contracts: lang\.returnError, mem\.Allocator\.alloc(?:__func_\d+)?, mem\.Allocator\.free(?:__func_\d+)?
distinct missing-effect callees: 41
missing-effect callees: array_list.Aligned([]const u8,null).append, array_list.Aligned([]const u8,null).appendAssumeCapacity, array_list.Aligned([]const u8,null).deinit, array_list.Aligned([]const u8,null).ensureUnusedCapacity, array_list.Aligned(intern.Pool.Chunk,null).append, array_list.Aligned(intern.Pool.Chunk,null).deinit, debug.assert, hash_map.Custom(u16,u32,hash_map.AutoContext(u16),80).contains, hash_map.Custom(u16,u32,hash_map.AutoContext(u16),80).count, hash_map.Custom(u16,u32,hash_map.AutoContext(u16),80).deinit, hash_map.Custom(u16,u32,hash_map.AutoContext(u16),80).get, hash_map.Custom(u16,u32,hash_map.AutoContext(u16),80).put, hash_map.Custom(u16,u32,hash_map.AutoContext(u16),80).remove, hash_map.Custom(u16,u32,swiss.map.NarrowHashContext,80).contains, hash_map.Custom(u16,u32,swiss.map.NarrowHashContext,80).count, hash_map.Custom(u16,u32,swiss.map.NarrowHashContext,80).get, hash_map.Custom(u16,u32,swiss.map.NarrowHashContext,80).put, hash_map.StringContext.eql, hash_map.StringContext.hash, hash_map.getAutoEqlFn__struct_1032.eql, hash_map.getAutoEqlFn__struct_1074.eql, hash_map.getAutoHashFn__struct_1031.hash, hash_map.getAutoHashFn__struct_1073.hash, math.ceilPowerOfTwoAssert__func_1070, math.isPowerOfTwo__func_78, mem.Allocator.dupe__func_109, test_runner.fuzz__func_1018, testing.FailingAllocator.allocator, testing.FailingAllocator.init, testing.Smith.bytes, testing.checkAllAllocationFailures__func_962, testing.expect, testing.expectEqualInner__func_1019, testing.expectEqualInner__func_1022, testing.expectEqualInner__func_1024, testing.expectEqualInner__func_1085, testing.expectEqualInner__func_1098, testing.expectEqualInner__func_1100, testing.expectEqualInner__func_963, testing.expectError__func_1077, testing.refAllDecls__func_1097
distinct unresolved call sites: 0
rejected: swiss.map.test.custom context R2 borrow=137:13 invalidated=306:21 use=306:21
rejected: swiss.map.test.custom context R2 borrow=137:13 invalidated=306:21 use=307:21
rejected: swiss.map.test.custom context R2 borrow=137:13 invalidated=307:21 use=308:21
rejected: swiss.map.test.custom context R2 borrow=137:13 invalidated=423:21 use=423:21
rejected: swiss.map.test.custom context R2 borrow=137:13 invalidated=423:21 use=424:21
rejected: swiss.map.test.custom context R2 borrow=137:13 invalidated=424:21 use=425:21
rejected: swiss.map.test.ensureTotalCapacity R1 borrow=213:56 invalidated=307:21 use=213:56
rejected: swiss.map.test.ensureTotalCapacity R1 borrow=299:29 invalidated=306:21 use=299:29
rejected: swiss.map.test.ensureTotalCapacity R1 borrow=300:50 invalidated=307:21 use=300:50
rejected: swiss.map.test.ensureTotalCapacity R1 borrow=301:70 invalidated=307:21 use=301:70
rejected: swiss.map.test.ensureTotalCapacity R1 borrow=302:48 invalidated=308:21 use=302:48
rejected: swiss.map.test.ensureTotalCapacity R2 borrow=280:43 invalidated=306:21 use=423:21
rejected: swiss.map.test.ensureTotalCapacity R2 borrow=282:43 invalidated=307:21 use=424:21
rejected: swiss.map.test.ensureTotalCapacity R2 borrow=284:45 invalidated=308:21 use=425:21
root: /home/josh/repos/joshuarli/big-pile-of-zig/libs/stdx/src/btree.zig
instances: 51
instruction visit budget per root including callees: 20000
verdicts: accepted=6, rejected=0, unproven=45
unproven reasons (overlapping): budget:visits=3, inline-effects=2, loop-allocation-reuse=20, memory-copy=7, missing-effect=37, recursive-summary=2, unknown-provenance=38, unsupported:add_with_overflow=24, unsupported:array_elem_val=9, unsupported:bit_or=7, unsupported:byte_swap=2, unsupported:clz=14, unsupported:cmp_eq=10, unsupported:cmp_gt=15, unsupported:cmp_gte=7, unsupported:cmp_lt=24, unsupported:cmp_lte=12, unsupported:cmp_neq=15, unsupported:div_trunc=14, unsupported:errunion_payload_ptr_set=3, unsupported:field_parent_ptr=24, unsupported:int_cast=32, unsupported:is_named_enum_value=7, unsupported:is_non_err_ptr=3, unsupported:legalize_vec_elem_val=9, unsupported:legalize_vec_store_elem=9, unsupported:min=19, unsupported:ptr_add=20, unsupported:ptr_slice_len_ptr=2, unsupported:reduce=9, unsupported:shl=25, unsupported:shr=23, unsupported:slice=14, unsupported:splat=9, unsupported:sub=12, unsupported:sub_with_overflow=12, unsupported:sub_wrap=9, unsupported:xor=14
distinct contracts: 3
contracts: lang\.returnError, mem\.Allocator\.create(?:__func_\d+)?, mem\.Allocator\.destroy(?:__func_\d+)?
distinct missing-effect callees: 4
missing-effect callees: debug.assert, math.order__func_963, math.order__func_981, testing.refAllDecls__func_962
distinct unresolved call sites: 0
```

The two rejected intern-root instances are both false positives of the prototype:

| Rejected function | Source and diagnostics | Judgment |
| --- | --- | --- |
| `swiss.map.test.custom context` | `libs/stdx/src/swiss/map.zig:1046`; R2 sites are listed above at lines 306–308 and 423–425, with borrow at 137. | False positive: the checker conflates the by-value initializer and map fields, including the initial empty slices. `initContext` initializes those slices empty at lines 135–144; allocator `free` returns for a zero-length slice (`lib/std/mem/Allocator.zig:474`), which the prototype's free effect does not model. |
| `swiss.map.test.ensureTotalCapacity` | `libs/stdx/src/swiss/map.zig:814`; R1 and R2 sites are listed above at lines 213, 280–284, 299–308, and 423–425. | False positive: `resize` allocates new arrays at lines 280–284, assigns them to the map at 291–293, copies from the old arrays at 298–303, and only then frees the old arrays at 306–308. The prototype merges these generations and loses the strong updates. |

The tables above were recorded at `52643ae`. The section below supersedes their judgment of these two rejections.

## Coherent model for the supported subset

An external review at `52643ae` found three unsafe programs that the checker accepted in default mode, and each is now a regression in [test_checker.py](test_checker.py):

- A helper returning `noreturn` that reads freed memory was accepted, because the call handler ended the path before applying the callee. A call now applies its callee's body or contract and only then drops the caller continuation. Only the trusted `panic` contract for `debug.FullPanic(debug.defaultPanic)` handlers, which reads its arguments, avoids analysing the body.
- Destroying a pointer to an interior field of a heap allocation was accepted, because `free` ignored the pointer's path. A freed token now needs the allocation base: a field path is rejected (R2), and an element or unknown path is `unproven(free-base)`. A free must also match the allocating operation (`create` with `destroy`, `alloc` with `free`), or it is `unproven(free-extent)`.
- Replacing a struct's pointer field, freeing the replacement, and dereferencing that field of a whole-struct reload was accepted, because the parent cell kept the stale aggregate. A store now replaces every cell below its place and rebuilds every enclosing aggregate from its fields. The valid counterpart, which frees the original instead, was falsely rejected before; it is now accepted.

The two recorded BPOZ rejections had three causes:

- **Empty slices read as a global region.** The checker read the empty-slice constant `<[]u8, &.{}[0..0]>` (from `initContext`, `libs/stdx/src/swiss/map.zig:137`) as the address of a global region named `.`. It did the same for the whole `.empty` map constant, `<Map, .{ .ctrl = &.{}[0..0], … }>`, which therefore had no field breakdown. Freeing the old arrays in `resize` and `deinit` then looked like a free of a global region. A constant `X[a..a]` is now a zero-length value with no region, and `free` of one has no effect, matching `lib/std/mem/Allocator.zig:474`. Constant aggregates are now split into fields in AIR's field-index order. An allocator handle's identity is its `.ptr` field.
- **Exit joins paired one exit's pointer with another exit's free.** `ensureTotalCapacity` returns either early, with `ctrl` holding the live first generation, or after `resize`, with that generation freed and `ctrl` holding the second. The union of the two exits held both generations and marked the first dead, so `deinit` looked like a double free. Exit status is now joined by reachability (design §5.2). A region dead on only some exits stays dead only if one of those exits can still reach it. SSA values leave the environment at their AIR last use, and a returning frame's stack cells are discarded; before that, an earlier call's `resize` locals kept the first generation reachable.
- **Verdicts depended on Python's hash seed.** The loop fixpoint compared `repr()` strings of states, and equal frozensets can print in different orders. A loop could then miss its fixpoint and spend the visit budget, and where the budget cut off decided the verdict. With seeds 0–3, the `52643ae` checker rejected `ensureTotalCapacity` under three seeds and left it unproven under one. State signatures are now canonical. Every corpus comparison below was repeated under two seeds with identical per-function verdicts.

Both functions are now `unproven`, with named causes that include `allocation-generation`, `maybe-dead`, `missing-effect` and unsupported scalar operations. The recency split from design §5.2 is still missing, so a dead-region access through an allocation site that ran again in the same frame is `unproven(allocation-generation)`, never accepted or rejected.

### Visible assumptions and the check mode

`runner.py module … --records=PATH` writes one JSON record per function instance, with the fields described in design §5.8. Twelve of the 33 accepted `intern.zig` instances, and two of the six accepted `btree.zig` instances, are accepted only under parameter requirements, which their callers must discharge. `run.py air --check`, `runner.py fixtures --check` and `runner.py module … --check` exit 1 on any disagreement, any unexpected `unproven`, any unaccepted module function, or an empty selection, and list each failure. Measurement mode still exits 0. The fixture check currently fails on the ten known disagreements in each mode.

The trusted `debug.print` contract now covers only argument tuples of integers, floats, bools and byte strings; another instance is `unproven(contract-scope)`. Every fixture print passes `struct { u8 }`, `struct { u16 }` or an empty tuple.

### Re-run

The re-run used macOS arm64, this commit, and BPOZ `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`. The prototype compiler was built from the same pinned source and patch with the official `zig-aarch64-macos-0.17.1` (7 minutes). Every dump targets `x86_64-linux`, and the fixture lane now passes `-target x86_64-linux` itself, so dumps no longer depend on the host. With the same dumps, the `52643ae` checker reproduces the recorded results: 38/48 fixture agreement in both modes, `intern.zig` with 33 accepted, 2 rejected and 195 unproven, and `btree.zig` with 6, 0 and 45.

| Run | `52643ae` checker | This checker |
| --- | --- | --- |
| Fixtures, strict and default mode | 38/48 agreement | 38/48 agreement; every fixture's verdict and reasons unchanged |
| `intern.zig` with relative imports | 33 accepted, 2 rejected, 195 unproven | 33 accepted, 0 rejected, 197 unproven; only the two swiss-map tests changed |
| `btree.zig` with relative imports | 6 accepted, 0 rejected, 45 unproven | unchanged, per function |
| `intern.zig` wall time, one run | 85.2 s | 42.4 s; loops now stop at their fixpoint |

The fixture comparison re-checks the lane's dumps with each checker's `runner.analyze_fixture`. The corpus comparison checks each function instance with both checkers and diffs the verdicts. Corpus dump commands are those in **Commands**, with `-target x86_64-linux` added.

## BPOZ client pairs (O3c, in progress)

`bpoz/intern_growth_valid.zig` keeps an interned name across 600 further interns, which force new chunks, `names` growth and `ids` table growth, and reads it before `pool.deinit`. `bpoz/intern_destroy_invalid.zig` reads it after `pool.deinit`. `runner.py clients` reports both as `unproven`. Neither is rejected, so the valid client has no false positive, and the invalid client is not yet rejected for the right reason. The 0/2 agreement does not meet `O3c`.

Changes on the way:

- Scalar operations produce integers whatever their operands' provenance. Pointer arithmetic, slice construction, slice field pointers, error-union and optional payload pointers, element loads and stores, atomics and `@memcpy` keep provenance. Every unsupported instruction in the two clients is gone.
- Trusted contracts now cover `ArrayList` growth, append, `appendAssumeCapacity`, `addOne`, `pop`, `allocatedSlice` and `deinit`, plus `debug.assert`, `math.isPowerOfTwo` and `hash_map.StringContext` hashing and equality. No missing effect remains in the clients. Growth moves the elements to a fresh region from that call site and frees the old storage, because growing invalidates element pointers.
- Per-site generation counters, normalised only at loop heads (current, previous, summary), replace `allocation-generation`. A buffer replaced in a loop is now accepted, and a read of the just-freed buffer is rejected.
- Branch and loop joins use the reachability rule from function exits. A free whose pointer may name several valid regions is not a violation.

What still blocks the pair:

- `maybe-dead` in `swiss` `probe` and `matchH2`. The pool's `ids` table can come from either of two `grow` call sites in the first `intern` call, so the merged table field names two regions, and the free of the old table leaves both possibly dead. Giving each logical object one name, by naming callee frames by callee or by renaming same-role regions at joins, removed this case but produced definite false rejections at later joins, so both were reverted. The cause is correlation lost at joins (design §5.2), and the next step is bounded path sensitivity.
- `unknown-provenance` from reading `keys[slot]` cells of a freshly allocated table that were never written on that path. The control bytes guard those reads, and the checker does not correlate them.
- The two `container` valid fixtures are `unproven` for the same loop-head reason: `items` is either the pre-loop buffer or the loop's buffer.

| Run | Previous commit (`aa6f217`) | This commit |
| --- | --- | --- |
| Fixtures, strict and default | 38/48 agreement | 40/48: both `container` invalid fixtures are rejected (R1, invalidated at `append`) |
| `intern.zig` with relative imports | 33 accepted, 0 rejected, 197 unproven | 44 accepted, 0 rejected, 186 unproven |
| `btree.zig` with relative imports | 6 accepted, 0 rejected, 45 unproven | 17 accepted, 0 rejected, 34 unproven |
| BPOZ clients | none | 0/2 agreement, both `unproven` |

Every corpus change is from `unproven` to accepted, identical under two hash seeds. The `clients` lane took 2 minutes 8 seconds, most of it dumping.

The selected Python standard asks for pinned `ruff` and `ty` checks. This repository has no pins for either tool, and neither tool is available in the buildlib environment. Those checks were not run. The Python standard library regression suite passed; its command is:

```sh
BUILDLIB_CACHE="$PWD/.work/tmp/buildlib-cache" TMPDIR="$PWD/.work/tmp" sh bootstrap/buildlib-run -- -B -m unittest discover -s spike/ownership/air -p 'test_*.py' -v
```

## Step A: domain invariants (O3c)

Step A fixes the three state-model defects an external review found at `02061ec`, and it changes no other verdict except the copy case below.

- **Semantic equality covers every transfer-relevant fact.** `state_signature` now includes region kind, allocator owner, extent, generation counters, check bindings, the error-exit alternatives, the control destination and pending result, in addition to status, lifetime certainty, memory, environment and suspensions. Regressions compare states that differ only in lifetime certainty, owner, kind, extent, generation or a check binding.
- **Summaries take only weak updates.** `memory_store` performs a strong update only when the place is one token in a non-summary region. A store through a `#0` region unions the old and new values, so one summary object can no longer erase its siblings; `test_summary_region_takes_only_weak_updates` pins that law.
- **Copies replace destination provenance or poison it.** A copy reads the cell at each source token, including an aggregate's fields or its descendant element cells. It then replaces the pointer contents of every destination cell under the copied place, and of the wildcard element cell, so the destination's old pointers do not survive. When the source's contents are not modelled, the destination is poisoned and the function is `unproven(memory-copy)`. Regressions cover a pointer carried by a copy (`rejected` after its free), a destination whose dead old pointer must not survive the copy (`accepted`), and an unmodelled source (`unproven`).
- **Scalar, pointer, uninitialised and unknown stay distinct.** A pointer load from a cell with no stored tokens is poisoned; a scalar load of the same kind of cell returns an integer. `test_uninitialised_cell_is_unknown_for_pointers_but_scalar_for_bytes` pins both.

The suite has 44 tests and passes. Fixtures remain 40/48 in both modes. `intern.zig` remains 44 accepted, 0 rejected and 186 unproven per function. `btree.zig` moves from 17 accepted and 34 unproven to 16 and 35: `btree.map.bytesWindow` reads a key window with a byte copy from a slice whose contents the checker does not model, so it is now `unproven(memory-copy)` instead of an unjustified acceptance. Both corpus verdict files are identical under `PYTHONHASHSEED=0` and `1`.

## Step B: bounded disjunction and predicates (O3c)

The interpreter now carries a bounded set of complete configurations instead of one merged state. A configuration is the SSA environment, memory, region kind/status/owner/extent/generation, suspensions, saved caller environments, error alternatives, constraints and diagnostics. Branch arms, helper returns, loop heads and error exits all keep alternatives; a join normalizes generations, orders by semantic signature, and retains up to *k* = 4 configurations per control destination. Facts that only refine feasibility (assumptions) and the initialised-cell set are joined inside an otherwise identical group.

When more than *k* configurations reach one destination they are merged, the site is recorded in `merges`, and a violation witnessed only by the merged configuration is reported as `unproven(merged-alternatives:…)`; a merged configuration never produces a definite rejection. Loop heads run the body to a fixpoint over the retained set, normalising the per-site generation counters at each head. Error exits and the call's success fact are kept with the configuration, so a dead normal or error arm is pruned by `is_non_err` and by a `try`.

The predicate model tracks integer and boolean constants, folds `cmp_*`, arithmetic, `is_non_null`/`is_null` and `int_from_bool`, records assumptions for repeated branch conditions, and tracks initialised cells separately from unknown provenance. `assume` rejects a configuration that contradicts an assumption. Byte slices and byte allocations are typed as bytes, so a byte-to-byte copy transfers no pointer provenance; a copy from an unmodelled non-byte source still poisons the destination and reports `memory-copy`.

Regressions: a conditional replacement from two allocation sites is accepted and its stale alias rejected in both arm orders; the same holds through helper returns and the error path (`cleanup/errdefer_*`); a known-false arm is pruned; a repeated condition excludes the incompatible path; five alternatives at one join merge and report the merge site instead of dropping one; a byte-to-byte copy is accepted without `memory-copy`. The suite has 50 tests and passes.

Measured with the same dumps and a 20,000-visit budget:

| Run | Step A | Step B |
| --- | --- | --- |
| Fixtures, strict and default | 40/48 | 38/48 |
| `intern.zig` | 44 accepted, 0 rejected, 186 unproven | unchanged per function; 161.6 s |
| `btree.zig` | 16 accepted, 0 rejected, 35 unproven | unchanged per function; 17.5 s |
| BPOZ clients | 0/2, both unproven | 0/2, both `unproven(maybe-dead, unknown-provenance)` |

The fixture change is a precision loss, not a new acceptance: the container loops now create more than four configurations once assumptions and initialisation enter the configuration, so their valid fixtures are `unproven` instead of accepted, and `container/element_invalid` in default mode is `unproven` rather than rejected. The `merged-alternatives` reason names the merge. No fixture or corpus function changed from rejected to accepted, and no corpus function changed verdict at all.

The two client functions now reach the Swiss-map boundary rather than the allocation-name blocker: the pool's `get`/`put`/`deinit` calls are modelled by trusted contracts, and the remaining reasons are `maybe-dead` and `unknown-provenance` inside the pool's own copying and chunk bookkeeping. Step C owns those.

## Step C: intern clients, Swiss contracts, and teardown (O3c)

The intern pair now exercises the `swiss.String(u32)` boundary and the pool's own bodies. Contracts cover exactly the operations the pool calls:

- `get` reads the key and stored key bytes and has no lifetime effect;
- `put` retains a borrowed key descriptor, and table growth frees table storage but never key payloads; a failed `put` leaves the map's contents unchanged;
- `deinit` frees table storage without reading or freeing key bytes;
- `StringContext.hash`/`eql` read their byte arguments.

Regression tests pin the boundary: after `put` and map `deinit` the key bytes stay usable; `get` with freed key bytes is rejected by R1; a corrupted body that frees a copied payload before publishing it into a list is rejected by R1 when the list is read.

The pool bodies are analyzed, not trusted. That exposed three model defects, all fixed:

- A join that sees a region dead in only some merged configurations used to record it as definitely dead. It now records `maybe-dead`, so a partial merge cannot produce a false rejection. This removed the unsound rejections that had briefly raised fixture agreement to 40/48; the sound figure is 38/48.
- A weak update into an element cell that did not exist yet unioned an empty value with the stored aggregate, which marked the cell poisoned. The first write is now strong; subsequent writes union.
- A load of a known-empty slice was treated as unknown provenance. A zero-length value stays empty and its element access is not explored.

Container loops that free each element (pool `deinit` over chunks) are recognized as a collection teardown and checked once over the union of element cells, so the abstract induction variable cannot free the same element in two iterations. The check is a static taint from `slice_elem_val` through stores, field pointers and loads to a free contract; a teardown free is element-wise and therefore definite rather than ambiguous.

Measured on the pinned BPOZ clients with `k = 4`:

| Client | Expected | Step C | Reason |
| --- | --- | --- | --- |
| `intern_destroy_invalid` | rejected | rejected | `R1` borrow at `intern.zig:115:38`, invalidated by the pool `deinit` free at `101:49`, use at `7:49` |
| `intern_growth_valid` | accepted | unproven | `unknown-provenance` in `appendTo`/`copy` (`slice_elem_val` fields of moved chunk descriptors) and `maybe-dead` in `deinit` from merged list generations |

The destroy client now has the required rule, locations and trusted dependency list. The growth client still fails step C's acceptance: the pool's chunk descriptor array is a list of aggregates, and the textual model loses the aggregate's `bytes` field when the list grows past the alternative bound, so `appendTo` gets an unmodelled destination and `deinit` frees an element union that includes a dead descriptor generation. No false rejection occurs; the pair is 1/2 agreement at the default bound. The clients result lists 15 trusted contract patterns, including the three Swiss map operations.

## Step D: alternative-bound measurements (O3c)

All runs reuse the checked-in AIR dumps at a 20,000-instruction budget per root, so AIR generation is outside the timing. Wall time and peak resident memory are from `/usr/bin/time -l` around the whole process, including dump parsing; each cell is one run. Fixtures use the cached dumps and both modes.

| k | Fixtures | `intern.zig` accepted/rejected/unproven | `btree.zig` accepted/rejected/unproven |
| --- | --- | --- | --- |
| 1 | 36/48 | 45/0/185 | 20/0/31 |
| 2 | 38/48 | 45/0/185 | 18/0/33 |
| 4 | 38/48 | 45/0/185 | 17/0/34 |
| 8 | 38/48 | 45/0/185 | 17/0/34 |

| k | intern peak alternatives | forced merges | visits | loop iterations | wall s | peak MiB |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 15 | 168 | 924,621 | 19,052 | 74.9 | 83.7 |
| 2 | 15 | 145 | 1,965,199 | 65,840 | 169.1 | 82.7 |
| 4 | 46 | 140 | 2,379,764 | 72,998 | 164.6 | 83.3 |
| 8 | 54 | 134 | 2,495,248 | 50,617 | 147.0 | 84.4 |

| k | btree peak alternatives | forced merges | visits | loop iterations | wall s | peak MiB |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 4 | 39 | 162,862 | 1,539 | 8.7 | 64.0 |
| 2 | 6 | 29 | 300,110 | 2,129 | 17.3 | 65.3 |
| 4 | 10 | 26 | 334,125 | 1,687 | 17.4 | 66.1 |
| 8 | 18 | 23 | 355,279 | 1,931 | 18.9 | 68.4 |

| k | growth | destroy | client peak alternatives | client visits | client wall s | client peak MiB |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | unproven | unproven | 5 / 5 | 2,526 / 2,212 | 0.9 | 63.2 |
| 2 | unproven | unproven | 11 / 11 | 4,383 / 3,250 | 1.2 | 63.7 |
| 4 | unproven | rejected | 92 / 54 | 28,908 / 15,180 | 5.4 | 68.7 |
| 8 | unproven | rejected | 172 / 94 | 86,738 / 43,010 | 15.4 | 78.3 |

The intern verdicts are constant across the bound: 45 accepted, no rejection, and the same reasons, with 19 accepted functions still carrying parameter requirements. The btree acceptance drop from 20 to 17 is budget exhaustion, not precision: `budget:visits` rises from 3 to 15 functions as alternatives multiply (k=8 has the same 17/34 verdicts as k=4). No run rejects anything.

The destroy client's rejection needs k ≥ 4: at k = 1 and 2 the deinit teardown runs on merged chunk configurations, the freed payload becomes `maybe-dead`, and the use is unproven. At k = 4 and 8 the payload is definitely dead and R1 fires. The growth client is unproven at every bound, so raising k does not buy its acceptance; the cost is paid for the destroy rejection and for btree's k=1 precision. Intern's peak alternatives exceed k because the peak is counted before a forced merge. The wall-time non-monotonicity (k=2 slower than k=4/8) is a single-run measurement of different loop iteration counts, not a stable trend.



## Step E: semantic foundation (O3d)

Step E fixes the five incorrect acceptances the review found at `68ec62e`, then replays the intern pair. Every fix has a regression or invariant test; the suite has 71 tests and passes.

- **Predicate facts are per frame and per definition.** Assumptions, check bindings and success facts are saved with the caller frame and cleared on entry, so a callee's `%90` cannot inherit the caller's `%90`. A fact whose defining instruction can run again is invalidated before it is reused. Common facts are intersected at a join, so `join(true, false, *)` is unknown. Saved caller environments take part in configuration equality.
- **Swiss summaries retain key descriptors.** A map records its retained borrowed keys, its table storage and emptiness. `deinit` and growth free table storage without reading or freeing key bytes; `get` reads every retained descriptor, so a key freed before a query with different live equal bytes is rejected.
- **Collection teardown needs a proven traversal.** The one-pass teardown applies only when a static taint names the sequence, the index progression, the destructor, the exit arm and a single `repeat`; otherwise the loop is ordinary interpretation. A finite two-iteration loop that frees element zero twice is rejected or unproven, never accepted.
- **Copies have a footprint.** A copy replaces only the cells it covers. A partial copy of the first pointer field leaves the untouched dangling second field rejected.
- **Unknown-index writes stay partial.** A write through an unknown element index writes a `partial` wildcard cell. A later load through a concrete index ignores that cell, and a wildcard load over any partial cell is unknown, so the unread slot stays unproven. The `disjoint/dynamic_index_unproven` control now records that uncertainty in default mode as well as strict mode.

The replay exposed four modelling defects, all fixed:

- `is_null`/`is_non_null` were shadowed by a `slice_len` branch that always returned unknown, so every optional arm was explored. They now fold a known optional, which removed the false `copy` branch that poisoned the first intern call.
- A `[]const u8` string literal was poisoned because its type is a slice. It is now a global byte region, so `swiss.get` and `memcpy` accept a literal key or source.
- List and map storage was named by the allocating call context, so the pre-loop `intern` call and the loop call produced two generations of one logical list and a merged state saw one as possibly dead. Storage is now named by the container, and renaming a container renames its derived regions and generation sites. List length/capacity summaries are tracked per container; the first append gives an empty list its element shape.
- A loop head kept the entry state and never widened the induction variable, so a 10,000-iteration `append` loop hit `budget:loop`. Widening now drops the entry head from later heads, sets differing list length/capacity to `⊤`, and sets differing scalar-only cells to unknown. The container pair and the intern loop converge.

Historical measurements used locally retained AIR dumps and excluded AIR generation. The bound is `k = 4` unless noted:

| Run | Result |
| --- | --- |
| Fixtures, strict and default | 42/48 in both modes; every disagreement is `unproven` (`arena-origin` or `unknown-provenance`) |
| BPOZ `intern_growth_valid` | accepted, no unproven reason, no violation |
| BPOZ `intern_destroy_invalid` | rejected R1 borrow at `intern.zig:115:38`, invalidated at `101:49`, use at `7:49` |
| BPOZ clients | 2/2 agreement |

| k | growth | destroy | growth visits / alts / merges | destroy visits / alts / merges | client wall s |
| --- | --- | --- | --- | --- | --- |
| 1 | unproven | unproven | 3,528 / 5 / 12 | 3,111 / 5 / 10 | 1.0 |
| 2 | unproven | unproven | 43,053 / 11 / 8 | 31,170 / 11 / 7 | 12.3 |
| 4 | accepted | rejected | 20,844 / 17 / 4 | 13,581 / 10 / 4 | 8.3 |
| 8 | accepted | rejected | 118,564 / 123 / 3 | 36,991 / 63 / 3 | 22.3 |

The destroy rejection still needs `k ≥ 4`; the growth acceptance does not need more than `k = 4`, and `k = 8` costs four times the visits for the same verdicts. The 20,000-visit module lane over `intern.zig` reports 7 accepted, 0 rejected and 15 unproven at every bound: `k = 2` takes 23.8 s and 120,753 visits, `k = 4` 14.1 s and 140,043 visits, `k = 8` 15.6 s and 140,951 visits, with 7–10 forced merges and peak alternatives 13–25; `budget:visits` is 4 functions. At `k = 1` the same verdicts complete in 0.7 s and 11,354 visits at a 2,000-visit budget with 16 forced merges; at the 20,000-visit budget merged configurations grow enough that one function does not finish within ten minutes, so the `k = 1` module row is recorded at the smaller budget. Client and module budgets are measured separately because the module lane checks every function root, including the Swiss map bodies, while the client lane checks one root per client.

## Pinned SQLite and B-tree clients (O3c)

The client gate agrees on all eight clients at `k = 4` using the pinned BPOZ revision and the Debug `x86_64-linux` AIR compiler. Each row describes the client's `main` and its reachable effects.

| Client | Verdict | Borrow, invalidation, and use |
| --- | --- | --- |
| `btree_free_invalid` | R1 | `getPtr` at 16:30, `clearAndFree` at 18:22, write at 19:5 |
| `btree_mutable_valid` | accepted | Writes through the pointer obtained from a const receiver while the tree is locked |
| `intern_destroy_invalid` | R1 | `intern.zig` at 115:38 and 101:49, client use at 7:49 |
| `intern_growth_valid` | accepted | Reads the retained payload after pool and table growth |
| `sqlite_dupe_valid` | accepted | Reads the allocated copy after another step and statement finalization |
| `sqlite_parameter_name_invalid` | R1 | `parameterName` at 21:45, deferred `finalize` at 20:28, read at 26:20 |
| `sqlite_parameter_name_valid` | accepted | Reads the borrowed name after step and reset |
| `sqlite_step_invalid` | R1 | `column` at 21:33, next `step` at 22:22, read at 24:40 |

At `k = 4`, the clients have no unresolved calls, unproven reasons, or open parameter requirements. The records identify 39 distinct trusted function instances. The B-tree results rely on the single-leaf contract and the guards documented in [the design](../design.md#41-format).

The suite has 73 passing unit tests. The standalone corpus still agrees on 42 of 48 fixtures in each mode, with the same six disagreements. The native Debug smoke used the owned Zig 0.17.1 compiler on macOS arm64. `sqlite_dupe_valid` printed `first` and `sqlite_parameter_name_valid` printed `:name` against the pinned vendored SQLite. `btree_mutable_valid` exited cleanly.

The bounds below use the default budget of 2,000,000 visits per client root, including callees. The peak counts alternatives before a forced merge. Each wall-time and process RSS sample includes AIR parsing and analysis on macOS arm64. The timed process reads existing dumps. These are single-run samples from a busy host.

| k | Agreement | Peak alternatives | Forced merge sites | Visits | Loop iterations | Wall s | Peak MiB |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 5/8 | 5 | 39 | 7,393 | 20 | 1.37 | 72.2 |
| 2 | 5/8 | 11 | 23 | 75,038 | 254 | 14.70 | 144.4 |
| 4 | 8/8 | 17 | 10 | 35,270 | 80 | 9.17 | 100.2 |
| 8 | 8/8 | 123 | 6 | 156,480 | 710 | 24.19 | 129.3 |

At `k = 1` and `k = 2`, both intern clients lose definite lifetime information. The `k = 2` runs also reach the loop budget. The SQLite copy becomes unproven when a contract receives a merged state. The rejection cases for SQLite and B-tree still report R1. The module measurements above use their own visit budgets.

Run the [client gate](../README.md#run-the-air-prototype) to generate the dumps. Then replay them from the same worktree with the owned Python runtime.

```sh
BPOZ=/path/to/pinned/big-pile-of-zig
export TMPDIR="$PWD/.work/tmp"
export BUILDLIB_CACHE="$TMPDIR/buildlib-cache"
export PYTHONPATH="$PWD/spike/ownership/air"
for k in 1 2 4 8; do
    OWNERSHIP_ALTERNATIVES="$k" sh bootstrap/buildlib-run -- -B - "$BPOZ" <<'PY'
from pathlib import Path
from resource import RUSAGE_SELF, getrusage
from time import perf_counter
import json
import sys
from runner import ALTERNATIVES, ROOT, SPIKE, analyze_client, client_modules, header

start = perf_counter()
results = []
for client in sorted((SPIKE / 'bpoz').glob('*.zig')):
    dump = ROOT / '.work/tmp/airzig/bpoz-run' / client.stem / 'dump.txt'
    result = analyze_client(client, dump, client_modules(client, Path(sys.argv[1])))
    results.append({'expected': header(client)['expect'], **result})
rss = getrusage(RUSAGE_SELF).ru_maxrss
peak_mib = rss / (2**20 if sys.platform == 'darwin' else 2**10)
print(json.dumps({'bound': ALTERNATIVES, 'wall_seconds': perf_counter() - start,
                  'peak_mib': peak_mib, 'results': results}))
PY
done
```

## Reopened correctness gate (O3d)

The 83-unit suite includes the five findings from the review of `863c84f`. The unsafe loop and fallible allocation path report R1. A pointer load after a partial join remains unproven. The signed integer cases reach their R1 checks. A repeated list teardown or wrong allocator reports R2. The loop and initialization controls also run at bounds 1, 2, 4, and 8. The five-way join runs in both branch orders.

The cached AIR replay agrees on 42 of 48 standalone fixtures in each mode, with the same six disagreements. Fresh compiler invocations for the pinned intern pair and the two Zig probes reused the existing patched compiler binary. The prior checker at `ed0ead1` accepted both Zig probes on the same output. The current checker reports the following diagnostics.

| Exported root | Borrow | Invalidation | Use |
| --- | --- | --- | --- |
| `path_preservation.loopExit` | 7:28 | 11:24 | 15:5 |
| `path_preservation.allocationError` | 22:28 | 24:16 | 29:9 |

At `3cc004d`, the intern pair retains its teardown rejection at `k = 4`. Growth becomes unproven on cleanup. The first relevant forced join combines eight error states at `intern.Pool.intern`. The old backing region has no concrete alias on the paths that freed it, but opaque pointer provenance remains in the joined state. The checker carries `MaybeDead` into cleanup and reports it at use. The SQLite and B-tree verdicts from the previous qualification still hold on cached AIR at `k = 4`.

| k | Intern growth | Intern destruction |
| --- | --- | --- |
| 1 | unproven, possible deadness and unknown provenance | unproven, possible deadness and unknown provenance |
| 2 | unproven, possible deadness and unknown provenance | unproven, possible deadness and unknown provenance |
| 4 | unproven, possible deadness | R1 at the recorded pool teardown |
| 8 | accepted | R1 at the recorded pool teardown |

The default bound stays at four. The subsequent locality fix and its replay are recorded below.

Run the unit suite and the compact replay from the spike checkout. The replay manifest records compiler and patch identities, full dump digests, compressed inputs, contract digests, roots, budgets, and complete records.

```sh
BPOZ=/path/to/pinned/big-pile-of-zig
export TMPDIR="$PWD/.work/tmp"
export BUILDLIB_CACHE="$TMPDIR/buildlib-cache"
make ownership-test BUILDLIB_CACHE="$BUILDLIB_CACHE"
sh bootstrap/buildlib-run -- -B spike/ownership/air/runner.py replay-intern "$BPOZ"
```

Run the fresh compiler probe through the existing module analyzer.

```sh
ZIG="$TMPDIR/airzig/out/bin/zig"
SOURCE=spike/ownership/air/regressions/path_preservation.zig
ZIG_GLOBAL_CACHE_DIR="$TMPDIR/airzig/regressions-cache" \
    "$ZIG" build-obj -target x86_64-linux -O Debug -fno-llvm --verbose-air \
    -fno-emit-bin --cache-dir "$TMPDIR/airzig/regressions-local" "$SOURCE" \
    > "$TMPDIR/path-preservation.air" 2>&1
sh bootstrap/buildlib-run -- -B spike/ownership/air/runner.py module \
    "$TMPDIR/path-preservation.air" "$SOURCE" spike/ownership/air/regressions
```

To replay the standalone fixture dumps from an earlier `run.py air` invocation, load the saved dumps directly.

```sh
PYTHONPATH="$PWD/spike/ownership/air" sh bootstrap/buildlib-run -- -B - <<'PY'
from runner import SPIKE, SCRATCH, fixture_tables

fixtures = sorted((SPIKE / 'fixtures').glob('*/*.zig'))
fixture_tables([(path, SCRATCH / f'{path.parent.name}-{path.stem}' / 'dump.txt')
                for path in fixtures])
PY
```

## Intern cleanup correlation at the default bound

The forced join now associates opaque provenance with the value projection that contains it. A concrete dead alias, an opaque ancestor, or an overlapping opaque wildcard preserves the uncertainty. An opaque sibling still reports unknown provenance if read. The new consecutive-join regression verifies that a missing aggregate remains partially initialized through both joins.

The client command in the README produced fresh AIR using the unchanged patched compiler. The default-bound gate matched all eight clients. Replaying those dumps with the reviewed checker gave the same eight verdicts. The intern destruction diagnostic remains R1 with borrow at `intern.zig:115:38`, invalidation at `intern.zig:101:49`, and client use at `7:49`.

| k | Intern growth | Intern destruction |
| --- | --- | --- |
| 1 | unproven, unknown provenance | unproven, unknown provenance |
| 2 | unproven, unknown provenance | unproven, unknown provenance |
| 4 | accepted | rejected, R1 |
| 8 | accepted | rejected, R1 |

The locally retained standalone AIR replay stays at 42 of 48 agreements in each mode. The two compiler-produced control-flow probes still report R1. All 89 unit tests pass with `make ownership-test`. The compact intern bundle matches the complete records at `k = 4` with Python hash seeds 1 and 17 and with the compiler path set to a nonexistent file. Run the [replay command](../README.md#run-the-fast-tests-and-replay-the-intern-clients) to reproduce the accepted growth and rejected destruction verdicts.

## O4 reference and structured consumer

The owner approved the amended exporter design on 2026-12-01. Reference revision `5b20ac6` fixes the unknown-index write regression. An overlapping write contributes possible contents to an initialized slot. A wildcard write alone cannot definitely initialize an unread slot. The regression covers a live overwrite, a stale overwrite, and a field inside an array element.

The textual reference uses `k = 4` and a 2,000,000 instruction-visit budget per root. Its contract and checker digests are in the replay manifest at that revision. It agrees on 42/48 standalone fixtures in each applicable mode and all eight BPOZ client expectations. Replaying the same AIR after adding the structured consumer produced identical verdict tables.

The shared interpreter passes the typed JSONL allocation/free pair, including the cross-file invalidation location and transitive matched instance IDs. The decoder rejects missing or incorrect completion digests, unresolved references, duplicate IDs, unsupported schemas, and incomplete streams. The separate CFG unit tests cover a branch join, a loop backedge, block operands, and error paths. The liveness regressions also check multiple parameters and an alias that survives in memory after its original SSA binding dies. The reader requires the compiler and input identities independently of the contracts. The same explicit teardown call is checked once in both a nested inline block and its flattened form. Run the 105 tests with `make ownership-test`.

The new Zig pair in `regressions/export_pair.zig` also reaches accepted and R1 on fresh textual AIR. The invalidation uses the outer source line in that trace because the inline destructor runs in `inline_release.zig`. The compiled structured pair, stripped diagnostics, stable compiler identities, and the final 48/48 and 8/8 structured qualification remain open.

The 42/48 textual reference has three causes across its six remaining disagreements. The fixture expectations and root selection are pinned for migration.

| Fixtures | Observed reason | Trace |
| --- | --- | --- |
| `arena/{copy_deinit,deinit,reset}_valid` | `arena-origin` | By-value `ArenaAllocator.deinit` is unconditionally marked uncertain. The checker sees the load's source place in these controls, but needs to distinguish the original arena state from an aliasing or copied state before that place can discharge the teardown requirement. |
| `copies/slice_{valid,invalid}` | `unknown-provenance` | The one-element array initializer stores its pointer as a field path. The slice projection loads an element path and misses the stored pointer. Typed aggregate and projection facts must preserve the same array element identity through both operations. |
| `constness/mutable_value_valid` | `unknown-provenance` | The program's `main` binds the map argument when it calls `getPtr`. The standalone `getPtr` root returns a pointer loaded from a field of an otherwise opaque parameter. The checker must describe that returned alias and its parameter precondition. |

### Compiled source probe

The versioned experimental compiler built from the patch series through `0015` on macOS arm64. Its source recipe digest was `8dd2a0dd90d62c6f3ab4133ce963e7fbf72d0a60387262ed6f4c6e55f37a7f37` and executable SHA-256 was `6e0769ef7f0bdbac7193e38043205bc618ea034cb7199ad878a6539fe500ec79`. Fresh `build-obj -target x86_64-linux -O Debug -fno-llvm -fno-emit-bin -fno-incremental --ownership-probe` runs with independent caches gave both roots and consistent source points in the debug and stripped modes.

| Stale path operation | Source in both modes |
| --- | --- |
| Fallible allocation, result `error{OutOfMemory}!*u8` | `export_pair.zig:19:34` |
| Void call inside the inline release | `inline_release.zig:4:22` |
| Load through the stale pointer | `export_pair.zig:22:5` |

Both modes identify the stale root as a declaration in `root/export_pair.zig` at byte 377, emit five source spans, and retain the inline release call site at `export_pair.zig:21`. The preceding `0008` build also exited with status 1 when stderr was opened read-only. The typed probe carries declaration provenance for some known callees and explicitly marks their instance identities unsupported. Every probe stream omits canonical completion, and the structured checker rejected it. The standalone identity and stream modules passed three and two Zig tests respectively. A separate Zig driver produced bytes that the structured reader validated.

Fresh debug and stripped runs also locate deferred use at `defer_invalid.zig:14` and error-only destruction at `errdefer_invalid.zig:11` with cleanup markers. Both forms use the same ZIR expansion tag. The emitted CFG determines which exits execute each cleanup. The direct noinline module call provides the dependency path and declaration offset and marks the instance identity unsupported. Reproduce the probes with the [compiler recipe](../README.md#compiler-producer-bring-up).

### Fresh AstGen bytes

The source-cache regression warms the ordinary ZIR cache with a function returning `41`, then changes it to `42` without changing the file's size, inode or modification time. The `0015` compiler returned `41` twice in the diagnostic probe. The versioned `0016` compiler reported `41` then `42`. Its source recipe digest was `5880028a819dd581f7689ae896ac69d3f5878a59e135f9ff1820d1344d10f81a` and executable SHA-256 was `1802e754312159b7fc0b310803ca575d67afea907fb1c82f7368d018e7649a86`. Reproduce with the [warm-cache check](../README.md#compiler-producer-bring-up).

The structured reader and standalone transport now use schema v2. The shared checker renders typed inline call spans and the cleanup marker in R1 diagnostics. Version 1 streams fail admission.

### Post-Sema input inventory

The compiler built through patch `0017` emits a diagnostic content digest and a separate module configuration digest after semantic analysis. Source entries use the retained AstGen bytes. Embed entries use the bytes from the interned value, including unused bytes. The test changed a trailing embedded byte and observed a different content digest with both the return value and configuration digest preserved. Toggling strip changed the configuration digest. Two copies of the source tree produced identical records, and a source-analysis failure produced no inventory.

Repeated runs of the first build exposed varying generated-builtin cache keys with identical generated bytes. The verified build keys generated builtin modules by the digest of their source bytes. Its source recipe digest is `e8310261860a486650baf845cca2d52bb5695b5abfd9641aa34175aea94cd9d6` and executable SHA-256 is `4aaff26fa09a0d5851ff0e84c6d5c841762f5c75bb3501f84e2189d95d1fcf5e`. Duplicate inventory identities fail. Separate fresh cache runs repeated the same inventory for each strip mode of the allocation/free pair. The inventory is tagged `complete:false` and the probe still has no canonical footer. The checked compiler and [regression command](../README.md#compiler-producer-bring-up) qualify these inputs only.

Structured allocator matching now uses the compiler's declaration offsets and exact signatures for the reviewed source files. An out-of-scope `*u16` destroy instance stays unproven. The fast ownership suite passes 106 tests and the cached textual replay remains identical to the frozen reference.

### Nested inline source spans

The compiler built through `0018` retains the innermost and outer call sites in order. The nested probe's load at `export_frames.zig:2:5` carries the source spans on lines 6 and 10 with debug enabled and stripped. The cross-file release and error cleanup context checks also pass. The source recipe digest is `bf3bf47bcfa534b93f6ea5447c9cf1c9ac652d311ca4407bc441416f2b059da4` and executable SHA-256 is `25101be2d6b8c71a1c9aa730ae14645743160970eb481d95ec824a752e0712cd`. The guarded build passes the same input inventory regression.

### Compiled canonical smoke test

The draft compiler at `700d17af` has executable SHA-256 `09525f3bef5002047f5b34fffe50935795521ec1e74c8ad8b4b9d6ecb0c3e70f`. In debug and stripped runs, fresh caches produced byte-identical v2 streams for the same inputs, and direct calls referenced two distinct instances of the same generic declaration. At `k = 4`, the checker accepted the live root and rejected the stack escape with R3 (borrow at line 14, column 5 and escape at line 15, column 5). The header matched the executed compiler digest, `-fno-emit-bin` suppressed object output, and a failed compilation emitted no stream. The smoke disables error tracing. [Reproduction command](../README.md#canonical-export-smoke-test)

The original allocator pair still emitted zero stream bytes and exited 1 in both strip modes. A subsequent diagnostic build including the container capture adapter also passed the compiler smoke test. For the stripped allocator pair, it identified an unsupported array type in `Io/Threaded.zig`'s `destroyPipe` instance. This is a coverage gap in the captured function graph. The textual corpus replay still matches the reference at 42/48 fixtures in each mode and 8/8 clients. Structured corpus qualification remains open.

The next diagnostic build added fixed arrays, optionals, native-size integers and the full unsigned range used by `DebugAllocator`'s canary. The compiler smoke now also distinguishes two `usize` specializations, including `1 << 63`. Both modes yielded the expected checker results. The allocator pair still failed closed. A diagnostic pass found unsupported identities for 300 of 1,091 captured instances with stripping and 697 of 1,892 without it. Outstanding examples include inferred error sets, enum and optional values, function types and values, vectors, tuples, and a naked calling convention. These counts measure identity coverage for these compiler invocations.

A compiled control exposed a duplicate ID for two methods with the same declaration and signature in different generic container instances. Including the modeled enclosing container specialization fixes that collision. Both strip modes now export distinct IDs and resolve the two direct calls, and the shared checker accepts the root. The expanded smoke ran against executable SHA-256 `61e07cf3754e9beb2d72eae1579fbc7009faa4860e48510cb12ba7b64ac2a6ff`.

### Version 3 trace qualification

The compiler with executable SHA-256 `d5f618b16c0a7a510c206d1c75e0f690973ef54c29eb583d19b2e163a134739f` passed the [canonical export smoke test](../README.md#canonical-export-smoke-test) at `937ffcf6`. All four roots gave the expected verdicts in each configuration, with the same R3 source positions and repeatable bytes across fresh caches. Unstripped Debug and stripped Debug with `-ferror-tracing` carried bookkeeping origins. Default stripped Debug omitted those origins, consistent with `src/Compilation/Config.zig` in the pinned compiler.

The warm ZIR cache, input inventory and nested inline span checks passed. The 108 Python tests and 13 identity tests passed, and both pinned intern replay records matched in full at `k = 4`. The real DebugAllocator pair exited 1 with `Unsupported` and wrote zero stream bytes in both strip modes.

### Version 4 allocator initializer and specialization identities

At `b0b377cb`, the compiler with SHA-256 `2383603bbdb9fa77d3e12a10db52392de536f1fa3701ba2bcf26688b93e118d6` passed 21 compiled root checks in three trace configurations with identical streams across fresh caches. The new controls distinguish two nested function types, two callbacks of the same type, and two slice sentinel values. The Python suite passed 112 tests and both pinned intern replay records matched at `k = 4`.

The diagnostic probe represents the real allocator initializer's bucket array, null and zero fields, enum lock state, undefined and void fields, and static PageAllocator declaration. Canonical export of the pair still stopped before the stream. With the compiler built with `-Dlog=true`, add `--debug-log ownership_identity` to the canonical export invocation to see the failures. The unstripped run found 270 unsupported identities among 1,894 bodies, including 102 failures in slice specialization arguments. The stripped run found 161 among 1,091, including 64 in slice arguments.

### Allocator pair under canonical export

The compiler with SHA-256 `3485a695d6d0c185f3b0ad0ea7ca40650d8c485f51a58759202a9d7ef6a17efc` passed the real DebugAllocator pair with and without stripping. Each root calls the reviewed deallocator once. The checker accepted `live` and rejected `stale` with exactly R1 and no unproven reasons. The borrow spans `export_pair.zig:19:34–38`, the release spans `inline_release.zig:4:22–28` inside the call at `export_pair.zig:21:12–29`, and the use spans `export_pair.zig:22:16–18`. Both roots retained their deferred cleanup. Run the [allocator gate](../README.md#canonical-export-smoke-test) against the explicit compiler binary.

The earlier compiler `c1fbe196` emitted a byte-identical 26,350,958-byte unstripped allocator stream across two fresh caches and produced stripped exports for all 48 standalone fixtures. Its unstripped checker run could not distinguish a compiler trace restore from a program reading its trace. Neither corpus verdict agreement nor release-byte reproduction follows from these exports.

### Structured fixtures and six clients

These verdicts use contracts that `structured_corpus.py` grants to the reviewed corpus files. The [scoreboard baseline](#scoreboard-baseline-o6) gives the results without that grant.

At checker revision `b87d663b2`, 54 independent compile-only runs produced 108 exports, one stripped and one unstripped per case. The development compiler SHA-256 was `dfb28812d0dd5eed85496d08170f8bf47072e1a6df836d48fb51a597c2d01ec7`. The runner used Debug for `x86_64-linux`, a budget of 2,000,000 visits per root and an alternative bound of four. Each row below gives case counts for either strip configuration.

| Corpus | Mode | Accepted | Rejected | Unproven |
| --- | --- | ---: | ---: | ---: |
| 48 fixtures | Default | 25 | 20 | 3 |
| 48 fixtures | Strict | 24 | 21 | 3 |
| Six B-tree and SQLite clients | Default | 3 | 3 | 0 |
| Six B-tree and SQLite clients | Strict | 3 | 3 | 0 |

All fixture verdicts matched their declared expectations, including the strict-only rejection of `disjoint/overlap_invalid`. The six clients used BPOZ revision `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`. All three client rejections carried R1 in both modes. This run covered the B-tree and SQLite clients. Reproduce with `structured_corpus.py fixtures --compiler <zig> --check` and `structured_corpus.py clients --compiler <zig> --bpoz <checkout> --case <client> --check` through `sh bootstrap/buildlib-run -- -B` with the script under `spike/ownership/air/`.

### Intern clients under canonical export

The development compiler with SHA-256 `d9a4688e44df9efae3ec4aad93355d475fdfcfdd7fbf0cb530f68142714c487c` and checker at `5c56979e7` agreed on both pinned intern clients. The retained string stayed readable after 600 additional insertions. Reading it after destroying the pool produced exactly R1. The borrow spans `intern.zig:115:38–71`, the invalidating free spans `intern.zig:101:49–62`, and the use spans `intern_destroy_invalid.zig:7:49–67`. Both results had zero unproven reasons in default and strict mode, with and without stripping.

Each client interpreted eight distinct function bodies. The unstripped exports contained 2,124 function instances and each client relied on 16 additional trusted instances. Stripped exports contained 1,334 and each client relied on 15. These results used the pinned BPOZ source, Debug x86-64 Linux target and checker limits from the preceding section. Reproduce by selecting the client cases `intern_growth_valid` and `intern_destroy_invalid`.

### Coverage and cost of the eight pinned clients

These verdicts use contracts that `structured_corpus.py` grants to the reviewed corpus files. The [scoreboard baseline](#scoreboard-baseline-o6) gives the results without that grant.

On the same compiler and checker, all 48 standalone fixtures also matched in both strip modes. Default mode accepted 25, rejected 20 and left three unproven. Strict mode accepted 24, rejected 21 and left the same three unproven. Its additional rejection was `disjoint/overlap_invalid`. The three expected unproven cases were `arena/copy_deinit_unproven`, `calls/runtime_pointer_unproven` and `disjoint/dynamic_index_unproven`.

Both modes accepted four of eight client roots (50%), rejected four (50%) and left zero unproven. Each rejection reported one R1. Strict mode added zero rejections across the eight clients. Every root listed its trusted instances and had zero unresolved calls, missing effects or outstanding parameter requirements. The checker implementation digest was `8d57083f6fba7cb4191b935617d206d5741c65cde9509bf628997b05af279e89` and the contract digest was `35c7b0c72e5d14ca38382ea2f19071cbbb8286e90781016c076a6e8575c7f4b7`.

| Export | Distinct interpreted bodies across clients | Distinct trusted-only instances | Distinct trusted declarations | Export size per client (bytes) | Max exporter RSS (bytes) | Max checker RSS (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Unstripped | 26 | 87 | 31 | 36,982,881–39,016,072 | 331,055,104 | 208,060,416 |
| Stripped | 26 | 79 | 30 | 12,139,518–13,530,184 | 240,648,192 | 104,595,456 |

The counts above deduplicate instance IDs within each strip configuration. For each client the runner compiles from a fresh cache, validates and decodes the complete export, then checks `main` in both modes in a separate process. RSS is the largest process high-water mark observed across the eight clients in that column.

| Rejected client | Borrow | Invalidation | Use |
| --- | --- | --- | --- |
| B-tree value | `btree_free_invalid.zig:16:30–33` | `18:22–27` | `19:13–16` |
| Interned name | `intern.zig:115:38–71` | `intern.zig:101:49–62` | `intern_destroy_invalid.zig:7:49–67` |
| SQLite parameter name | `sqlite_parameter_name_invalid.zig:21:45–48` | deferred finalization at `20:28–30` | `26:20–38` |
| SQLite row | `sqlite_step_invalid.zig:21:33–36` | `22:22–24` | `24:40–58` |

Two stripped SQLite row exports from the same source path and independent caches were byte-identical (12,139,518 bytes, SHA-256 `634d28ab5c15397881c70af34d7d9f7f7ecf37768092814a45b47f1e1727c1c9`). Moving the source changed the export identity. Zig exposes file paths through `@src()`, so the canonical input digest includes them.

Canonical export requires a non-incremental compilation. An explicit `-fincremental` request failed before emitting bytes. With a warm cache, changing a returned integer changed the source digest, returned operand and completed export digest. With export disabled the successful compilation emitted no facts, and an ordinary source error still failed compilation.

On an Apple M5 Max with 48 GiB RAM, each pinned client passed the host-load gate immediately before and after a fresh-cache run. These are the observed ranges across eight different clients, with one run per client and strip configuration. The checker interval includes validating and decoding the export and running both modes.

| Export | Compiler wall time | Checker wall time | Combined wall time |
| --- | ---: | ---: | ---: |
| Unstripped | 4.32–4.56 s | 1.27–7.06 s | 5.59–11.52 s |
| Stripped | 2.84–3.01 s | 0.40–5.81 s | 3.24–8.80 s |

The stripped intern clients each visited more than 91,000 instructions per mode. The growth client spent 2.00 s in default interpretation and 3.38 s in strict interpretation during its 5.81 s checker run. The other six stripped clients spent at most 0.45 s in the checker.

To measure the cost of rechecking an edit, the stripped SQLite copy client ran five times in each configuration. Each repetition used the same source path and modules for ordinary compilation and export, with separate fresh caches for the two. It alternated which configuration ran first. The second invocation appended one newline and reused that configuration's cache. Every pair passed the host-load checks. Both exports in each pair were complete, and the source edit changed the export digest. The table gives median compiler wall time and the observed range. Checker time is excluded here.

| Compilation | Cold | After the edit |
| --- | ---: | ---: |
| Ordinary compile-only | 0.341 s (0.339–0.361) | 0.240 s (0.237–0.244) |
| Canonical export, 13,297,496 bytes | 2.988 s (2.963–3.042) | 2.974 s (2.953–3.091) |

Keep R4 opt-in. It distinguished the overlapping fixture, while lifetime checking alone found every client violation. The measured scope supports checking these clients explicitly. The warm edit still required a complete export and a separate checker invocation.

### Native x86-64 Linux qualification

These verdicts use contracts that `structured_corpus.py` grants to the reviewed corpus files. The [scoreboard baseline](#scoreboard-baseline-o6) gives the results without that grant.

The native Stage 2 build at `677c734d2` matched the development run on all 112 exports. For every fixture, client, and strip setting, both checker modes agreed on verdicts, violation locations, and reasons for unproven results. Each mode accepted four client roots and rejected four with exactly one R1 per rejection. All eight client roots listed their trusted instances and left no unresolved calls, missing effects, parameter requirements, or unproven reasons.

The Stage 2 specialization check emitted identical bytes from independent caches for each strip and trace setting. A deliberate Sema error produced no stream. The allocator check accepted the live root and reported one R1 for the stale root in both strip settings, with the inline invalidation and deferred cleanup locations preserved.

The compiler SHA-256 and installed build ID are recorded with the native bootstrap and cache controls. [Ownership compiler build](../build-entry.md)

To reproduce the matrix, run the two corpus commands with the installed Stage 2 binary as `OWNERSHIP_ZIG` and BPOZ at `391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa`. Both commands run at `k = 4` and a budget of 2,000,000 visits per root. Compare the JSONL by case and strip setting, including each mode's verdict, violations, and unproven reasons. Run `check_compiler_export.py` and `check_allocator_export.py` against the same Stage 2 binary. This run used a container with one CPU, a 10 GiB memory limit, and zero swap. [Corpus and focused checks](../README.md)

## Scoreboard baseline (O6)

The scoreboard runs checker `e77208a58` unchanged, with no contract granted by corpus. The compiler is the development build with SHA-256 `d9a4688e44df9efae3ec4aad93355d475fdfcfdd7fbf0cb530f68142714c487c`. Exports are stripped Debug for `x86_64-linux`, with an alternative bound of four and 200,000 visits per root. The `mutants` row used 5,000 visits and covers the development slice alone. Its held-out slice of 1,721 cases has no baseline, because the checker spends its whole budget on each case to reach `unproven`. No corpus has a wrong acceptance or a false rejection. [Run the scoreboard](../README.md#run-the-scoreboard)

| Corpus | Slice | Valid | Invalid | Accepted | Rejected | Unproven | Acceptance rate | Rejection rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `fixtures` | dev | 27 | 21 | 0 | 2 | 46 | 0% | 9.5% |
| `clients` | dev | 4 | 4 | 1 | 1 | 6 | 25% | 25% |
| `rust-parity` | dev | 36 | 36 | 0 | 0 | 72 | 0% | 0% |
| `variants` | dev | 10 | 0 | 0 | 0 | 10 | 0% | n/a |
| `variants` | held-out | 47 | 0 | 1 | 0 | 46 | 2.1% | n/a |
| `juliet` | dev | 257 | 257 | 0 | 1 | 513 | 0% | 0.4% |
| `juliet` | held-out | 1,064 | 1,064 | 0 | 1 | 2,127 | 0% | 0.1% |
| `bpoz-modules` | dev | 6 | 0 | 0 | 0 | 6 | 0% | n/a |
| `bpoz-modules` | held-out | 38 | 0 | 0 | 0 | 38 | 0% | n/a |
| `mutants` | dev | 87 | 363 | 0 | 0 | 450 | 0% | 0% |

The earlier 48 of 48 and 8 of 8 results depend on contracts that `structured_corpus.py` grants when the corpus files hash to the reviewed inventory. Without that grant the checker descends into the print, panic, and allocator bodies and exhausts its budget. Every unproven fixture reports `budget:visits`, `unsupported:assembly`, `unsupported:atomic_rmw`, and `recursive-summary`.

The export stops most held-out cases before the checker runs.

| Corpus | Cases stopped at export | Reason |
| --- | ---: | --- |
| `juliet` | 2,638 of 2,642 | `export:Unsupported`: one unsupported identity in a translated C file fails the whole stream |
| `bpoz-modules` | 44 of 44 | `export:unsupported-build-mode`: the exporter refuses `zig test` |

The four `juliet` cases that export are the two CWE-562 pairs. Both `bad` functions are rejected under R3. Both `good` functions are unproven.

Corpus sizes and exclusions:

- **`juliet`:** 1,321 translated files give 2,642 cases. 115 of 1,436 source cases are excluded by name (8.0%): 43 use `goto`, which `translate-c` cannot translate, 36 define one struct in two parts, and 36 hit a wide-string translation defect. Two translations into different directories gave identical bytes.
- **`rust-parity`:** 36 pairs cover 11 rustc error codes and the four problem cases of the non-lexical-lifetimes RFC. `check_rust.py` confirms the rustc 1.100.1 verdict of all 72 Rust twins. Sixteen cases run in strict mode.
- **`variants`:** 57 edits of the four valid clients. Each ran clean under official 0.17.1 on native x86-64 Linux.
- **`bpoz-modules`:** 44 of 46 libraries. `ssh` needs a CPU feature flag and `walk` needs a `translate-c` header module (4.3% excluded).
- **`mutants`:** 1,721 mutants from 450 generated valid programs, across seven operators. Each kept mutant faulted on two runs under official 0.17.1 on native x86-64 Linux, and 41 mutants that ran clean were discarded. `oracle.jsonl` records each fault class.

Export took 5.7 times the ordinary compile-only time on `fixtures` and 7.2 times on `clients`. The checker used 1,553 s for the 48 fixtures and 126 s for the eight clients. On `mutants`, export took 6.3 times the ordinary compile, and the two compiles per case used 53 minutes of CPU for 450 cases against 91 s in the checker.
