# Ownership-checked Zig: fact export, contracts, and checker design (O3)

Status: the Sema export design is a draft for owner review before `O4`. The textual AIR prototype implements the bounded ownership model described below. All compiler citations refer to the pinned, unpatched Zig 0.17.1 source at `.work/tmp/source/zig-0.17.1`. Fixture paths are relative to `spike/ownership/fixtures/` on `spike/ownership`.

## Owner decisions (2026-11-30)

1. **Byte identity.** The qualified compiler is the spike build entry point with no spike patch applied. A spike-patched compiler always has its own build ID, and with it its own caches and `identity.json`, even with export disabled. O4's "byte-identical" acceptance means exactly this.
2. **R4 is an opt-in strict mode.** The checker runs without R4 by default. The fixture expectations assume strict mode. Without it, `disjoint/dynamic_index_unproven` and `disjoint/overlap_invalid` are accepted. O5 measures R4's rejection rate on `big-pile-of-zig` before any change to the default.
3. **Trusted contracts are accepted for the spike.** Every result lists the trusted contracts it relied on, and an `accepted` verdict means accepted under them. O4 must not report `accepted` without that list.

## 0. Corrections to the roadmap and the brief

The source disagrees with the current plan in six places. The rest of this design assumes these corrections.

1. **The export cannot happen purely "after `analyzeFuncBodyInner`".** That function owns the `Sema` and runs `defer sema.deinit()` (`src/Zcu/PerThread.zig:3335`). It moves only `air_instructions` and `air_extra` out (`:3544-3551`). Anything recorded on `Sema` has to be moved out in the same place, `:3542-3551`, and serialized in `analyzeFuncBody` after `:2301` and before the codegen task starts at `:2313-2326`.
2. **`src/Air/Liveness.zig` output cannot be reused.** Liveness runs only inside the codegen job, after legalization (`PerThread.zig:4531-4541`), which is after the export point. It also tracks only SSA operand deaths (`Liveness.zig:24-45`), not values stored in memory. The checker needs its own reachability over abstract memory. At most it can reuse Liveness's code to prune dead SSA values.
3. **ZIR lives at `lib/std/zig/Zir.zig`.** There is no `src/Zir.zig`.
4. **The "indirect call" fixtures do not make runtime-indirect calls in AIR.** `const f: *const fn ... = &take` is comptime-known. `analyzeCall` dereferences comptime-known function pointers (`Sema.zig:6687-6703`), and the AIR `call` operand is an interned pointer to `take`'s `Nav`. The callee is therefore known statically. The same holds for both `escape/callback_context_*` fixtures. Only the allocator vtable calls are truly runtime-indirect in this corpus.
5. **"Disabling the export leaves the compiler byte-identical" can only mean "spike patches not applied".** Patch 0008 embeds `build_id` in the binary (`src/owned.zig`, `owned.build_id`). `docs/provenance.md` defines that ID over the ordered patch digests, so any spike-patched build has a different ID and different bytes. The spike build entry point with export disabled must build the qualified compiler unchanged. A patched compiler must also carry a distinct build ID, so its caches and `identity.json` never claim to be the qualified compiler.
6. **Some fixture categories are trivial at the AIR level.** `const alias = p` produces no AIR instruction: `p` and `alias` are the same SSA ref, with only a `dbg_var_val` when not stripped. BorrIR's reloaded-slot failure appears only in LLVM after Debug spills. Memory provenance is exercised by `copies/slice_*` (where `&items` creates an alloc through `analyzeRef`, `Sema.zig:31149-31160`), `constness/*`, `escape/callback_context_*`, `container/*`, and `arena/*`. §6 recommends adding fixtures for these gaps.

## 1. Model

### 1.1 Entities

- **Region.** A unit of storage with one lifetime. Its kinds are:
  - `stack(fn-instance, alloc-inst, ctx)`: an AIR `alloc` or `ret_ptr` (`Air.zig:230`, `:246`), including temporaries that `analyzeRef` creates (`Sema.zig:31149`).
  - `heap(site, ctx)`: a child of a slot, created by an allocating call.
  - `global(nav)`: an InternPool pointer with `base_addr = .nav` (`InternPool.zig:2444`).
  - `const(uav)`: immutable comptime data (`InternPool.zig:2450`). It is never invalidated and must never be freed.
  - `slot(P, label)`: a named region family owned by a place `P`. This covers allocator backing (`slot(&debug, heap)`), arena backing (`slot(&arena, arena)`), and container backing storage (`slot(&list, items)`). Invalidating a slot invalidates every child region.
  - `param(i, path)` and `entry(global)`: symbolic regions used inside summaries.
  - `unknown`.

  A call context `ctx` is the call-site chain, depth-bounded (§5.6). It makes region names finite: a region allocated inside a loop is a summary region with a recency split (§5.3).
- **Place.** `Root · Step*`.
  - `Root` is one of: a local alloc, a parameter, a global nav, or a fresh region.
  - `Step` is one of: `.field(i)`, `.elem(c)` for a comptime-known index, `.elem(?)` for a runtime index, `.slice_ptr`, or `deref`.
  - A place resolves through abstract memory to a set of cells, where a cell is a region plus an in-region path. `deref` follows the tokens stored at a cell into another region.
- **Token (borrow).** Each pointer value carries a set of tokens. A token is created at a derivation instruction:
  - `alloc`;
  - `struct_field_ptr*` (`Air.zig:691-697`);
  - `slice_elem_ptr` and `ptr_elem_ptr` (`:738`, `:747`);
  - `slice`, `array_to_slice`, `slice_ptr` (`:712-750`);
  - `optional_payload_ptr` and `unwrap_errunion_payload_ptr`;
  - the result of an allocating call.

  A token records `{id, region, path, parent token, suspended}`. Copies of a pointer value, `ptr_cast`, `bit_cast` between pointer types, and pointers loaded back from memory carry the same token. A borrow is **derived from** its parent token's place.
- **Borrow kind** comes from use, not from the type. A token is *exclusive over an interval* if it is written through during that interval, and *shared* otherwise. `*const T` only means Sema forbids writes to that pointee's own bytes. It says nothing about pointers stored inside those bytes. `*T` asserts nothing about uniqueness.
- **Owner.** The holder of the obligation to invalidate a heap region. A fresh region's owner is whoever receives the allocating call's result. Leaks are out of scope, so ownership is used for transfer events and diagnostics. It is not a separate check.
- **Transfer.** A call whose summary or contract invalidates a region reachable from an argument (`take(a, p)` frees `p`), or stores an owned token into a place that outlives the call. After a consuming transfer, the caller sees the region as dead.
- **Invalidation.** A region becomes `Dead{site}` through:
  - `frees` (allocator free or destroy);
  - slot invalidation (arena `reset` or `deinit`, `DebugAllocator.deinit`, container growth);
  - frame exit for `stack` regions.

  Invalidation applies on the paths where the operation occurs.

### 1.2 Rules (checks)

| Rule | Check | Violation |
| --- | --- | --- |
| R1 live access | A load, store, `memset`/`memcpy`, or a callee `requires live` through token `t` needs `region(t)` to be `Live` | `rejected` if `Dead`. `unproven` if `MaybeDead` or unknown |
| R2 valid free | `frees r by h` needs `r` to be `Live`, of kind heap, and a child of `slot(h)`. The freed token must address the allocation base (an empty path) with the extent of the allocating operation: `destroy` frees a `create` allocation, and `free` an `alloc` allocation | dead: double free; stack, global, or const: free of a non-heap region; a field path: free of an interior pointer. An element or unknown path, or a mismatched extent, is `unproven` |
| R3 no stack escape | At `ret`, no token of a `stack` region of this frame may be reachable from the return value, from a parameter's pointee, or from a global | `rejected` in the escaping function; the stored tokens become `Dead` in its summary |
| R4 exclusive use (strict) | A write through `t` to place `P` suspends every token `u` whose place may overlap `P`, unless `u` is `t` or an ancestor of `t`. A later access through a suspended `u` is a conflict | `rejected` if the overlap is definite; `unproven` if it is only possible |

R4 goes beyond today's Zig, which permits aliasing writes. It is the roadmap's "strict checked mode", and it is the only rule that makes the `disjoint` pair meaningful. Two places overlap unless their paths diverge at different field indices, or at different comptime-known element indices. `.elem(?)` may overlap every element.

### 1.3 Path model and verdicts

All AIR CFG paths are treated as feasible, as in Rust's MIR borrow checker. Branch conditions are not tracked, with one exception: exit-kind refinement on error unions (§5.2). Index values are not tracked either.

- **`accepted`**: every reachable instruction is supported, and every reachable call has a verified summary or a contract (checked or trusted). No budget was exhausted, and no rule fired on any path. This means "accepted under the stated model and the listed contracts". It is not a soundness proof.
- **`rejected`**: some rule fires on at least one CFG path, using only known facts. In the AIR checker, `MaybeDead` at a use remains unproven after a forced join because the alias and invalidation can come from different alternatives. The diagnostic gives the token's origin (borrow), the invalidating operation, and the use, each with a Zig source location.
- **`unproven`**: some check depends on unknown provenance or a possible-only overlap; or some reachable call has a missing effect; or some instruction is unsupported; or a budget ran out. Each case carries a reason code and a location. **Unknown is never accepted.**

The checked set is the root module's function instances (option: all). Library instances are consumed as summaries or contracts. A fixture's verdict is `rejected` if any checked function is rejected, otherwise `unproven` if any is unproven, otherwise `accepted`.

### 1.4 Constness: `getPtr(self: *const Self) ?*V`

The parameter is a token on the map's place with path `[]`. Loading a pointer field through it, for example `(*self).value` or a node's value slot, returns **the token that was stored in that field**. Its region is the map's backing slot or the value's heap region, not the map. Nothing in the result is marked shared because `self` was const.

Its summary is `returns contents(*arg0 .value)`, or for the btree, `returns child-of slot(*arg0, nodes)`. Writes through the result are allowed (R1 only). Invalidation comes from operations whose summaries or contracts invalidate the slot, such as insert and remove. Constness plays no part.

- `constness/mutable_value_valid` writes through `map.getPtr()` and is accepted.
- `constness/mutable_value_invalid` uses the same token after `a.destroy(p)` and is rejected by R1.

### 1.5 Why `disjoint/fields_valid` is accepted

`l = &value.left` and `r = &value.right` are sibling tokens on paths `[.field(0)]` and `[.field(1)]` of the same stack region. A write through `l` suspends only overlapping tokens, and the paths diverge at different field indices, so `r` is never suspended (and vice versa).

In `dynamic_index_unproven`, `&values[i]` and `&values[j]` have paths `[.elem(?)]` and `[.elem(?)]`. Each may overlap the other, so the write through `l` *possibly* suspends `r`, and the use of `r` is `unproven(possible-overlap)`. The reason must be possible overlap, not a missing contract (§6).

## 2. Where the facts come from

### 2.1 What AIR already carries

| Fact | AIR source |
| --- | --- |
| Stack regions | `alloc`, `ret_ptr` (`Air.zig:230`, `:246`); `inferred_alloc` is rewritten to `alloc` before export (`PerThread.zig:3494-3502`) |
| Place derivation | `struct_field_ptr`, `struct_field_ptr_index_N` (`:691-697`), `slice_elem_ptr` (`:738`), `ptr_elem_ptr` (`:747`), `slice`, `slice_ptr`, `ptr_slice_ptr_ptr`, `array_to_slice` (`:712-750`), `optional_payload_ptr` (`:660`), `unwrap_errunion_payload_ptr` (`:675`), `field_parent_ptr` (`:915`). Indices are operands: an interned ref means comptime-known, an instruction ref means runtime |
| Value flow | `load` (`:595`), `store`/`store_safe` (`:621-626`), `agg_field_val` (`:702`), `aggregate_init` (`:897`), `slice_elem_val`/`ptr_elem_val`/`array_elem_val` (`:730-743`), `memset`/`memcpy`/`memmove` (`:817-849`), `wrap_optional`/`optional_payload` (`:657-666`) |
| Provenance casts | `ptr_cast` (`:302`), `bit_cast` (`:289`) keep the token; `int_from_ptr`/`ptr_from_int` (`:308-314`) and `ptr_add`/`ptr_sub` (`:185-195`) lose path precision or provenance |
| Constants and globals | Interned refs: `InternPool.Key.Ptr.BaseAddr` gives `nav` (global), `uav` (constant), `comptime_alloc`, `int`, `eu_payload`, `field`, `arr_elem` (`InternPool.zig:2440-2503`) |
| Calls | `call*` with the callee as operand and args trailing (`Air.zig:380-386`, `Call` at `:1389-1391`). A comptime-known callee is interned: a `func` key or a pointer to one (`Sema.zig:6687-6703`). A generic callee is already the `func_instance` (`Sema.zig:7000-7062`) |
| CFG | Structured: `block`/`br` (`:342`, `:357`), `loop`/`repeat` (`:350-353`), `cond_br` (`:499`), `switch_br`/`loop_switch_br`/`switch_dispatch` (`:505-515`), `try`/`try_cold`/`try_ptr` (`:527-536`), `ret`/`ret_safe`/`ret_load` (`:600-613`), `unreach`/`trap` |
| Defer placement | Semantically present: deferred bodies are analyzed inline at every exit, so the cleanup code is in the right CFG position (§2.2) |
| Inline boundary (non-strip only) | `dbg_inline_block` with `DbgInlineBlock.func` (`Air.zig:549`, `:1383-1386`) |
| Statement locations (non-strip only) | `dbg_stmt {line, column}`, relative to the function's declaration line (`Air.zig:542`, `:1323-1326`) |
| Local names (non-strip only) | `dbg_var_ptr`, `dbg_var_val`, `dbg_arg_inline` (`:555-560`) |
| Parameters | `arg` with `zir_param_index`, which must be the first N instructions (`PerThread.zig:3452-3460`) |

### 2.2 What AIR loses, and where Sema still knows it

1. **Source locations under `-fstrip`.** `zirDbgStmt` returns immediately when `block.ownerModule().strip` (`Sema.zig:5846-5847`), and so does `addDbgVar` (`:5896`). Even without strip, AIR keeps only statement-level line and column. The node of a call or address-of expression is not in AIR. Every analysis function does hold a `LazySrcLoc` (`src`, `call_src`, `ptr_src`), which `LazySrcLoc.upgrade` and `SrcLoc.span` resolve (`Zcu.zig:2837-2849`, `:1336`).
2. **Inline-call expansion.** Inline calls switch `sema.code` to the callee's ZIR and map parameters directly to caller refs (`Sema.zig:7276-7284`). The callee's block is `dbg_inline_block` only if `need_debug_scope = !comptime && !typeof && !strip` (`:7286-7290`). Otherwise it is a plain `block`, which `resolveAnalyzedBlock` may splice into the parent (`:5409-5418`, `:5442-5452`). Under strip, the frame boundary, callee identity, and argument mapping all disappear. Without strip, the call site and arguments are still not recorded. This matters for the allocator API: `rawAlloc` and `rawFree` are `inline` (`lib/std/mem/Allocator.zig:146-166`), and so is `createAdvancedWithRetAddr` (`:182`).
3. **Comptime specialization.** Comptime calls emit no AIR. Generic instances are separate analysis units carrying `comptime_args` (`InternPool.zig:2291-2299`; `PerThread.zig:3423-3431` pre-maps them). The facts lost are which branches comptime pruned. The kept fact is instance identity (§3.2), which Sema has and AIR does not record per function.
4. **Defer and errdefer identity.** AstGen keeps one copy of each deferred body in `extra` (`AstGen.zig:3071-3108`). `genDefers` emits a ZIR `defer {index, len}` at each exit (`AstGen.zig:2999-3027`, `addDefer` at `:12241-12247`). Errdefers are included only on error exits: `ret` at `:8019`, `:8049`, `:8087`; `tryExpr` at `:5860`. Normal scope ends use `.normal_only` (`:2649`). Sema analyzes the body afresh at each `defer` instruction (`Sema.zig:1936-1950`), so AIR holds duplicated code with no marker. The defer/errdefer kind is not in ZIR either: `addDefer` drops the `Scope.Defer` tag. For diagnostics such as "deferred at line X, ran at exit Y", Sema must record the run. The kind is recovered at export from the AST node that encloses the body's first instruction.
5. **Call context.** For runtime calls, AIR keeps the callee and args but not `call_src` or per-argument source (`Sema.zig:7085-7095`). Diagnostics must name the invalidating call in Zig source.

### 2.3 Hook points (spike patch, gated by `-femit-ownership`)

The side table is a `?*OwnFacts` on `Sema`, next to `air_instructions` (`Sema.zig:47-48`). It is `null` unless export is enabled, so the default path stays one null check per hook. It is a dense array parallel to `air_instructions`:

```zig
const InstFact = extern struct {   // 16 bytes
    zir_inst: u32,   // ZIR instruction being analyzed when this AIR inst was created
    stmt: u32,       // index into `stmts` (last ZIR dbg_stmt seen, recorded even under strip)
    frame: u32,      // index into `frames` (0 = function body)
    cleanup: u32,    // index into `cleanups` (0 = not inside a deferred body)
};
```

Sparse maps hold `names` (alloc index to ZIR string), `calls` (call index to `{call_src, arg_srcs, resolved callee}`), `frames`, `cleanups`, and `stmts`.

| Hook | Site | Records |
| --- | --- | --- |
| H1 instruction creation | `Block.addInstAsIndex` and `insertInstAsIndex` (`Sema.zig:804-830`) | `InstFact` for the new index |
| H1b direct appends | `PerThread.zig:3455` (`arg`), `Sema.zig:7287` (inline block), `:6881` (generic dummy alloc), and any other `sema.air_instructions.append` | Pad to `air_instructions.len` at export; `arg` gets `frame=0`, `zir_inst=param` |
| H2 ZIR cursor | `analyzeBodyInner` loop (`Sema.zig:1133-1135`) | `sema.own.cur_zir = inst` |
| H3 statement location | `zirDbgStmt` (`Sema.zig:5846`), **before** the strip return | Append `{baseline, line, column}` to `stmts` and set the current stmt |
| H4 local names | `addDbgVar` (`Sema.zig:5889`), before the strip return at `:5896` | `names[alloc] = name` |
| H5 defer run | `.@"defer"` arm (`Sema.zig:1936-1950`) | Push `{defer_body_index, run_site_zir, baseline}` around `analyzeBodyInner(defer_body)`; pop after |
| H6 inline call | `analyzeCall` inline path (`Sema.zig:7270-7300`) and its result return | Push frame `{callee: func IP index, call_src, parent frame, arg refs, block_inst}`; record the result ref |
| H7 runtime call | `analyzeCall` (`Sema.zig:7085-7095`) | `calls[call] = {call_src, arg srcs via args_info.argSrc, func_val/instance}` |
| H8 precise access locations | `analyzeLoad` (`Sema.zig:31163`), `storePtr2` (`:29984`), `fieldPtr` (`:26583`), `elemPtr` (`:27387`), `analyzeRef` (`:31102`) | Override the default location with the node-level `src` for the instruction each creates |
| H9 move out | `analyzeFuncBodyInner` after `flushExports` (`PerThread.zig:3542-3551`) | Move `OwnFacts` out alongside the `Air` (change the return type to a struct) |
| H10 serialize | `analyzeFuncBody` after `:2301`, before `:2313` | Serialize one record from pre-legalize AIR plus facts; free the facts |

Records are produced on several threads (`pt.tid`). Each thread buffers its records, and the flush at the end of `Compilation.update` sorts them by instance ID, so output order is deterministic. Export runs with `-fno-emit-bin`, because analysis happens before the codegen branch at `PerThread.zig:2313`. For the spike, `-fincremental` together with `-femit-ownership` is a usage error.

Stability: Sema sometimes overwrites instructions in place (for example `zirDbgStmt`'s replacement at `:5851-5859`, and `PerThread.zig:3494-3502`), and it orphans some indices (elided inline blocks). Facts describe the creating operation, not the tag. The checker walks only from `main_block`, so orphaned entries are ignored.

## 3. Export format

### 3.1 Container

JSON Lines, UTF-8, `\n`-terminated. Keys are emitted in a fixed order with no floats. Line 1 is a header. Each later line is one analyzed function instance, sorted by `id`. The file is written as `<emit>.ownership.jsonl`, with the option modeled on `-femit-llvm-ir` (`src/main.zig:1646-1651`).

```json
{"kind":"header","schema":"zig-ownership-export","version":1,"zig":"0.17.1","build_id":"<sha256>","contracts":"<sha256 of canonical contract set>","target":"x86_64-linux-musl","optimize":"Debug","strip":false}
```

### 3.2 Stable instantiation identity

In process, a function is its InternPool `Index`. Equality and hashing for a `func` key are `generic_owner` plus `comptime_args` (plus `ty` and the coercion bit), or `owner_nav` for non-generic functions (`InternPool.zig:2800-2824`, `:2934-2955`, fields at `:2247-2299`). None of these values is stable across runs:

- `Index` values are per-thread (`tid`).
- Instance `Nav`s are named `{name}__func_{counter}` (`InternPool.zig:9804-9807`).
- Anonymous types are named with the global `zcu.anon_name_counter` (`Sema.zig:35363-35378`).

The export therefore defines:

```
id   = "f1:" ++ hex(sha256("zig-own-id\x001\x00" ++ decl ++ "\x00" ++ canon(comptime_args) ++ "\x00" ++ canon(fn_ty)))
decl = module_name ":" file_sub_path "::" decl_chain
```

`decl_chain` is the container nesting from ZIR, where a struct returned by a function contributes the function's name. Examples: `std:array_list.zig::Aligned.append`, `std:mem/Allocator.zig::destroy`, `root:local_invalid.zig::main`.

`canon` prints types and values structurally:

- named types as `decl`;
- generic types as `decl(args…)`;
- anonymous types as `file:byte_offset_of_container_keyword` plus their captures;
- pointer values to navs as the nav's `decl`;
- `uav` constants by content.

It never prints IP indices or counters. The two `DebugAllocator` configurations in `transfer/double_free_*` therefore yield distinct, reproducible IDs for `allocator()`.

### 3.3 Record

```text
{ kind:"func", id, decl, fqn (informational, unstable), generic_owner (decl|null), comptime_args:[canon|null],
  fn_ty, file, decl_line, strip,
  params:[{index, zir_param_index, ty, name}],
  body:[inst…],                         // main block, nested
  insts:{ "<idx>":[tag, ty, operands…] },// operands: {"i":idx} | {"ip":canon} | {"body":[…]}
  facts:{ src:{"<idx>":[line,col]}, frames:[…], cleanups:[…], names:{…}, calls:{…} } }
```

Bodies nest the way AIR does: `block`/`loop`/`dbg_inline_block` carry `body`, `cond_br` carries `then`/`else`, `try` carries `err`, and `switch_br` carries `cases`/`else`. Interned operands are rendered with `canon`. A function-reference operand is rendered as `{"fn": id}`, which resolves calls such as `f(a, p)` statically.

### 3.4 Example: `copies/local_invalid.zig`, `main`

This record is illustrative. Indices, hashes, and the elided std details are not from a real run. Lines are absolute.

```json
{"kind":"func","id":"f1:9c41…","decl":"root:local_invalid.zig::main","fqn":"local_invalid.main","generic_owner":null,"comptime_args":[],"fn_ty":"fn () @typeInfo(@typeInfo(@TypeOf(main)).@\"fn\".return_type.?).error_union.error_set!void","file":"local_invalid.zig","decl_line":9,"strip":false,"params":[],
 "body":[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15],
 "insts":{
  "0":["dbg_stmt",null,{"line":10,"col":5}],
  "1":["call","void",{"fn":"f1:print…"},{"ip":"\"fixture-start\\n\""}],
  "2":["alloc","*std:heap/debug_allocator.zig::DebugAllocator(.{})"],
  "3":["store_safe","void",{"i":2},{"ip":"std:heap/debug_allocator.zig::DebugAllocator(.{}).init"}],
  "4":["dbg_var_ptr","void",{"i":2},"debug"],
  "5":["call","std:mem/Allocator.zig::Allocator",{"fn":"f1:dbg.allocator…"},{"i":2}],
  "6":["call","error{OutOfMemory}!*u8",{"fn":"f1:create(u8)…"},{"i":5}],
  "7":["try","*u8",{"i":6},{"err":[{"cleanup":1,"body":[16]},17]}],
  "8":["dbg_var_val","void",{"i":7},"p"],
  "9":["store_safe","void",{"i":7},{"ip":"7"}],
  "10":["dbg_var_val","void",{"i":7},"alias"],
  "11":["call","void",{"fn":"f1:destroy(*u8)…"},{"i":5},{"i":7}],
  "12":["call","void",{"fn":"f1:consume…"},{"i":7}],
  "13":["block","void",{"cleanup":2,"body":[14]}],
  "14":["call","std:heap/debug_allocator.zig::Check",{"fn":"f1:dbg.deinit…"},{"i":2}],
  "15":["ret_safe","noreturn",{"ip":"{}"}],
  "16":["call","std:heap/debug_allocator.zig::Check",{"fn":"f1:dbg.deinit…"},{"i":2}],
  "17":["ret_safe","noreturn",{"i":7}]},
 "facts":{
  "src":{"1":[10,20],"2":[11,5],"5":[13,26],"6":[14,22],"7":[14,15],"9":[15,8],"11":[17,6],"12":[18,5],"14":[12,15],"16":[12,15]},
  "frames":[],
  "cleanups":[{"id":1,"kind":"defer","defer_at":[12,5],"exit":"try","exit_at":[14,15]},{"id":2,"kind":"defer","defer_at":[12,5],"exit":"scope_end","exit_at":[19,1]}],
  "names":{"2":"debug"},
  "calls":{"6":{"call_at":[14,19],"args_at":[[14,15]]},"11":{"call_at":[17,6],"args_at":[[17,5],[17,15]]},"12":{"call_at":[18,5],"args_at":[[18,13]]}}}}
```

The checker's diagnostic for this record:

```
rejected local_invalid.zig:18:13 use after free through local
  borrow: heap region from a.create(u8) at 14:19, carried by `alias` (same token as `p`, 16:11)
  invalidated: a.destroy(p) at 17:6 [contract std:mem/Allocator.zig::destroy, trusted]
  use: consume(alias) at 18:5 requires live region(arg0) (read at 6:61)
```

## 4. Sidecar contracts

### 4.1 Format

The format is line-oriented and versioned, with one directive per line and `#` comments. It is designed to be reviewed as a diff.

```
ownership-contracts 1

contract std.mem.Allocator.create
  match std:mem/Allocator.zig::create          # all instances of this decl
  trust trusted "zero-size branch returns @ptrFromInt (Allocator.zig:320-323); path-insensitive body check cannot discharge it"
  on normal returns fresh child-of slot(handle(arg0))
  on error  returns none
end

contract std.mem.Allocator.destroy
  match std:mem/Allocator.zig::destroy
  trust trusted "body ends in vtable.free (runtime-indirect)"
  on normal frees region(arg1) by handle(arg0)
end

contract std.mem.Allocator.free
  match std:mem/Allocator.zig::free
  trust trusted "len==0 early return (Allocator.zig:474) not path-modeled"
  on normal frees region(arg1) by handle(arg0) unless-empty
end

impl std.heap.ArenaAllocator
  vtable std:heap/ArenaAllocator.zig::alloc std:heap/ArenaAllocator.zig::free   # identifies the handle
  handle-slot slot(deref(handle.ptr), arena)
end

contract std.heap.ArenaAllocator.reset
  match std:heap/ArenaAllocator.zig::reset
  trust trusted "sub-allocation from nodes is pointer arithmetic"
  on normal invalidates slot(*arg0, arena)
end

contract std.heap.ArenaAllocator.deinit
  match std:heap/ArenaAllocator.zig::deinit
  trust trusted "same"
  on normal invalidates slot(origin(arg0), arena)      # arg0 is by value; origin = place it was loaded from
end

contract std.ArrayList.append
  match std:array_list.zig::Aligned.append
  trust trusted "capacity guard and zero-length free not path-modeled"
  writes (*arg0).items opaque
  on normal invalidates slot(*arg0, items); (*arg0).items := fresh child-of slot(*arg0, items) by handle(arg1)
  on normal (*(*arg0).items).elem := old (*(*arg0).items).elem; (*(*arg0).items).elem := arg2   # elements move to the new storage
  on error  invalidates-none
end

contract std.ArrayList.appendAssumeCapacity
  match std:array_list.zig::Aligned.appendAssumeCapacity
  trust trusted "capacity precondition is asserted, not modelled"
  on normal (*(*arg0).items).elem := arg1                                                        # no invalidation
end

contract std.debug.print
  match std:debug.zig::print
  trust trusted "stderr lock and writer internals (globals, atomics)"
  scope arg0 fields are integers, floats, bools, or byte strings   # other types may run format callbacks or follow pointers
  requires live region(arg0)                                       # a byte string's bytes are read
end

contract std.debug.FullPanic(std.debug.defaultPanic)
  match std:debug.zig::FullPanic.*
  trust trusted "formats its arguments to stderr and aborts"
  requires live region(argN)
  noreturn
end
```

**Effect atoms:**
- `reads P`, `writes P [opaque]`;
- `requires live region(E)`;
- `frees region(E) by handle(H) [unless-empty]`;
- `invalidates region(E) | slot(P, label) | none`;
- `returns none | alias(E) | borrow(P) | fresh child-of slot(…)`;
- `P := E` (store);
- `noreturn`;
- `effects none`;
- `scope …`: the argument types an instance must have for the contract to apply. An instance outside its scope is `unproven(contract-scope)`.

**Expressions:** `argN`, `*argN`, `(*argN).field`, `global(decl)`, `origin(argN)`, and `handle(argN)`. `handle(argN)` is the pair `(provenance of argN.ptr, vtable constant)`, matched to an `impl` by the vtable's function decls.

`writes … opaque` marks allocator- or container-private state that R4 ignores.

**SQLite row and statement lifetimes.** A successful `Connection.prepare` creates a statement identity for the C handle `Statement.stmt`. `Statement.step` invalidates the previous row on every exit. The row result carries the statement identity and the new row generation through by-value `Row` copies. `Statement.reset` invalidates the current row and keeps the statement. `Statement.finalize` invalidates both.

`Row.column` returns a tagged `Value`. The text and blob payloads borrow the current row. `Row.dupe` returns an `OwnedValue` whose text or blob comes from the supplied allocator. `OwnedValue.deinit` frees that allocation. `Statement.parameterName` borrows the statement itself, so the name survives steps and resets.

The AIR prototype trusts the pinned wrapper functions at the C boundary. It represents the potential text and blob payloads with the same abstract region and does not infer a column's tag or length from SQL. Its connection contract covers in-memory opens without diagnostic output, prepares, and closes with no outstanding statements. Other SQLite effects require their own summaries.

**B-tree value pointers.** The AIR contract covers the pinned `stdx.btree.Auto(u32, u32)` instance initialized with `.init`, through its first insertion and a clear. The first `put` allocates the leaf. `getPtr` returns a mutable pointer into that leaf through a const receiver. `clearAndFree` frees the leaf with the original allocator and invalidates every such pointer. These are implementation lifetime effects. The shared `lockPointers` and `unlockPointers` counter models the declared Debug guard. A mutation while locked, an unknown key, or an insertion into a populated tree is unproven under this contract.

### 4.2 Checking a contract against a visible body

When the export contains an instance whose `decl` matches a contract:

1. The checker computes that instance's body summary bottom-up, using callee summaries and contracts but **excluding the instance's own contract**.
2. It checks refinement, per exit kind:
   - body requirements ⊆ contract requirements;
   - body invalidations ⊆ contract invalidations (a contract may over-approximate);
   - body result provenance ⊆ contract result provenance;
   - body stores ⊆ contract stores;
   - the body has no unknown effects.

   "Contract X subsumes body Y" means each region expression of Y, instantiated with formal parameters, is covered by X. A slot covers its children.
3. The outcome is recorded:
   - `checked`: refinement holds, and callers use the contract.
   - `trust trusted "…"`: the check failed or was unproven, and the contract is still used. The failure reason is reported next to the stated reason.
   - Untrusted and failing: callers see `unproven(contract-mismatch)`.

   Contracts that match no analyzed body are `boundary` if the target is extern, a vtable slot, or a function-pointer type. Otherwise they are `unexercised`.

Every result lists each contract used, with its `trust` state and the body-check outcome. These are the **trusted boundaries**, counted for Milestone D.

Expected spike outcome: the allocator, arena, container, and print contracts are trusted, for the reasons in their `trust` lines. Those reasons come from the bodies:
- `allocBytesAligned`'s runtime zero-size branch (`Allocator.zig:320-323`);
- `free`'s `len == 0` return (`:474`);
- `remap`'s `new_len == 0` path (`:385-388`);
- `ensureTotalCapacityPrecise`'s free-then-reassign (`array_list.zig:1355-1380`).

`ArenaAllocator.allocator` and `DebugAllocator.allocator` need no contract: their bodies return `{ptr = arg0, vtable = const}` (`ArenaAllocator.zig:34-44`), and the `impl` entry interprets that value.

### 4.3 Container contracts and teardown (O3c)

The textual checker matches container operations by mangled name. Each contract states whether it models implementation lifetime effects or a declared API restriction:

- `array_list.Aligned(T).{ensureUnusedCapacity,ensureTotalCapacity,ensureTotalCapacityPrecise,append,addOne}` model growth: the old `items` storage is freed through the allocator (and therefore dies, with its element tokens), a fresh storage region takes its place, existing element cells move to it, and the appended element is written to the unknown-element cell. The allocator handle is required; a missing handle is `unproven(allocator-handle)`. `on error` leaves the list unchanged.
- `array_list.Aligned(T).{appendAssumeCapacity,addOneAssumeCapacity}` are a declared API restriction: capacity is asserted, not grown, so no storage moves.
- `array_list.Aligned(T).pop` reads the last element cell; `allocatedSlice` reads the storage; `deinit` frees the storage through the allocator once.
- `swiss.map.Custom(hash_map.StringContext,[]const u8,V).put` is a declared borrowing restriction: it retains a borrowed key descriptor, and table growth frees only table storage, never key payloads. `get` reads the key bytes and stored keys, with no lifetime effect. `deinit` frees table storage without reading or freeing key bytes. A failed `put` leaves the map's contents unchanged. `hash_map.StringContext.{hash,eql}` read their byte arguments.
- A loop that traverses an indexed sequence and frees each element's payload is recognized statically and checked as **collection teardown**: one pass over the union of element cells, so every distinct element is freed once and the induction variable does not cause a second free. Other loops keep the ordinary fixpoint.

These contracts are trusted boundaries for the same reason as the allocator and print contracts: their bodies contain remap, vtable, or runtime-zero-size branches the textual model does not follow. A client that stores an owned token into a container and then drops the container must rely on the container's contract, and every accepted result lists it.

### 4.4 Contract identity and cache keys

Contract identity is `decl` plus the SHA-256 of the contract's canonical text (directives normalized, comments stripped). The set digest is the SHA-256 of the identities sorted by `decl`.

The out-of-process checker is the only consumer of contracts, so they do not change Sema's output. They still enter the compiler's keys, so that an export and a future cached verdict can never be reused under different contracts:

1. **Shared hasher.** `Compilation.create` seeds `cache.hash` (`src/Compilation.zig:1991-2015`). Patch 0009 adds the owned build ID right after `build_options.version` (hunk `@@ -1990,6 +1990,8 @@`). The spike patch adds, **only when `-femit-ownership` is set**, `"ownership-export-v1"` and the contract set digest. The comment at `:2014-2015` already establishes that whether a file is emitted matters.
2. **Whole cache mode.** `addNonIncrementalStuffToCacheManifest` (`Compilation.zig:3357-3375`) adds each `--ownership-contracts` file to the manifest by content, the same way alive source files are added (`PerThread.zig:221-240`).
3. **Incremental mode.** This mode is excluded for the spike. If enabled later, the digest is added to the artifact-directory hash at `Compilation.zig:2290-2312`.
4. **Build runner.** The Maker graph hash already includes the owned cache ID (patch 0009, `lib/compiler/Maker.zig` `@@ -639,6 +650,7`). For the spike, contracts are passed on the CLI. A `std.Build` option is O5 work.

The export header repeats `contracts`. The checker refuses to run on a header whose digest does not match the contract files it was given. With export disabled, none of these additions happen, so the qualified compiler's cache keys stay unchanged.

## 5. Checker architecture

The checker is out of process for the spike. Python under buildlib is the default, because `run.py` is Python. Inputs are the export, the contracts, and budgets. The output is one JSON result.

### 5.1 Pipeline

1. Parse the header and verify the schema version and contract digest.
2. Build the call graph from `call` operands. Callees are `{"fn": id}` (direct or comptime pointer), or runtime refs resolved by points-to.
3. Compute SCCs, then analyze bottom-up. Within an SCC, iterate summaries to a fixpoint (budgeted).
4. For each instance, run abstract interpretation over the structured AIR, producing a summary and violations.
5. Run contract body checks (§4.2).
6. Compute verdicts for the checked set and list trusted boundaries.

### 5.2 Per-function state and transfer

**State:**
- region status: `Live | Dead{sites} | MaybeDead{sites} | Unknown{reason}`;
- abstract memory: cell to token set;
- token table, including R4 suspensions;
- SSA environment: AIR ref to abstract value. Values are trees: struct and array fields hold token sets, and slices are `(token set, len)` with `len` either `0` or `⊤`. A comptime-known empty slice has `len=0` and no token, and freeing it has no effect (`Allocator.free` returns for a zero-length slice).

**Structured CFG walk.**
- `block`: the result state is the join over all `br` states targeting it.
- `loop`: run the body from the entry state, then from repeat states until stable. Accumulate exits by destination and normalize their region names before merging. The entry state's exits include the zero-iteration case. Widen changing list length and capacity to unknown and changing scalar-only cells to unknown. Keep initialization facts outside scalar widening. If the fixpoint fails to stabilize within the limit, report `unproven(budget:loop)`.
- `cond_br` and `switch_br`: each arm starts from the incoming state.
- `try`: the error body starts from the call's error-exit state. The continuation uses the normal-exit state.
- Terminators end paths. `ret*` collects an exit state per exit kind and runs R3.

**Joins.** Status is joined pointwise (`Live ⊔ Dead = MaybeDead`), memory cells by union, and suspensions by union with the weaker certainty when configurations must be merged. A join normally keeps up to *k* complete configurations instead of merging them: the environment, memory, region facts, suspensions, saved callers, error alternatives, predicates and diagnostics travel together, so a pointer and the lifetime it depends on are never separated by a union.

**Semantic equality.** Two configurations are equal only when every fact that can change a later transfer or verdict is equal: region status and lifetime certainty, region kind, allocator owner, extent, generation counters, error-exit alternatives, check bindings, the control destination and pending result, abstract memory, SSA environment and suspensions. Source locations are presentation and do not participate.

**Exit-kind refinement.** A call returning `E!T` yields a pair of states `(S_ok, S_err)` from the callee's per-exit summary, tagged to the result ref. `try`, `is_non_err`/`is_err`, and `unwrap_errunion_*` on that ref select the matching state. Without this, `cleanup/errdefer_valid` would see `make`'s error-path `destroy` on its success branch and be falsely rejected.

**Updates.** A store whose destination resolves to exactly one cell in a non-summary region does a strong update. Otherwise it does a weak update (union). Aggregate and field cells stay coherent: a store to a place replaces every cell below it, and rebuilds every enclosing aggregate cell from its fields, so a whole-object load and a field load see the same value. An enclosing cell that has no field breakdown at that step takes the union of its old value and the stored tokens. Allocations in loops use recency: the most recent region stays strongly updatable, and older ones are summarized.

**Function exits.** The AIR checker propagates normal and error configurations, including their memory effects and error tags, into the caller. `try`, `catch`, and error-union branches select outcomes using those tags. An unknown tag keeps both possibilities. Allocator failure preserves the preallocation state. The supported list growth and Swiss insertion contracts preserve the pre-call container state on allocation failure. SQLite step invalidates the prior row on both outcomes. Frame-local memory leaves scope before a return join.

A forced join preserves dead status when every alternative says dead. When only some alternatives say dead and can still reach the region, the joined status is `MaybeDead`. A concrete alias on a dead path keeps that region reachable. An opaque value on a dead path keeps it reachable when it covers a projection with a known alias in another alternative. Coverage includes an opaque containing aggregate and an overlapping wildcard element. An opaque sibling remains unknown when read independently.

Aggregate reconstruction combines simultaneous fields. A field with unknown contents keeps its opacity without making the entire aggregate partially initialized. Partial initialization from a missing aggregate persists through reconstruction and later joins. A use of `MaybeDead` remains unproven.

**Branch and loop joins** use the same reachability rule as function exits, with the current frame's live SSA values as an extra route.

**Allocation generations.** Each path counts the allocations at each site, and the `n`th becomes `site#n`. Counters come from the shared pre-branch state, so a name means the same object on every path, and branch and exit joins need no renaming. Only loop heads normalise: both joined states map their generations relative to their own counter, so the current object is `#2`, the previous one `#1`, and older ones fold into the summary `#0`. A free of the summary makes it possibly dead, and a summary is definitely dead only when every member is. A free whose pointer may name more than one region marks each candidate possibly dead. It is `unproven(ambiguous-free)` only if some candidate would be an invalid free. Storage that holds a list's elements or a map's table is named by the logical container, not by the allocating call context, so every growth site of one container shares a generation series. Renaming a container also renames its derived storage regions and generation sites.

**Container summaries.** A list records length and capacity per logical list object, the token set naming the `ArrayList`, so a first append gives an empty list its element shape and a grow is recognised even when the allocator's `ensureUnusedCapacity` call is far from `appendAssumeCapacity`. A Swiss map records retained borrowed key descriptors, table storage and emptiness; growth and `deinit` free table storage and never key payloads.

**Open problem: correlation across joins.** The prototype now keeps bounded alternatives instead of merging at every join. Each branch, helper return, loop head and error exit carries complete configurations. At a join the checker normalizes generations, orders and deduplicates by semantic signature, and keeps up to *k* = 4 alternatives per control destination. Facts that only refine feasibility (assumptions) and the initialised-cell set are joined conservatively inside an otherwise identical group. When more than *k* alternatives reach one destination, they are merged, the merge site is recorded in `merges`, and any violation that only the merged configuration witnesses is reported as `unproven(merged-alternatives:…)` rather than a rejection. The bound is a measurement input (`--alternatives`), not a correctness argument.

**Scalars and derived pointers.** The AIR checker folds supported integer operations, booleans and known tags. Integer truncation uses the target width and signedness. Literal signed division and remainder round the quotient toward zero. Unsupported scalar results stay unknown and keep both predicate arms reachable. Pointer derivations retain their allocation region. A scalar bit cast stays unknown.

Memory cells carry definite or partial initialization. Missing cells contribute partial initialization when a forced join merges them with present cells. A weak store through an unknown element leaves a partial wildcard cell. A concrete-index load ignores partial wildcard cells. A wildcard load over a partial cell gives unknown provenance. A copy with known coverage updates only the covered cells and carries their initialization. When source shape or contents cannot establish pointer provenance, the copy poisons the affected destination.

Trusted summaries describe effects and use the same deallocation checks as visible bodies. One free checks each distinct allocation base once, even when joined tokens have different borrow origins. The checker checks lifetime, allocation base, extent, and allocator identity before accepting the operation.

**Predicates.** Constants and known booleans are tracked in values; `cmp_*`, arithmetic and `is_non_null`/`is_null` fold them. A `cond_br` on a known boolean explores only the feasible arm, and one on a repeated condition records an assumption so the matching arm on the second branch excludes the incompatible path. A call's success is tracked, so `is_non_err` on a call with no normal (or no error) exit folds to a constant and prunes the dead arm. Stores mark initialised cells and keep uncertain wildcard writes partial, which is separate from unknown provenance. `assume(condition, value)` proves a configuration infeasible when it contradicts an existing assumption.

**Loads.** A load returns the tokens stored in the cell. **Provenance survives memory round trips.** This is BorrIR's first failure, avoided.

### 5.3 Calls

For each `call`:
1. Resolve the callee: an interned function, a token set of function values, or unknown.
2. Take the summary or contract. A checked or trusted contract overrides the body summary.
3. Instantiate it: map `argN` paths to caller values, create fresh regions as `heap(callsite·site)`, resolve `handle` and `origin`, apply requirements (R1/R2), invalidations, stores, and suspensions from callee writes (R4 with the argument's token as writer), and bind the result per exit kind.

A missing summary and contract, an unknown callee, or an unknown effect makes the caller `unproven(missing-effect, call site)`. A `noreturn` callee is instantiated like any other call: its summary or contract applies, including reads, writes, frees and callbacks before it exits, and only then is the caller's continuation dropped. The return type alone never justifies skipping the callee. Only individually modelled panic operations have a narrower rule: a trusted `panic` contract reads its arguments and ends the path. Error-return-trace instructions (`save_err_return_trace_index`, `set_err_return_trace`, `err_return_trace`) are modeled as no-ops on user regions.

**Summaries for visible helpers** come from bodies. This is BorrIR's third failure, avoided: `take`'s `destroy` becomes `on normal frees region(arg1)` and reaches every caller.

### 5.4 Summary content

Each exit kind (`normal`, `error`) carries:
- `requires` (live, free-capable) over parameter-relative regions;
- `invalidates`;
- `stores` to parameter pointees and globals;
- `returns`;
- `fresh` regions with their slot;
- callee R4 writes;
- `unknown` reasons.

Globals are places. A callee's store to `global(escaped)` appears in its summary and updates the caller's memory, which `cleanup/errdefer_invalid` needs.

### 5.5 Unknowns are never accepted

Each of the following sets a reason and makes the function `unproven`:
- `ptr_from_int`, or `int_from_ptr` flowing back into a pointer;
- a `ptr_add` beyond a tracked array;
- an unmatched `field_parent_ptr`;
- use of `undefined` pointer values;
- `assembly`;
- atomic RMW or cmpxchg on pointer cells;
- any AIR tag not in the checker's supported table (the table is versioned with the checker);
- a call with a missing effect;
- an exhausted budget.

Poison is per value, so an unknown that never reaches a check still marks the function unproven only through the missing-effect or unsupported rules. Those rules are function-wide on purpose.

### 5.6 Budgets (deterministic; no wall-clock limits)

| Budget | Default (spike) | On exhaustion |
| --- | --- | --- |
| Instruction visits per instance | 2,000,000 | `unproven(budget:visits)` |
| Alternatives per join destination | 4 | Merge, record `merges`, and report merged violations as `unproven(merged-alternatives:…)` |
| Loop fixpoint iterations | 32 | `unproven(budget:loop)` |
| SCC summary iterations | 16 | All SCC members unproven |
| Regions per instance | 4,096 | Unproven |
| Tokens per value | 64 (then `⊤`) | Uses of `⊤` are unproven |
| Call-context depth for region naming | 2 | Deeper sites merged (sound, less precise) |

### 5.7 BorrIR's audited failures, and how this design avoids them

| BorrIR failure | This design |
| --- | --- |
| Provenance lost on loads from memory | Abstract memory maps cells to tokens; a load returns the stored tokens (§5.2) |
| Loans reset per basic block | State flows across the structured CFG with joins and loop fixpoints; no per-block reset |
| No summaries for visible helpers | Bottom-up summaries from every exported body (§5.3) |
| `free` of a non-heap region not checked | R2 needs a heap child of the handle's slot; stack, global, and const regions are rejected |
| Identity-function alias | `returns alias(arg0)` summary |
| LLVM `readonly`/`noalias` used as ownership | Facts live only in the export; no optimizer-visible attributes |

### 5.8 Result format

```json
{"kind":"result","version":1,"export":"<sha256>","contracts":"<sha256>","verdict":"rejected",
 "functions":[{"id":"f1:9c41…","decl":"root:local_invalid.zig::main","verdict":"rejected",
   "violations":[{"rule":"R1","use":[18,5],"borrow":[14,19],"invalidated":[17,6],"region":"heap(11·create)"}],"unproven":[]}],
 "trusted":[{"contract":"std.mem.Allocator.destroy","id":"<sha256>","body_check":"failed: vtable call"}],
 "measures":{"instances":312,"checked":3,"visits":48210}}
```

The AIR prototype writes one JSON record per checked function with `runner.py module … --records=PATH`. A record carries `verdict`, `violations` and `unproven` reasons, and the trusted `contracts` it used. It also carries `requirements`: the preconditions inferred on the function's own parameters, which every caller must discharge. A `free-capable` requirement names the allocator regions the free used, and requires the allocation base. `discharged` lists the visible callees whose bodies were checked against this function's concrete arguments, so their requirements were discharged at these call sites. `missing` and `unresolved` name callees without a body or contract. A `budget:` reason names an exhausted budget.

## 6. Fixture mapping

### 6.1 Legend

**Facts:**

| Code | Fact |
| --- | --- |
| P | places and paths |
| M | memory provenance (load/store) |
| Rh, Rs, Rg, Ra, Rb | heap, stack, global, arena slot, and container slot regions |
| T | token derivation |
| X | transfer |
| I | invalidation |
| C | summary of a visible body |
| K | cleanup run (defer or errdefer) |
| E | exit-kind split |
| J, Lp | join, loop fixpoint |
| Esc | R3 |
| A | R4 |
| L | source locations (all fixtures) |
| ID | instance identity |

**Contracts:**
- `B` = `std.debug.print` + `DebugAllocator.deinit` (trusted) + the `DebugAllocator` impl + noreturn panics. All 40 fixtures need `B`.
- `cr` = `Allocator.create`, `ds` = `Allocator.destroy`, `al` = `Allocator.alloc`, `fr` = `Allocator.free`.
- `ar` = Arena impl + `reset`/`deinit`.
- `ls` = `ArrayList.append`/`deinit`.
- `dn` = `std.mem.doNotOptimizeAway` (trusted; asm path, `mem.zig:4873-4900`).

### 6.2 Table

| Fixture | Expect | Facts | Contracts | Design verdict | Notes |
| --- | --- | --- | --- | --- | --- |
| arena/deinit_invalid | rejected | Rs Ra Rh T I(origin by-value arg) C(consume) | B ar cr | rejected | `deinit` takes `ArenaAllocator` by value; `origin(arg0)` must be a direct `load` of the arena alloc, otherwise unproven |
| arena/deinit_valid | accepted | same | B ar cr | accepted | |
| arena/reset_invalid | rejected | Rs Ra Rh T I C | B ar cr | rejected | `reset` invalidates the slot in every mode |
| arena/reset_valid | accepted | same | B ar cr | accepted | |
| calls/indirect_invalid | rejected | Rh C(take) X I | B cr ds | rejected | Callee is an interned `&take` (Sema.zig:6687-6703); not runtime-indirect (§0.4) |
| calls/indirect_valid | accepted | Rh C X | B cr ds | accepted | |
| cleanup/defer_invalid | rejected | Rh K I C | B cr ds | rejected | Deferred `consume` runs after `destroy` at scope end; K names the defer line |
| cleanup/defer_valid | accepted | Rh K I | B cr ds | accepted | `try` error path runs only the earlier `debug.deinit` defer |
| cleanup/errdefer_invalid | rejected | Rh Rg K E C(make: stores global, frees on error exit) J M | B cr ds | rejected | Global `escaped` holds `MaybeDead` after `catch {}`; needs per-exit global stores |
| cleanup/errdefer_valid | accepted | Rh K E C | B cr ds | accepted | **Requires E**; without it, falsely rejected |
| constness/mutable_value_invalid | rejected | Rh Rs(analyzeRef temp, Sema.zig:31149) M C(getPtr returns loaded field) I | B cr ds | rejected | `*const` receiver does not shield the returned `*u8` |
| constness/mutable_value_valid | accepted | same | B cr ds | accepted | Write through the result is allowed |
| container/element_invalid | rejected | Rb T(slice_elem_ptr on loaded `items`) I Lp J | B ls | rejected | Zero-iteration path also exists; `MaybeDead` suffices |
| container/element_valid | accepted | Rb T K(`list.deinit`) Lp | B ls | accepted | Rests on trusted `ls` |
| container/slice_invalid | rejected | Rb T M I Lp | B ls | rejected | |
| container/slice_valid | accepted | Rb T Lp K | B ls | accepted | |
| control_flow/branch_join_invalid | rejected | Rh I J | B cr ds | rejected | `MaybeDead` at the join |
| control_flow/branch_join_valid | accepted | Rh J | B cr ds | accepted | |
| control_flow/loop_join_invalid | rejected | Rh I Lp J | B cr ds | rejected | Also reports a back-edge double free (R2) inside the loop; the header property (use after) is reported too |
| control_flow/loop_join_valid | accepted | Rh Lp | B cr ds | accepted | |
| copies/field_invalid | rejected | Rh P(aggregate field) I | B cr ds | rejected | Expected as `aggregate_init` + `agg_field_val` (SSA), not memory |
| copies/field_valid | accepted | same | B cr ds | accepted | |
| copies/local_invalid | rejected | Rh T I | B cr ds | rejected | No AIR for `const alias = p` (§0.6); example in §3.4 |
| copies/local_valid | accepted | Rh T | B cr ds | accepted | |
| copies/return_invalid | rejected | Rh C(identity: `returns alias(arg0)`) I | B cr ds | rejected | |
| copies/return_valid | accepted | same | B cr ds | accepted | |
| copies/slice_invalid | rejected | Rh Rs M P(`elem(0)`) I | B cr ds | rejected | `&items` creates an alloc+store (Sema.zig:31149-31160); load returns the stored token |
| copies/slice_valid | accepted | same | B cr ds | accepted | |
| disjoint/dynamic_index_unproven | unproven | Rh P(`elem(?)`) T A memset | B al fr dn | unproven | Reason must be `possible-overlap` at `r.* += 1` (20:5); `dn` must exist, or the reason becomes `missing-effect` |
| disjoint/fields_valid | accepted | Rs P(field 0/1) T A | B | accepted | Disjoint field paths |
| escape/callback_context_invalid | rejected | Rs M C(set: `(*arg0).p := stack`) Esc | B | rejected | Rejected in `set` (R3); main's `consume(ctx.p)` also sees `Dead`. Callback is comptime-known |
| escape/callback_context_valid | accepted | Rh Rs M C(set: `(*arg0).p := arg1`) A | B cr ds | accepted | |
| escape/stack_free_invalid | rejected | Rs R2 | B ds | rejected | `destroy(&local)`: stack region is not a heap child |
| escape/stack_free_valid | accepted | Rh | B cr ds | accepted | |
| escape/stack_invalid | rejected | Rs C(identity) Esc | B | rejected | Rejected in `local` at `ret` |
| escape/stack_valid | accepted | Rh C(owned: returns fresh) E | B cr ds | accepted | |
| transfer/double_free_invalid | rejected | Rh C(take) X R2 ID | B cr ds | rejected | Distinct `DebugAllocator(.{never_unmap, retain_metadata})` instance ID; same `impl` match |
| transfer/double_free_valid | accepted | Rh C X ID | B cr ds | accepted | |
| transfer/read_invalid | rejected | Rh C X I | B cr ds | rejected | |
| transfer/read_valid | accepted | Rh C X | B cr ds | accepted | |

### 6.3 Flags

The design reaches every expected verdict, but each conditional result below must be taken into account.

- **All 40 rest on trusted contracts.** Without trusted `print` and `DebugAllocator.deinit` contracts, every fixture would be `unproven(missing-effect)`. Their bodies contain stderr locking, atomics, and asm. Every `accepted` is "accepted under trusted B".
- **The allocator and container contracts cannot pass the body check** with a path-insensitive checker (§4.2). The `container/*` and `arena/*` pairs test the contract mechanism, not inference.
- **`disjoint/dynamic_index_unproven` depends on R4**, which goes beyond Zig semantics. O4 should assert the reason code, not just the verdict.
- **`cleanup/errdefer_valid` depends on exit-kind refinement.** It is the one place where the design is deliberately path-sensitive.
- **Gaps closed in the corpus.** Four pairs were added after this design: `copies/var_reload_*` (a `var` alias with a reload), `calls/runtime_pointer_*` (a truly runtime function pointer, `unproven` without a callback contract), `disjoint/overlap_*` (definite overlap, `rejected` under R4), and `arena/copy_deinit_*` (deinit through a by-value copy, `unproven`). O4 must reach these verdicts too.

## 7. Risks and open questions

- **Comptime-generated code.** Comptime execution leaves no AIR. Its runtime residue is interned constants (handled), plus generic and type-generic instances, which can be numerous. `std.fmt` alone instantiates many functions per `print`. The export covers every analyzed instance, so its size scales with instantiations. Mitigation: a contract-matched decl may be exported header-only (ID, decl, and no body) when its contract is trusted. Comptime-pruned branches are invisible to the body check, which is correct: the check runs per instance.
- **Function pointers.** Statically known pointers are resolved from interned operands. Runtime pointers are resolved through token sets of function values flowing through memory. Parameters with unknown function pointers, and vtables, need contracts keyed by vtable decl or function type, otherwise they are unproven. Open question: should a contract be allowed on a function *type* (callback protocol), not just a decl?
- **`@ptrCast`, `@intFromPtr`, `@ptrFromInt`.** `ptr_cast` keeps the token, which is safe for ownership but blind to type punning across fields. Integer round trips lose provenance and become unproven. `std` uses `@ptrFromInt` for zero-size sentinels (`Allocator.zig:320-323`). This is the main reason allocator contracts are trusted. Open: model comptime-known sentinel addresses as zero-size regions to recover body checks.
- **Threads.** Out of scope. The model assumes one thread. Atomics on pointer cells are unproven. Thread-spawn APIs have no contract and are therefore unproven.
- **Side-table cost.** About 16 bytes per AIR instruction (AIR itself is about 9 bytes per instruction plus `extra`), plus sparse maps. It lives only between Sema and serialization for one function. Serialization dominates: JSON for every std instance may exceed the AIR it describes by an order of magnitude. Measure in Milestone D, counted per analyzed instance. When export is off, the cost is one null check per hook. Byte identity is preserved only by not applying the patches (§0.5).
- **R4 strictness.** It will reject legitimate Zig aliasing, for example intrusive lists or two cursors writing one buffer. Measure the rejection rate on BPOZ (O5) before treating R4 as default. A non-strict mode would drop R4 and accept the dynamic-index case.
- **Identity canonicalization.** Anonymous types rendered by byte offset change when unrelated edits shift the file. Within one source snapshot this is acceptable, but cross-revision diffs of results will churn. Open: use the ZIR source hash of the container instead.
- **Incremental compilation.** Excluded for the spike. Re-analysis would need record replacement keyed by `AnalUnit`, plus deletion handling.
