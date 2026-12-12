# Ownership-checked Zig: O4 export and checker design

The owner approved the O4 design on 2026-12-01. The canonical exporter and checker passed the O4 and O5 qualification gates. Compiler citations refer to the pinned, unpatched Zig 0.17.1 source. Fixture paths are relative to `spike/ownership/fixtures/` on `spike/ownership`. [Qualification results](air/RESULTS.md)

## Owner decisions (2026-11-30)

1. **Byte identity.** The qualified compiler is the spike build entry point with no spike patch applied. A spike-patched compiler always has its own build ID, and with it its own caches and `identity.json`, even with export disabled. O4's "byte-identical" acceptance means exactly this.
2. **R4 is an opt-in strict mode.** The checker runs without R4 by default. Strict-mode fixture expectations include R4; default-mode expectations exclude R4 effects. Without it, alias overlap alone does not reject or make a result unproven; independent uncertainty still applies. O5 measures R4's rejection rate on `big-pile-of-zig` before any change to the default.
3. **Trusted contracts are accepted for the spike.** Every result lists the trusted contracts it relied on, and an `accepted` verdict means accepted under them. O4 must not report `accepted` without that list.

## 0. Corrections to the roadmap and the brief

The source disagrees with the current plan in six places. The rest of this design assumes these corrections.

1. **The export cannot happen purely "after `analyzeFuncBodyInner`".** That function owns the `Sema` and runs `defer sema.deinit()` (`src/Zcu/PerThread.zig:3335`). It moves only `air_instructions` and `air_extra` out (`:3544-3551`). Anything recorded on `Sema` has to be moved out in the same place, `:3542-3551`, and serialized in `analyzeFuncBody` after `:2301` and before the codegen task starts at `:2313-2326`.
2. **`src/Air/Liveness.zig` output cannot be reused.** Liveness runs only inside the codegen job, after legalization (`PerThread.zig:4531-4541`), which is after the export point. It also tracks only SSA operand deaths (`Liveness.zig:24-45`), not values stored in memory. The checker needs its own reachability over abstract memory. The checker computes SSA liveness from exported control flow and uses. Memory reachability is independent of SSA liveness.
3. **ZIR lives at `lib/std/zig/Zir.zig`.** There is no `src/Zir.zig`.
4. **The "indirect call" fixtures do not make runtime-indirect calls in AIR.** `const f: *const fn ... = &take` is comptime-known. `analyzeCall` dereferences comptime-known function pointers (`Sema.zig:6687-6703`), and the AIR `call` operand is an interned pointer to `take`'s `Nav`. The callee is therefore known statically. The same holds for both `escape/callback_context_*` fixtures. The later `calls/runtime_pointer_*` fixtures exercise truly runtime-indirect calls as well.
5. **"Disabling the export leaves the compiler byte-identical" can only mean "spike patches not applied".** The release provenance patch in the repository’s top-level `patches/` embeds `build_id` in the binary (`src/owned.zig`, `owned.build_id`). `docs/provenance.md` defines that ID over the ordered patch digests, so any spike-patched build has a different ID and different bytes. The spike build entry point with export disabled must build the qualified compiler unchanged. A patched compiler must also carry a distinct build ID, so its caches and `identity.json` never claim to be the qualified compiler.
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

  A call context `ctx` is the call-site chain, depth-bounded (§5.5). It makes region names finite: a region allocated inside a loop is a summary region with a recency split (§5.2).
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

The checker explores every feasible AIR CFG path it can establish. It tracks supported constants, predicates and exit kinds as described in §5.2. Unknown conditions retain all possible arms.

- **`accepted`**: every reachable instruction is supported, and every reachable call has an interpreted body or an applicable contract. No budget was exhausted, and no rule fired on any path. This means "accepted under the stated model and the listed contracts". It is not a soundness proof.
- **`rejected`**: some rule fires on at least one CFG path, using only known facts. In the AIR checker, `MaybeDead` at a use remains unproven after a forced join because the alias and invalidation can come from different alternatives. The diagnostic gives the token's origin (borrow), the invalidating operation, and the use, each with a Zig source location.
- **`unproven`**: some check depends on unknown provenance or a possible-only overlap; or some reachable call has a missing effect; or some instruction is unsupported; or a budget ran out. Each case carries a reason code and a location. **Unknown is never accepted.**

The checked set is the root module's function instances (option: all). Library instances are interpreted in caller state or covered by applicable contracts. A fixture's verdict is `rejected` if any checked function is rejected, otherwise `unproven` if any is unproven, otherwise `accepted`.

### 1.4 Constness: `getPtr(self: *const Self) ?*V`

The parameter is a token on the map's place with path `[]`. Loading a pointer field through it, for example `(*self).value` or a node's value slot, returns **the token that was stored in that field**. Its region is the map's backing slot or the value's heap region, not the map. Nothing in the result is marked shared because `self` was const.

Its summary is `returns contents(*arg0 .value)`, or for the btree, `returns child-of slot(*arg0, nodes)`. Writes through the result are allowed (R1 only). Invalidation comes from operations whose summaries or contracts invalidate the slot, such as insert and remove. Constness plays no part.

- `constness/mutable_value_valid` writes through `map.getPtr()` and is accepted.
- `constness/mutable_value_invalid` uses the same token after `a.destroy(p)` and is rejected by R1.

### 1.5 Why `disjoint/fields_valid` is accepted

`l = &value.left` and `r = &value.right` are sibling tokens on paths `[.field(0)]` and `[.field(1)]` of the same stack region. A write through `l` suspends only overlapping tokens, and the paths diverge at different field indices, so `r` is never suspended (and vice versa).

In `dynamic_index_unproven`, both addresses have `[.elem(?)]` paths. Under R4 the write through `l` can overlap and suspend `r`, so strict checking reports `possible-overlap`. Both modes report `unknown-provenance` for the independent uncertainty in the indexed load.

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

### 2.3 Export boundary

O4 adds a small opt-in exporter at the Sema boundary before AIR legalization. Sema must move any collected facts out with AIR before `sema.deinit()`. The exporter serializes the analyzed function before code generation. The existing compiler paths cited above identify candidate hooks, not a claim that the patch is already implemented.

Record facts against the actual AIR instruction index when each instruction is created, including direct appends and insertions. Represent an unavailable fact explicitly; do not infer an instruction's location or frame from a later instruction and do not fill missing entries with tail padding. Record source file and spans, call site, inline frame and cleanup context even under `-fstrip`. Preserve inline callee identity and argument mapping before Sema splices blocks. Validate stripped inline context before relying on it for diagnostics.

The export traverses reachable bodies from the main block and excludes orphaned instructions. Collect records independently of thread scheduling and sort them by stable instance identity. Conflicting records for one identity are an error. Incremental compilation with export is unsupported and fails explicitly. Export-disabled builds with the spike patch retain the spike build identity; the unpatched entry point builds the qualified compiler byte for byte.

## 3. Export format

### 3.1 Container

The proposed format is versioned UTF-8 JSON Lines with a header, function records ordered by stable identity, and a completion footer. The version 4 reader requires `compiler_build_id` and `inputs_sha256` as lowercase SHA-256 hex digests, plus `target`, `optimize`, and a Boolean `strip`. The input digest covers the source snapshot, module configuration and other export-affecting inputs. Each function record contains its stable identity, declaration, types, structured operands, actual instruction indices, reachable nested bodies, and source, inline and cleanup facts. Missing facts are explicit. The footer contains the record count and a digest over the preceding canonical records. A missing or invalid footer, duplicate conflicting identity, malformed reference, unsupported schema, or incomplete export fails closed. Partial output never produces a verdict. The reader accepts explicit origins for compiler-generated error-trace bookkeeping and rejects unexpected fields, including diagnostic names and raw compiler indices. It rejects an instruction with fewer operands than its tag's AIR data defines; one unsupported operand stands for all of them.

Source spans carry one-based file coordinates. The optional source context contains an `inline_calls` list of call-site spans ordered from innermost to outermost and a Boolean `cleanup` marker. The control-flow graph records which exits execute a cleanup.

Operands carry instruction references, types, function instances, or typed values. Version 4 carries aggregate elements in order and identifies undefined elements explicitly. Aggregate expansion emits an unsupported operand when it reaches the node or nesting budget. An address of a file-scope declaration uses the same stable declaration key as a function. The checker can establish the address's lifetime and must establish the pointee's contents separately. The checker normalizes these operands directly into the existing Python interpreter. Every analyzed instance contributes a record regardless of the contract set.

Version 6 identifies direct calls to external function declarations by linkage symbol, optional library, function signature and SHA-256 of the declaration's source bytes. Moving the declaration preserves its digest. An unbound external callee is unproven and its symbol appears in the unresolved-call report. A function pointer cast to a different signature has an unsupported call target, including when its original declaration has an analyzed body.

Version 7 adds a `binding` field to each identified function record. For a named definition, it contains the compiler's qualified declaration name, the instance's function signature, and the SHA-256 of the source bytes from the first token of the declaration through its closing brace. Specializations of a generic definition share the declaration digest and can have different signatures. Moving the definition within its file preserves the digest. A different importing program can reach the same binding through a different module name and import alias. Editing its body changes it. When the compiler cannot associate the function with a source definition or encode its name or signature as UTF-8, the field is null. The checker can still interpret the exported body. A binding identifies a definition for comparison with a separately declared contract.

Version 8 records the integer and enum labels of each `switch_br` in arm order. A single number is a case item and a pair is an inclusive range. A trailing arm without labels is the default. The checker selects an arm when it knows the operand's integer value and every label. Missing label facts or an unknown operand retain all alternatives. For a bitcast between integers or enum backing types of equal width and signedness, the exporter records that integer representation when the destination accepts every bit pattern. This lets the checker follow a known value through a nonexhaustive enum without assuming that a checked cast to an exhaustive enum succeeds.

Version 9 identifies immutable, zero-offset struct literals whose fields are function pointers. Each field names its exported function instance and preserves its pointer type in declaration order. The compiler verifies the pointed-to declaration against the field signature before emitting the table. An unavailable body, incompatible signature or unsupported field leaves the operand unresolved. The reader validates the target references against the completed stream.

Version 14 adds `alignment_bytes` to each `alloc`. The value is the power-of-two alignment guaranteed for the stack slot on the export target.

Version 15 records the pointer, expected value and replacement value for `cmpxchg_strong` and `cmpxchg_weak`, in that order. The `atomic_order` object carries the Zig `success` and `failure` orders. A successful operation returns null and writes the replacement. A failed operation returns the observed value and preserves the cell. Weak compare-exchange permits a spurious failure when the values match.

Version 16 can include a `declaration` on an immutable function table, including a table referenced by an aggregate initializer. Its value identifies the global by module, file and declaration offset. Each slot binds a function body at its declared signature. A mutable global still exports its storage address.

Version 17 records both operands of `set_union_tag`. For a known tag, `union_field` gives the declaration index and payload type. A dynamic tag has a null field binding. Each `agg_field_val` carries the numeric `union_member` for its projected tagged union field when representable. An ordinary structure projection carries null. A grouped switch capture may select a different field with the same payload type. Both numeric tags must belong to the selected case.

#### Version 18 operands

Version 18 writes the operands of every AIR instruction. The exporter switches exhaustively over `Air.Inst.Tag`, so a compiler that adds a tag does not build until the exporter describes it. Operands follow the order of the AIR printer. A field index that the printer writes before an operand is a `u32` constant, as for `agg_field_val`; `union_init` therefore carries the field index and then the payload. The other immediates are not operands: atomic orders, the read-modify-write operator, prefetch options, shuffle masks, assembly text and constraints, and the dimension of a GPU work-item builtin. An atomic read-modify-write on a pointer cell can only exchange, so its two operands determine its pointer effect. `runtime_nav_ptr` carries the address of its declaration. `loop_switch_br` carries its operand, arms and `switch_cases` in the form of `switch_br`. `switch_dispatch` carries its loop reference and operand in the form of `br`. `cmp_vector_optimized` and `reduce_optimized` carry `vector_operation`. A tag without operands, such as `breakpoint` or `frame_addr`, has an empty list.

Version 18 also describes the constants that Sema interns for runtime operands. Earlier forms keep their emission rules, and the new forms appear only where version 17 wrote an unsupported operand. Each form carries its Zig type.

- `optional` is the payload of a non-null optional.
- `float` is the IEEE bit pattern in lowercase hex, four digits per 16 bits.
- `integer` is a decimal string for an integer or enum tag outside the 64-bit range of `constant`. A string keeps reader integer limits out of parsing. CPython, for example, refuses to convert decimal text longer than 4300 digits, and Zig integers reach 65535 bits.
- `bytes` is the element count of byte-array storage, including its sentinel. Its contents are not exported.
- `union` is the tag and payload of a union value whose payload is not void. An extern or packed union value has a null tag.
- `bitpack` is the backing integer of a packed struct or packed union value.
- `pointer` is a constant address: a base and a byte offset. The base is a declaration key, an anonymous constant value, a comptime field value, a fixed integer address, or a field, element, error union payload or optional payload of another constant pointer.
- `slice` is a constant pointer and a length. It describes every constant slice that is neither a `byte_slice` nor an `empty_mutable_slice`.

Values behind pointers expand under the existing node and nesting budgets. Some operands stay unsupported, each with a named kind. `aggregate expansion limit` and `aggregate nesting limit` mark a value beyond the budget, such as a lookup table of more than 1024 elements. `static address declaration` marks a global that has no stable source key, such as the test runner's `builtin.test_functions`. `comptime allocation address` marks a pointer into comptime-only storage. `interned` followed by an InternPool key name, such as `interned func`, marks a value that has no runtime representation. `callee address` marks a constant callee pointer that is not a function declaration. The callee kinds of earlier versions keep their meanings.

The reference checker treats the new constant forms as unsupported operands until it has transfer rules for them, with one exception: a `pointer` whose base is a nonzero fixed integer address, such as the aligned address `mem.Allocator.allocBytesAligned` returns for a zero-byte request, is a value that names no object. A load or store through it is `unproven(unknown-provenance)`, `ptr_add` of a known zero offset keeps it, and a `slice` of it is the empty slice when its length is a known zero and poisoned otherwise. The operands of a tag that has a transfer rule reach that rule. A structured `loop_switch_br` remains `unsupported:loop_switch_br` because the loop rule walks only its first arm.

### 3.2 Stable identities

An instance ID is the lowercase SHA-256 digest of a versioned encoding of the module, source declaration and complete function specialization, including function type and coercion. An unnamed constant pointer carries its original pointer type, the pointed-to value, its current pointer type and byte offset. Literal enum names are length-prefixed. Byte arrays and repeated aggregate elements use the canonical forms from the pinned InternPool. A declaration key uses a root, std or dependency import-alias path, a module-relative file, and a lexical declaration path or a byte offset within the source snapshot. Examples are `std:mem/Allocator.zig::create` and `dep/outer/inner:lib.zig::@377`. Module identity and declaration paths must not depend on raw InternPool indices, thread IDs, scheduling, generated counters or unstable printed names. An anonymous declaration may use its source location within the pinned source snapshot.

Specialization values are encoded recursively with explicit type and variant tags, lengths and deterministic field ordering. Encode every semantically relevant value, including aggregate contents, named and anonymous types, generic arguments, pointer base and offset or projection path, pointer type, and slice bounds. Encode referenced declarations and instances using their stable identities. Recursive values use deterministic back-references rather than allocation order. When a specialization value cannot be encoded, version 5 emits one `unsupported_identity` record for that instance with its declaration, source file and digest. Such a record has no callable ID. Equal records preserve the number of unidentified instances of the declaration. Selecting one as a root gives `unproven(unsupported:instance-identity)`. A call whose target has no exported ID carries an unsupported operand and makes its reachable caller unproven. Other functions retain their bodies and IDs. Diagnose identity collisions or distinct records with the same identity. Informational fully qualified names may appear in a separate diagnostic attachment.

The input digest includes source paths observable through `@src`. To compare canonical exports across fresh caches, keep every input file at the same path, including generated module sources. Moving a generated source can change instance IDs even when all definition bindings stay equal.

For a mixed Zig/C compilation, the exporter hashes each C object produced by the compiler in input order and includes those hashes in the input digest. Calls into C still require external declaration contracts.

In a test build the module under test owns the `root` namespace and its dependencies use their import paths from that module. The test harness owns the separate `test_runner` namespace. An import reachable only from the harness uses its alias path there, such as `test_runner/ubsan_rt`. A module reachable from both graphs keeps its path from the module under test.

A direct call refers to the body Zig analyzed. Sema queues the original body when a call coerces a function to a compatible signature. A function passed as a comptime argument retains its coerced signature in the caller's specialization identity.

### 3.3 Source diagnostics

A diagnostic identifies the original borrow, invalidating operation and use with source files and spans. It retains inline call and cleanup context, including when debug information is stripped. Source context is export data, not a dependency on `dbg_stmt` or `dbg_inline_block` surviving in AIR.

## 4. Sidecar contracts

### 4.1 Reviewed implementations

O4 reuses the existing Python contract implementations. A versioned binding identifies the reviewed implementation, its stable declaration and applicable instance or source scope. The scope includes relevant specialization values, the declaration digest and the pinned source identity. A name or mangled-name match alone cannot authorize a contract. An out-of-scope or ambiguous binding is unproven. A general contract DSL is deferred.

A contract describes reads, writes, invalidations, returns, allocation and deallocation requirements for each supported exit. It specifies whether an effect models implementation lifetime or a declared API restriction. A contract can be trusted when its implementation and scope have been reviewed, and the result reports that trust and its reason. The trusted dependency set is transitive through visible calls and other contracts.

### 4.2 Body checking and trust

A checked contract must cover all body effects and requirements for each exit, including return provenance and stores. Verification that encounters unsupported operations or unknown effects is `unproven`, not a demonstrated contradiction. A demonstrated effect outside the contract is a contradiction and the binding cannot be used to accept a caller. Report the body-check outcome separately from a reviewed trust decision. Trust may cover an unsupported verification boundary, but cannot turn a known contradictory effect into an accepted result.

An unknown callback is unproven unless an explicit, identified and applicable callback protocol covers its effects. A function type or an unrecognized vtable alone does not establish such a protocol.

### 4.3 Container contracts and teardown (O3c)

The textual checker matches container operations by mangled name. Each contract states whether it models implementation lifetime effects or a declared API restriction:

- `array_list.Aligned(T).{ensureUnusedCapacity,ensureTotalCapacity,ensureTotalCapacityPrecise,append,addOne}` model growth: the old `items` storage is freed through the allocator (and therefore dies, with its element tokens), a fresh storage region takes its place, existing element cells move to it, and the appended element is written to the unknown-element cell. The allocator handle is required; a missing handle is `unproven(allocator-handle)`. `on error` leaves the list unchanged.
- `array_list.Aligned(T).{appendAssumeCapacity,addOneAssumeCapacity}` are a declared API restriction: capacity is asserted, not grown, so no storage moves.
- `array_list.Aligned(T).pop` reads the last element cell; `allocatedSlice` reads the storage; `deinit` frees the storage through the allocator once. The structured checker has no `deinit` contract for `array_list.Aligned(u8,null)`; it interprets that body (§4.5, std.ArrayList from its bodies).
- `swiss.map.Custom(hash_map.StringContext,[]const u8,V).put` is a declared borrowing restriction: it retains a borrowed key descriptor, and table growth frees only table storage, never key payloads. `get` reads the key bytes and stored keys, with no lifetime effect. `deinit` frees table storage without reading or freeing key bytes. A failed `put` leaves the map's contents unchanged. `hash_map.StringContext.{hash,eql}` read their byte arguments. The textual names map to the `key-table-get`, `key-table-put` and `key-table-deinit` effects that the structured contracts use (§4.4).
- A collection-teardown summary applies only after proving the sequence, initialized range, index progression, destructor, early exits and distinct allocation bases. Otherwise interpret the loop normally or report `unproven(collection-teardown)`.

These contracts are trusted boundaries for the same reason as the allocator and print contracts: their bodies contain remap, vtable, or runtime-zero-size branches the textual model does not follow. A client that stores an owned token into a container and then drops the container must rely on the container's contract, and every accepted result lists it.

### 4.4 Fact and verdict identity

Each structured contract is data in `spike/ownership/contracts/*.json`. A file holds one kind of entry: `contracts`, `name_contracts`, `interfaces` or `span_anchors`. Span anchors pin library files for reporting only (§4.6). `declared_contracts.py` loads every file and rejects an unknown field, effect, capability or shape, a repeated signature, an entry with both or neither of `signatures` and `every_instance`, and two contracts that bind the same instance. A contract binds a callee instance by the identity the export gives it: the declaration's module and file, the file's source SHA-256, the qualified name and declaration SHA-256 from the version 7 binding, and the export target, together with one listed signature or, for an `every_instance` entry, any instantiation of the generic declaration. The call's result type must equal the signature's result, and the body's runtime parameter types must equal the signature's parameters, less the zero-bit empty tuple. The declaration's byte offset takes no part. The declaration digest covers only the text of that one function. Its body can call helpers elsewhere in the file, so the file digest is required as well. Any edit to the file, including one above the declaration, therefore drops the contract, and the checker interprets the body. Only the pointer barrier omits the file digest, because the engine checks its whole call-free body. An instance without a binding, or with an unsupported identity, binds nothing.

Optional fields narrow a contract. `capability` names a corpus capability the run must grant: `reviewed_fixtures` or `intern_pool`. `callers` lists the calling declarations, each with its file digest. `call` fixes the call tag and origin. `shape` names a body check the engine runs; the pointer barrier is the only one. `export_gap` (only `true`) binds the contract only to an instance whose body, or the body of an instance it reaches through direct calls, holds an operand the export marks unsupported. The search stops at a call that binds a contract, because the checker never reads that body. An instance the export expresses completely is interpreted from its body. Only `alignment-units` and `allocate-slice` take it, because they exist only for operands that exports before version 18 omit. Each effect admits a fixed set of these conditions, and the loader rejects any other combination, so an intern contract cannot lose its callers. The eight SQLite wrapper contracts take no capability, callers, call site or shape. Each is pinned to its declaration digest and to the digest of the whole `dep/sqlite` `root.zig`, so it binds by declaration identity alone, in every corpus, and the loader rejects a SQLite entry that carries a capability. A structured corpus run still checks that a client's `sqlite` module is the file in the pinned BPOZ checkout. Name patterns are a separate table for the textual checker: they must be distinct, and only the SQLite effects there take the textual checker's `sqlite` capability. Each result reports the callee's declaration key as the contract identity. The checker maps each effect name to one effect implementation. The textual checker's name patterns are in `textual-air.json`. The contract-set digest covers `contracts.py`, `declared_contracts.py` and every contract file.

**Key-table contracts.** The three `stdx` Swiss map contracts in `stdx-swiss.json`, `get`, `put` and `deinit` of `swiss.map.Custom(hash_map.StringContext,[]const u8,u32)`, also bind by declaration identity alone: no capability, callers, call site or shape, and the loader rejects either. Delegated decision 14 lets `stdx.swiss` keep a declared contract through O7, but not one that is sound only for one caller, so each effect holds for every caller of that instance or makes the call unproven. The engine knows the effects only by generic names. `key-table-get`, `key-table-put` and `key-table-deinit` describe a table whose storage the receiver owns, which retains borrowed byte-slice keys and compares them by content. The data file names the library and carries its bucket policy.

What the library does, from `libs/stdx/src/swiss/map.zig` at BPOZ `391776f`:

- `get` probes: it reads the receiver's fields, the control bytes and the keys stored in buckets whose tag matches, and `StringContext.hash` and `eql` read the query bytes and those keys' bytes. It writes nothing.
- `put` is `getOrPut` followed by a value store. It probes like `get`. On a hit it stores only the value and keeps the first key slice. On a miss into a table at capacity, `grow` and `resize` allocate three new arrays through the allocator argument, re-probe every live key (reading its bytes to hash it), copy keys and values, and free the three old arrays. The key slice is stored, not copied, so the caller's bytes stay borrowed by the map. If an allocation fails, `resize`'s `errdefer`s free the new arrays and the map is unchanged.
- `deinit` frees the three arrays and sets the receiver to `undefined`. It reads no key.
- Values are `u32` and carry no pointer.

What the effects do:

- `key-table-get` uses the receiver, the query and every retained key, which over-approximates the keys whose tag matches. It returns a known id only when byte comparison against every retained key decides the lookup, and an unknown `?u32` otherwise.
- `key-table-put` uses the receiver, the allocator, the key and every retained key, because any insertion may rehash. It gives each receiver one table region owned by the allocator's context and adds the key's tokens to the retained set. It stores an opaque stamp naming the table into the receiver cell. One region stands for all three arrays and all their generations. None of the three calls returns a pointer into the table and the stamp is opaque, so no caller can hold an address that growth invalidates.
- `key-table-deinit` frees the table region through the allocator, leaves the retained keys alone and makes the receiver cell partially initialized.

Each requirement below makes a call that the effect does not model unproven, with its reason code:

- `key-table-receiver`: the receiver is exactly one definite token in a frame region, not a summary, reached through field projections only, and no forced merge is pending. A heap, global or parameter receiver, an array element, or an ambiguous pointer is outside what a summary keyed by the receiver cell can track.
- `key-table-initialization`: the first call on a receiver needs the cell to hold the empty map: three zero-length slices and zero `bucket_count` and `used`, as `.init`, `.empty` and `initContext` produce.
- `key-table-storage`: every later call needs the receiver cell to still hold this receiver's stamp, and the table to be live. Any store into the receiver cell replaces the stamp: a copy, an assignment of `.init`, or a field write by an interpreted method such as `remove`. A free of the table invalidates it. A copy of the map in another cell has no summary and does not hold the empty map, so it stops here too.
- `key-table-allocator`: `put` and `deinit` need an allocator value with a known provider that is live, is the provider and sole owner of the table, and was constructed by the checker from a declared implementation (§4.5). A user-written allocator, an allocator parameter, or a different allocator at `deinit` is unproven, because the effect does not interpret allocator callbacks that run inside `put` or `deinit`.
- `key-table-key-provenance`: the key is a definite slice with provenance or a definite empty slice.
- `key-table-insertion`: an insertion whose key cannot be decided against the retained keys, because of unknown or changed bytes or several possible key regions, drops the per-key facts. Later lookups then return an unknown id, and the bucket count is no longer tracked.

`put` fails only when it allocates, and its error exit is the pre-call state. The success-only exit applies when the key is a known hit, or when the tracked table has spare capacity under the contract's `table_policy`. The policy gives the initial bucket count, the load fraction and the growth factor: 8, 7/8 and 2 for this map. Only `key-table-put` takes a policy. Without one, every insertion may fail. A write to the receiver cell or the table storage discards the tracked bucket count and entries.

The intern clients still trust the three declarations (`@14353`, `@15024` and `@18688`). An edit to `swiss/map.zig` drops the contracts, and the bodies are then interpreted.

The panic and print contracts are boundaries. They take no capability, callers, call site or shape, so they bind in every corpus, and the loader rejects either one with any of these fields. `panic` binds `debug.defaultPanic` at its one signature and `debug.panicExtra` at every instantiation. Each safety-check wrapper of `debug.FullPanic(debug.defaultPanic)` calls one of the two, as do `debug.panic` and the UBSan runtime handlers. The checker therefore interprets the wrappers from their own bodies and never interprets the crash handler, stderr lock, stack trace writer or formatter below the boundary. `print` binds `debug.print` at every instantiation, whatever its argument tuple. Both effects use every argument, every value reachable through tuple fields, and every pointer that the caller's memory records one level below a tuple pointer. Memory further down is not read, and neither effect writes it. A dangling message or argument is an R1 finding, and a byte slice with a known length and no provenance is `unproven(argument-provenance)`. Print returns with nothing retained, freed or stored into caller-visible memory. Panic ends the path.

Compiler fact identity depends on the compiler, source and export inputs, never the contract set. Contracts neither alter the exported bodies nor prune compiler facts. A verdict identity hashes the complete export, checker implementation, contract implementation and applicable scope, mode, budgets and roots. Any change to these inputs invalidates a reused verdict. Export and verdict identities are separate.

### 4.5 Allocator interface

One allocation boundary serves every allocator: the four function-pointer fields of `mem.Allocator.VTable`. `contracts/allocator-interface.json` declares it once as an interface contract. The entry pins the declaration of `mem.Allocator.VTable` in `std:mem/Allocator.zig` by declaration and file SHA-256, names the target, the handle type `mem.Allocator`, and lists `alloc`, `resize`, `remap` and `free` in field order with their signatures and effects. It also lists the declared implementations. The loader rejects a missing or extra key, an unpinned file, a field list that is not exactly these four effects in this order, and two interfaces for one declaration.

**Binding.** A call binds the interface when its callee is a load through a field pointer whose base has type `*const mem.Allocator.VTable`, the field index and function pointer type equal a declared field, every exported instance of `std:mem/Allocator.zig` carries the pinned file digest, and the calling instance has the declared target. Whether the call applies the interface or enters the implementation's body depends on the table, as described under provider identity and trust. Every typed wrapper in `std/mem/Allocator.zig` that has no contract is interpreted from its body, so its `rawAlloc`, `rawResize`, `rawRemap` and `rawFree` calls reach the interface.

**Exits.** Each field's arguments follow the vtable signature: the context pointer, then the memory, alignment, length and return address.

- `alloc` has two exits. On success a fresh heap byte region is owned by the context's regions, records the requested length and provider, and the result points to it with the requested alignment. On failure the result is null and the state is unchanged.
- `resize` requires a live allocation of this provider whose recorded length equals the slice length. The `true` exit records the new length; the `false` exit changes nothing. When the new length may be shorter and a pointer into the old tail is still held, the result is `unproven(allocation-tail)`.
- `remap` has three exits: in place, with the new length recorded as for `resize`; moved, where the old region dies at the call, its known contents move to a fresh region, and the result points to that region; and null, which changes nothing.
- `free` kills a live allocation of this provider at the call.

Every field may also change the implementation's own state, so each call forgets the integer and boolean values stored in memory reachable from the context pointer, including any backing allocator's context.

The findings come from the existing transfer functions, so their rules and spans do not change. A later use of a region that died at `free` or at a moved `remap` is R1 through the same `use` check as any dead region, with the call as the invalidation. `free` runs the shared free check, so freeing a dead region (a double free), a stack or global region, or an allocation owned by another context is R2. The interface creates no stack lifetimes, so it adds no R3 case. A location inside an instance of the interface's file reports the call that entered that file, so a wrapper interpreted from its body reports the same span as the wrapper contract it replaces. Ordered-effect and parameter-return summaries replay their recorded locations through the same rule.

**Byte extents.** `alloc` records the length argument when it is a positive constant or the symbolic length of a live byte-count region (for example a length read from a slice the caller holds). An unknown length is `unproven(allocation-length)` and records nothing. `free`, `resize` and `remap` compare the slice's length with the recorded one: the same constant, or the same symbolic length of the same live byte-count region. Anything else, including a summarized region or a missing record, is `unproven(free-extent)` and leaves the allocation live.

**Provider identity and trust.** A provider is the allocator value: the regions of the context pointer, together with the function table. A function table that comes from a named global is defined by that global's declaration. An anonymous table, such as the one `DebugAllocator.allocator` returns, is defined by the unique exported instance whose body contains it.

Implementation trust is declared, never inferred. The interface entry's `implementations` list pins each trusted table-defining declaration by source, qualified name, declaration SHA-256, file SHA-256 and target, with a context rule and a reason. The loader rejects an empty list, an entry without a file pin, an unknown context rule, an entry declared twice, and an entry whose declaration is the interface itself. The list holds three entries:

- `DebugAllocator.allocator` with the default configuration, and with `never_unmap` and `retain_metadata` set, which `transfer/double_free_invalid` and `transfer/double_free_valid` use. Their context rule is `reviewed-backing`.
- `ArenaAllocator.allocator`, which `arena/copy_deinit_valid`, `arena/deinit_invalid`, `arena/deinit_valid`, `arena/reset_invalid` and `arena/reset_valid` allocate through. Its context rule is `any`, because the `arena-handle` contract already tracks which arena owns each allocation.

A call through a `VTable` field applies the interface without interpreting the implementation in exactly two cases:

- The table's defining declaration is a declared implementation for the calling target. The result lists that declaration with the interface identity. Under `reviewed-backing` the context must be a `DebugAllocator` that was initialized from the reviewed page-allocator table; any other context is `unproven(allocator-backing)`. `DebugAllocator` forwards to its backing allocator, so trusting its declaration covers the backing only when the backing is the reviewed one.
- The vtable is unknown because the context and table are the fields of a root parameter of type `mem.Allocator`. The provider is the parameter, nothing implementation-specific is trusted, and the result carries the `allocator-interface` requirement on that parameter.

A known table whose definer is not declared, such as a user-written allocator or a declared definer whose digest has changed, gets no trust entry. The call is dispatched into the implementation's body through the existing function-table and callback path, as for any other function table, and is proven or unproven for the reasons that body gives. The callback allocators in `regressions/allocator_provider.zig` are proven this way. A table with no unique defining instance is never trusted.

A backing that writes through its own context leaves no stale known value at an interface call, because the call forgets the scalars reachable from the context. The trust in a declared implementation covers the assumption that it frees and invalidates nothing outside its own allocations. Freeing through the wrong allocator still rejects, because ownership compares the context regions: an allocation from one context freed through another is the R2 owner mismatch. A matching context with another table is `unproven(unproven-allocation-provider)`, because the provider also compares the table.

**Arenas and DebugAllocator.** `ArenaAllocator.init`, `deinit` and `reset`, and `DebugAllocator.deinit`, stay boundary contracts: `init` creates the arena's identity, and the other three free every allocation of their provider at once, which no single vtable call describes. Both `DebugAllocator.deinit` contracts, for the default configuration and for `never_unmap` with `retain_metadata`, bind by identity alone. Each needs a receiver initialized from the reviewed page-allocator backing, and any other receiver is `unproven(allocator-backing)`. The second contract used to need the `reviewed_fixtures` capability only because it was first reviewed for the two transfer fixtures. Its `deinit` differs from the default only in `freeRetainedMetadata`, which returns to the backing the large allocations that the program already freed and `never_unmap` kept mapped. Neither configuration reads a live allocation or frees a leaked one. The effect is the same declared API restriction for both: every allocation that the receiver owns dies at the call, which over-approximates what the implementation invalidates. The retained configuration's `allocator` handle is built without a capability as well, on the same terms as its declared implementation. `DebugAllocator.allocator` is interpreted from its body and returns its context and table, which the interface then identifies as a declared implementation. `ArenaAllocator.allocator` stays an `arena-handle` contract. Its body copies the arena's address into the handle it returns, and the checker cannot then prove that a later `deinit` or `reset` receives the arena that produced the allocations, so every arena case would become `unproven(arena-origin)`. The contract returns the arena marker together with the context and the table that the exported `allocator` instance returns, so allocations through the interface are owned by the arena handle and die at its `deinit` or `reset`. Passing that handle to an interpreted call keeps the arena origin. A `memset` keeps it unless the destination may be the arena's slot, and a `memcpy` or `memmove` keeps it unless the destination or source may be.

**Remaining wrapper contracts.** `mem.Allocator.create` and `destroy` have no contract and are interpreted from their bodies. `destroy` computes its alignment with `mem.Alignment.fromByteUnits`. A version 18 export carries the operand of its `ctz`, which folds to the trailing-zero count of a known integer, so the function is interpreted. Exports before version 18 omit that operand, and there the `export_gap` contract `alignment-units` binds instead: it returns the base-two logarithm of a known power-of-two byte count and an unknown value otherwise.

`mem.Allocator.free` has no contract either. Its body absorbs a sentinel into the slice, views the slice as bytes (multiplying the length by the element size for any other child), returns early when the byte length is zero, writes `undefined` over the bytes, and calls the interface's `free` with the byte slice. The interface then compares the byte length with the allocation's record, so a sentinel slice or a slice of another element type or length is `unproven(free-extent)` and leaves the allocation live. Freeing a dead allocation is R1 at the `memset` and R2 at the interface call. An interface `free` of a live allocation that has no recorded provider is `unproven(unproven-allocation-provider)`.

`mem.Allocator.alloc` keeps the `export_gap` contract `allocate-slice`. Its body computes the byte count with `math.mul`, and exports before version 18 omit the operands of the `@mulWithOverflow` builtin, so the contract binds there and nowhere else. On a version 18 export the body is interpreted with the relational byte counts below. Its zero-length branch is a separate success exit: a zero request returns an integer address (§3.1) and allocates nothing. The zero-instance rule of §5.2 merges that exit into the allocating one, so `sqlite_dupe_valid`'s `Row.dupe`, which copies a text and a blob column, keeps three alternatives instead of five at its join. Where it binds, it takes the element type from the call, extent `many` for `u8` and `many:T` otherwise. It records the allocation's length in bytes, which is what the interpreted `free` passes to the interface: the element count times the size of an integer child type, or a symbolic `u8` count. For any other child it records no length, and a later `free` is `unproven(free-extent)`.

**Relational byte counts.** A symbolic byte count, such as the length of a SQLite column (see byte extents above), is a value, not a number, so the `free` body needs four rules to carry it through its arithmetic and its zero test. Each holds for every program:

- `n + 0`, `0 + n`, `n - 0`, `n * 1` and `1 * n` in `usize`, in every checked, wrapping, saturating and overflow-builtin form, are `n`; the overflow builtins also report no overflow.
- An unsigned 64-bit integer cast of a `usize` or `u64` count is the same count, and `slice` with a count as its length gives a slice of that length.
- `n == 0` and `n != 0` between a count and the constant zero give a count test instead of an unknown boolean. Liveness may drop the count before the branch, so the test carries it.
- A branch on a count test splits the state. In the arm where the count is zero, every value, stored value, caller frame and allocation record that names the count takes the number zero, and a length that names it becomes the empty length. The other arm keeps the symbol.

The zero arm of `free` returns without calling the interface, as the program does, so the allocation stays live there and dies in the other arm. The contract it replaces marked one state's allocation as possibly dead instead.

**Teardown loops through the interface.** The collection-teardown summary (§4.3) refuses a loop whose body frees through the allocator interface. A call counts when it is an interface `free` or `remap`, or when its callee binds no contract and its body, or a body reached through direct calls that bind no contract, makes such a call. The refusal no longer depends on any wrapper contract, so it holds whichever wrappers are interpreted.

**std.ArrayList from its bodies.** `array_list.Aligned(u8,null).deinit` has no contract. Its body calls `SafetyLock.assertUnlocked`, rebuilds `items.ptr[0..capacity]` in `allocatedSlice`, and passes that slice to the interpreted `free`, which requires the allocation's recorded byte length to equal `capacity`. A locked list panics in `assertUnlocked` and frees nothing. A wrong length is `unproven(free-extent)`, an interior pointer `unproven(free-base)`, and a stale or foreign allocation R2, through the shared free check. Three rules about AIR, which hold for every program, make this path exact:

- A structured `memcpy`, `memmove` or `memset` takes its length from the destination. When that destination is a definite slice of length zero, the instruction reads and writes nothing.
- `slice_ptr` of a definite empty slice that has no address gives a poisoned empty-slice pointer. It is `unproven(unknown-provenance)` where it is used, as before, but no longer where it is only formed.
- `ptr_add` or `ptr_sub` of a definite zero offset keeps the pointer's place, so `allocatedSlice` of any element type frees the allocation's base.

The other seven ArrayList contracts stay: `Aligned(u8,null).append` and the six intern-pool contracts on `Aligned([]const u8,null)` and `Aligned(intern.Pool.Chunk,null)`. Interpreting them needs, in this order:

1. Version 18 operands. Growth computes its capacity with `+|` (`add_sat` in each `growCapacity` instance), `ensureUnusedCapacity` adds with `@addWithOverflow` (`add_with_overflow` in `array_list.addOrOom`), the byte count goes through `math.mul` (`mul_with_overflow`, four instances), and `mem.Allocator.remap` divides its byte length with `rem` and `div_exact` (two each). `mem.Allocator.allocBytesAligned` returns a constant address for a zero-byte request. Version 17 exports every one of these operands as unsupported.
2. A relational allocation length. A diagnostic replay that supplies those operands still ends the fixture lists `unproven(allocation-length)` and `budget:loop`. A loop of appends widens `capacity`, and the length that the interface recorded for the allocation no longer equals the `capacity` field that `allocatedSlice` reads. Growth inside a loop needs one symbolic length shared by the allocation record, the remap result and the stored `capacity`, and kept through joins.
3. The intern lists' representation. Their contracts record storage in bytes with extent `many`, while their element slices hold elements of `[]const u8` or `intern.Pool.Chunk`, and an interpreted `pop` or `appendAssumeCapacity` changes `items.len` without updating the count that the remaining contracts check. Their `deinit`, `pop` and `appendAssumeCapacity` therefore stay contracts until the intern pool is checked from its bodies.

**Cost.** Binding a call inspects the instruction that loads the callee and the field projection below it, and is not cached. The index of anonymous table definitions is built once per checker, on the first call through an anonymous table. On the version 17 exports the visits of all 8 client roots are unchanged, because the clients allocate through `alloc`, `free` and the container contracts. Interpreting `create` and `destroy` raises the visits of 94 of the 228 fixture roots and the fixture total from 927,122 to 937,996 (1.2%). The largest increase is `transfer/double_free_invalid` without strip, from 64 to 285 visits: its two `destroy` calls and one `create` call now walk their bodies.

### 4.6 Node-based library bodies

The `stdx` B-tree map has no contract. `getPtr`, `put` and `clearAndFree` are interpreted from their bodies like any other code, and every node is an allocation from `mem.Allocator.create`, which reaches the allocator interface of §4.5. The rules below are about memory and apply to every program. None names a library function, offset or field. Other node-based structures, such as linked lists and tries, are checked by the same rules.

**Node regions.** Each node is a heap region named by its allocation site, call context and generation (§5.2). The set of names is finite: at a loop head the newest generation of a site stays `#2`, the previous one `#1`, and older ones fold into the summary `#0`. A tree built in straight-line code, or in a loop with an exact iteration bound, has one concrete region per node. A tree built in a loop that needs a fixed point keeps its older nodes in the summary region of their site. The nodes reachable from the root are the regions whose tokens the root field and the child cells hold.

**Arrays inside nodes.** The key, value, child and window arrays are element cells of the node's region: `elem(c)` for a constant index and the wildcard `elem(?)` for any other index. A store is strong only when it writes one cell at a constant index of a region that is not a summary. A store at a non-constant index, or into a summary, is a weak update: the cell keeps its old contents together with the new value and becomes partially initialized. A pointer stored at any index is in the wildcard cell, so a load at any index of that array can return it. Shifting entries is a sequence of such loads and stores. Splitting a node copies a range of elements with `@memcpy` into a new node under the copy rules and the copy alias check of §5.2. When the check cannot prove the two ranges disjoint, as for two generations of one allocation site, the panic arm stays reachable beside the copy.

**Word windows.** A `[N]u16` array (N ≤ 64) at a field of a stack or heap object that is not a summary records the known value of each word. Only `memset` and single-word stores through a pointer derived from that field update the record. Splats, compares, selects, wrapping subtractions and additive reductions over vectors of known words fold lane by lane. The record is dropped when any write may overlap the array: a write through a path that does not diverge from it at a different field index, a write through an unknown or poisoned pointer, a call the checker cannot resolve to one body, a call through the allocator interface, a loop widening, a renaming of the region, or its death. A write to a different field of the same object keeps the record, because two paths that diverge at different field indices never overlap (§1.2). An unknown word makes the vector operation `unproven(vector-operands)`, so a search over a summary node or after a widened loop stays unproven instead of choosing a branch.

**Borrows into nodes.** `getPtr` returns a token for `elements[pos].value` in the leaf's region. A free of that region kills the token, and a later use is R1 with the free as the invalidation, as for any dead region. A shift inside a live leaf moves entries but frees nothing. A pointer to a shifted slot still addresses live storage, so it is not an R1 violation. The map's documentation also calls this invalidation, and `lockPointers` turns it into an assertion. The checker reports memory lifetime only, not that API rule.

**Freeing nodes.** `destroy` runs the shared free check (§4.5) on the node's region. A free of a summary region makes it possibly dead. A summary is definitely dead only when every member is dead (§5.2). "Every node was freed" therefore holds only when each node is a concrete region that died on the path. Freeing an internal node frees that node only. Each child keeps its own status until its own `destroy`. `clearAndFree` reaches its children by a recursive call, and a recursive call is `unproven(recursive-summary)` (§5.3). Clearing a tree whose root is a single leaf is proven. Clearing a tree with an internal node stays unproven.

**Spans.** A location inside an anchored file reports the call that entered that file from outside it. The rule and its lookup are the ones the allocator interface uses (§4.5). A file is anchored when it is the interface's file, or when a `span_anchors` entry in `contracts/*.json` names it. The entry pins the file by module path, file SHA-256 and target, and gives a reason. An anchor changes only where a finding is reported. It grants no trust, does not appear in a result's contracts, and does not change a verdict. When the file changes, its digest no longer matches. The anchor then stops applying, and findings report the line inside the library. `contracts/stdx-btree.json` anchors `dep/stdx:btree/map.zig`. The rejection of `btree_free_invalid` therefore keeps the spans of the contracts it replaced: the client's `getPtr` call (borrow), its `clearAndFree` call (invalidation) and its write (use). `contracts/std-array-list.json` anchors `std:array_list.zig`, so `ArrayList(u8).deinit`, interpreted from its body, reports its `free` at the client's `deinit` call, as its contract did.

**What stays unproven.** A search over unknown words (`vector-operands`). Clearing a tree with internal nodes (`recursive-summary`). An insertion loop over a known range is unrolled one insertion per iteration; each insertion is interpreted on the exact tree, so a long range ends on the visit budget (`budget:visits`), and a merged or widened tree is not proven. Any use of a node that is only possibly dead.

## 5. Checker architecture

O4 extends the existing Python interpreter with a structured-export input. It preserves the implemented behavior of interpreting instantiated visible callees in the caller's abstract state, including caller memory, path alternatives and exit states. It does not introduce a second interpreter or a printable AIR roundtrip.

The checker validates the complete export, normalizes typed operands, computes CFG-based SSA liveness from uses, and interprets each root with the selected mode and deterministic budgets. Memory reachability is tracked independently. General recursion and SCC summaries are deferred; an unsupported recursive call is unproven. Report each root's verdict and its transitive trusted dependencies. Contract-based export pruning is deferred.


### 5.2 Per-function state and transfer

**State:**
- region status: `Live | Dead{sites} | MaybeDead{sites} | Unknown{reason}`;
- abstract memory: cell to token set;
- token table, including R4 suspensions;
- SSA environment: AIR ref to abstract value. Values are trees: struct and array fields hold token sets, and slices are `(token set, len)` with `len` either `0` or `⊤`. A comptime-known empty slice has `len=0` and no token, and freeing it has no effect (`Allocator.free` returns for a zero-length slice).

**Structured CFG walk.**
- `block`: the result state is the join over all `br` states targeting it.
- `loop`: a loop whose body calls a function first runs the relational fixed point of **Loop acceleration** below. Otherwise, or when that fixed point is not used, run the body from the entry state, then from repeat states until stable. Accumulate exits by destination and normalize their region names before merging. The entry state's exits include the zero-iteration case. Widen changing list length and capacity to unknown and changing scalar-only cells to unknown. Keep initialization facts outside scalar widening. If the fixpoint fails to stabilize within the limit, report `unproven(budget:loop)`. A counted loop (a known stack counter, bound, increment and backedge) runs its body once per iteration instead of widening; the back-edge states of an iteration are deduplicated and bounded like any join destination, so a body that branches carries each alternative into the next iteration.
- `cond_br` and `switch_br`: each arm starts from the incoming state.
- `try`: the error body starts from the call's error-exit state. The continuation uses the normal-exit state.
- Terminators end paths. `ret*` collects an exit state per exit kind and runs R3.

**Joins.** Status is joined pointwise (`Live ⊔ Dead = MaybeDead`), memory cells by union, and suspensions by union with the weaker certainty when configurations must be merged. A join normally keeps up to *k* complete configurations instead of merging them: the environment, memory, region facts, suspensions, saved callers, error alternatives, predicates and diagnostics travel together, so a pointer and the lifetime it depends on are never separated by a union.

**Semantic equality.** Two configurations are equal only when every fact that can change a later transfer or verdict is equal: region status and lifetime certainty, region kind, allocator owner, extent, generation counters, error-exit alternatives, check bindings, the control destination and pending result, abstract memory, SSA environment and suspensions. Source locations are presentation and do not participate.

**Exit-kind refinement.** A call returning `E!T` yields a pair of states `(S_ok, S_err)` from the callee's per-exit configurations, tagged to the result ref. `try`, `is_non_err`/`is_err`, and `unwrap_errunion_*` on that ref select the matching state. Without this, `cleanup/errdefer_valid` would see `make`'s error-path `destroy` on its success branch and be falsely rejected.

**Updates.** A store whose destination resolves to exactly one cell in a non-summary region does a strong update. Otherwise it does a weak update (union). Aggregate and field cells stay coherent: a store to a place replaces every cell below it, and rebuilds every enclosing aggregate cell from its fields, so a whole-object load and a field load see the same value. An enclosing cell that has no field breakdown at that step takes the union of its old value and the stored tokens. Allocations in loops use recency: the most recent region stays strongly updatable, and older ones are summarized.

**Function exits.** The AIR checker propagates normal and error configurations, including their memory effects and error tags, into the caller. `try`, `catch`, and error-union branches select outcomes using those tags. An unknown tag keeps both possibilities. Allocator failure preserves the preallocation state. The supported list growth and key-table insertion contracts preserve the pre-call container state on allocation failure. SQLite step invalidates the prior row on both outcomes. Frame-local memory leaves scope before a return join.

A forced join preserves dead status when every alternative says dead. When some alternatives say dead and a surviving path can reach the region, the joined status is `MaybeDead`. Never discard a dead alternative merely because another alternative reaches the region. A concrete alias on a dead path keeps that region reachable. An opaque value on a dead path keeps it reachable when it covers a projection with a known alias in another alternative. Coverage includes an opaque containing aggregate and an overlapping wildcard element. An opaque sibling remains unknown when read independently.

Aggregate reconstruction combines simultaneous fields. A field with unknown contents keeps its opacity without making the entire aggregate partially initialized. Partial initialization from a missing aggregate persists through reconstruction and later joins. A use of `MaybeDead` is unproven unless a preserved feasible alternative proves the invalid use, in which case it is rejected.

**Branch and loop joins** use the same reachability rule as function exits, with the current frame's live SSA values as an extra route.

**Allocation generations.** Each path counts the allocations at each site, and the `n`th becomes `site#n`. Counters come from the shared pre-branch state, so a name means the same object on every path, and branch and exit joins need no renaming. Only loop heads normalise: both joined states map their generations relative to their own counter, so the current object is `#2`, the previous one `#1`, and older ones fold into the summary `#0`. A free of the summary makes it possibly dead, and a summary is definitely dead only when every member is. A free whose pointer may name more than one region marks each candidate possibly dead. It is `unproven(ambiguous-free)` only if some candidate would be an invalid free. Storage that holds a list's elements or a map's table is named by the logical container, not by the allocating call context, so every growth site of one container shares a generation series. Renaming a container also renames its derived storage regions and generation sites.

**Container summaries.** A list records length and capacity per logical list object, the token set naming the `ArrayList`, so a first append gives an empty list its element shape and a grow is recognised even when the allocator's `ensureUnusedCapacity` call is far from `appendAssumeCapacity`. A key table records retained borrowed key descriptors, table storage and emptiness; growth and `deinit` free table storage and never key payloads.

For the structured byte-list fixtures the checker follows each iteration of a counted unsigned range when the initial stack counter, comparison, increment and backedge are known. It executes the loop body and every allocation failure handler. An append within capacity keeps storage live. With the pinned default DebugAllocator, a small allocation grows in place within its size class. A successful move across small size classes invalidates the old allocation. The failed allocation leaves it usable. The checker requires the original live allocator and tracked backing and stops proving remaps beyond the 32,768-byte small-allocation limit.

A loop with an exact iteration bound preserves allocation identities on exit. This lets the caller distinguish a released chunk from an earlier live allocation at the same site. Loops that require a fixed point still summarize generations.

A key-table insertion can fail when a new key requires a larger table. The contract's `table_policy` gives the first allocation's bucket count, the load fraction at which the table grows and the growth factor; for the Swiss map these are eight buckets, seven eighths and doubling. An overwrite of a known key or insertion into proven spare capacity preserves the allocation. An allocation failure preserves the previous keys and table. A write to the receiver or backing storage discards the tracked capacity and entries.

**Zero instances.** Before a join counts its distinct configurations, it drops each alternative S0 that is the zero instance of another alternative S1. S1 must name a symbolic count n that S0 does not name, and S0 must equal S1 with every value and allocation record that names n set to zero, after both sides drop their allocations of zero bytes and their unreachable stack slots. Generation counters do not take part, because they only name objects allocated later. Where S1 holds an unknown integer or boolean, S0 may hold any known one. S1 still covers n = 0, because the nonzero arm of a count test records no fact about n: a later test of n splits S1 into an arm that is S0 again. An allocation of zero bytes has no cells, so no load, store or copy reaches it, and every free wrapper returns before the interface when the byte length is zero. What is left of it is its address, which is the integer address that a zero-byte request returns. The rule therefore merges a zero-length request with the allocation of n bytes, and the zero arm of a `free` with the arm that frees. It loses no finding: a violation that S0 reaches, S1 reaches in its zero arm. In-bounds access is not checked against a symbolic extent, and zero is one of its values. States that carry a summary-inference trace are left alone. The rule only applies to states that hold symbolic counts, which the Zig port does not model yet (they come from slice lengths and SQLite columns, outside its families). The port needs it when it gains them.

**Loop acceleration.** A loop whose body calls a function is first analysed by a relational fixed point, whatever its trip count. Exact iteration interprets every callee again on every iteration and multiplies the alternatives each iteration's exits produce, so a counted loop of 10,000 appends exhausts the visit budget. The choice depends only on the loop body; it never depends on the remaining budget.

- *Run.* The body runs from the entry state, then from the widened back-edge states, for at most 32 rounds (the loop iteration bound). Each round widens the head together with the new back-edge states, as described below, and keeps at most *k* of them as the next head. The run converges when the heads and the accumulated exits repeat.
- *Acceptance.* A converged run that adds no violation, unproven reason, missing callee or unresolved call is used. Otherwise its findings, contracts, requirements, merges and exits are rolled back and the loop is analysed as before: a counted loop iterates exactly and any other loop uses the scalar widening above. Visits a rolled-back run spent stay spent.
- *Widened states never reject.* Every state a widening produced records `widened:<loop>` among its merges, so a violation it alone witnesses is `unproven(merged-alternatives:…)`. Widening forgets the trip count: after `ensureTotalCapacity(100)` and 50 appends the storage never moves, but a widened length may exceed 100.
- *Only an accepted root keeps the result.* A root that used an accelerated loop and is not accepted is checked again with those loops analysed as before. Every attempt counts against one visit budget. A root is therefore accepted through acceleration, or gets the verdict it had without acceleration, unless the earlier attempts used up its budget.

The widened state is computed from the joined states as follows.

1. *Storage names.* Each non-summary heap object that memory outside the heap points to only at its base is renamed after the outermost cell that points to it: a caller's slot before a callee's, and the slot's generation ignored. Storage that a list holds then has one name whichever call allocated it, and old storage that a copied slice still points to is named after that slice. The renaming is consistent within a state and uses names no allocation site produces.
2. *Relational scalars.* The scalar facts of each state are matched across the states by key: integer cell values and fields, slice lengths, and allocation byte lengths. An allocation's length is keyed by every cell that points to its base. Keys whose facts are equal in every state form a group. A changing group of two or more keys whose facts are all integers or symbolic counts takes one fresh symbolic count in every state. A list's capacity, the length of its allocated slice and the allocation's byte length therefore stay one count. Any other changing fact becomes unknown. The count is named after the loop and the group's keys, so a round that repeats produces equal states.
3. *Positive counts.* An unsigned comparison that puts a count above another unsigned integer records, in that arm, that the count is at least one. A widened count keeps this fact when every fact it replaces had it, and a zero test of a positive count folds.
4. *Contents.* A heap cell that holds no pointer and that the states disagree on takes the union of their values. Element cells at known indices that the states disagree on fold into the element wildcard. Each pointer a cell holds takes the first borrow site the states record for it there.
5. *Garbage.* Dead heap objects and zero-byte allocations that nothing reaches, stack slots of returned frames, and symbolic counts that nothing names are removed.
6. *Joins in the body.* While the run is active, a join that would merge more than *k* alternatives first renames storage and widens them as above.
7. *Counts at calls.* While the run is active, an unknown `usize` argument of a call is named by a fresh symbolic count. An allocation of that many bytes, and the slice the callee builds from it, then share one count.

*Soundness.* Each step replaces a state by one that describes at least its executions: renaming is consistent, a fresh count is unconstrained, an unknown value, a union and a removed unreachable object only weaken. The widened back-edge states of a round therefore cover one more iteration from the head of that round, and the exits of every round, including the one from the entry state, are kept. When the heads repeat, the head covers every iteration, so the accumulated exits cover every exit of the loop. Acceptance requires that the run adds no finding, and widened states never reject. The rule therefore accepts only loops whose every iteration is proven, and it never reports a violation that exact iteration would not.

*The list invariant this proves.* A list's storage is one object named after the list, or the list is empty. Its byte length, the list's capacity and the length of its allocated slice are one count, so remap, resize and free see the extent the allocation records. Elements fold into the wildcard, whose value is what was stored or weaker. Older storage is dead: it is removed once unreachable, and a pointer that still reaches it keeps it, so a later use is a violation in a widened state and the root is checked again exactly.

*What stays unproven.*
- `len <= capacity` is not represented. Accesses are not checked against a symbolic extent, as before.
- Lists of elements wider than a byte. The allocation holds `size × n` bytes while the capacity is `n`; without a scaled count the allocation length is unknown, `allocation-length`.
- Storage whose header lives in another heap object, such as the inner lists of a list of lists. Renaming covers only objects that memory outside the heap points to, so the inner storage keeps its site names, alternatives merge, and the result is unproven.
- A pointer into the storage kept across the loop. In a widened state its use is unproven, and exact iteration of 10,000 interpreted appends exceeds the budget. Rejecting it needs two facts the widened state lacks: the declared allocator cannot grow a small allocation in place beyond its slot (for `DebugAllocator`, the slot of the allocation's size class), and the list's length exceeds that slot. Declared implementation data (§4.5) could state the first; the second is the trip count that widening forgets.

The Zig port does not iterate loops whose body calls a function (`port-missing:calls`), so this rule is outside its families.

**Open problem: interpreting growth-loop bodies.** With the six intern list contracts removed, the `intern_growth_valid` client interprets `ArrayList` growth, `pop`, `append` and `deinit` bodies and exhausts the 2,000,000-visit budget. A run limited to 60,000 visits reaches a peak of 16 alternatives, and its first blockers are `unknown-provenance` at the optional return of `pop`, `slice-element-bounds` on the `Chunk` element read in `intern.Pool.deinit`, `allocator-backing` and `free-extent` in `Allocator.free` reached from `deinit`, `allocation-length` and `allocation-tail` at the `remap` interface call once earlier joins have merged the capacity, `maybe-dead` in `Chunk` append, and `key-table-insertion` and `key-table-receiver`. Alternatives at the join after `intern.Pool.copy` differ in three ways. Some hold stack slots of exited callee frames, or a dead local slot, that nothing references. Remap moved the storage in some and kept it in place in others, and the moved state names a new heap object. Each error exit also runs the interpreted defers. A join rule that drops alternatives equal after collecting unreferenced stack slots and unreferenced freed heap objects, and after ignoring generation counters, lowered the peak from 16 to 13. It also keeps apart the alternatives that the `merged-flow` parity fixture merges, so it changes join results the Zig port reproduces. It needs a port and new merge fixtures before it can land. States that differ only by the name of the object that remap moved need canonical renaming as well.
 The prototype now keeps bounded alternatives instead of merging at every join. Each branch, helper return, loop head and error exit carries complete configurations. At a join the checker normalizes generations, orders and deduplicates by semantic signature, and keeps up to *k* = 4 alternatives per control destination. The bound counts distinct configurations: only when more than *k* distinct ones remain are expired, unreferenced SQLite rows collected and the result deduplicated again. A count that included duplicates made the same set of loop exits shrink and grow on alternate iterations, so the exits never repeated. Facts that only refine feasibility (assumptions) and the initialised-cell set are joined conservatively inside an otherwise identical group. When more than *k* alternatives reach one destination, they are merged, the merge site is recorded in `merges`, and any violation that only the merged configuration witnesses is reported as `unproven(merged-alternatives:…)` rather than a rejection. The bound is a measurement input (`--alternatives`), not a correctness argument.

**Scalars and derived pointers.** The AIR checker folds supported integer operations, booleans and known tags. Integer truncation uses the target width and signedness. Literal signed division and remainder round the quotient toward zero. Unsupported scalar results stay unknown and keep both predicate arms reachable. Pointer derivations retain their allocation region. A scalar bit cast stays unknown.

**Integer widths.** Folding uses the instruction's result type: `u`/`i` followed by a width, and `usize` and `isize` at 64 bits. Every other result type, including `comptime_int` and the C integer types, stays unknown. Each operand must be an integer, not a `bool`, within the result type. Plain and safety-checked `add`, `sub` and `mul` fold only when the exact result fits. Overflow is illegal behavior in Zig, so the result has no value to record. The wrapping forms reduce modulo the width in two's complement. Truncating division of the minimum signed value by -1 overflows and stays unknown. Unsigned `div_trunc`, `div_floor`, `div_exact`, `rem` and `mod` of two operands of the result type and a positive divisor fold to the exact quotient or remainder. `div_exact` that leaves a remainder is illegal behavior and stays unknown. `&`, `|`, `^`, `@min` and `@max` of operands that fit cannot leave the type. On `bool` results the three bitwise tags apply boolean logic. An integer comparison folds only when each operand fits its own integer type, or its type is not an integer type, as for an enum tag. Booleans compare only for equality and only with booleans. The saturating `add_sat` and `sub_sat` clamp the exact result to the type's bounds. `@addWithOverflow`, `@subWithOverflow` and `@mulWithOverflow` fold when the result type is `struct { T, u1 }` and both operands have type `T` and fit it. The first field holds the wrapped result. The second field is 1 exactly when the true result does not fit `T`. `@shlWithOverflow` and `shl_sat` stay unknown. Version 18 exports carry the operands of the overflow builtins; earlier versions record them as unsupported.

**Copy alias check.** In safe builds Sema guards `@memcpy` with `bit_or(cmp_gte(dest, ptr_add(src, len)), cmp_gte(src, ptr_add(dest, len)))` and calls `panic.memcpyAlias` when the result is false (Zig 0.17.1 `Sema.zig:24871-24878`). Version 16 exports carry this shape on the raw many-pointers of both operands. Pointer comparisons otherwise stay unknown, and the checker decides only this disjunction. The two bounds must add the same length to the opposite pointer, and each comparison must be used only by the disjunction. Each pointer must be exactly one definite token without poison, and the two regions must be recorded and come from different allocation sites. The check is true in three cases. Zig pointer arithmetic stays within its allocation, so in each case one range ends before the other begins.

- **Different storage classes.** Stack slots, heap allocations and static storage (`global` and `const` regions) never share an address, whether or not either object is still live. A stack or heap side must not be a summary. A static side may be a summary, such as the literal-bytes region, because every member is static storage.
- **Two stack slots.** Both must be live, not summaries, and in the executing frame or one of its callers. The checker does not mark the slots of an exited frame dead, and two generations of one `alloc` share an address.
- **A heap allocation and another region.** The heap allocation is a region this analysis allocated. Both regions must be live and not summaries. The other region may be heap, caller-provided or external, such as SQLite row bytes. An allocator returns storage disjoint from every live object, and using the other region records its liveness requirement. A region that is dead or possibly dead at the copy may have been freed and its storage reused, so it stays unknown.

The check stays unknown, and the panic arm reachable, in these cases: the same region at any offset, two generations of one site, a summary outside static storage, several tokens, poison or unknown provenance. It also stays unknown for two caller-provided regions, two static regions (the linker may merge constants), and a stack slot or static region against a caller-provided region.

Memory cells carry definite or partial initialization. Missing cells contribute partial initialization when a forced join merges them with present cells. A weak store through an unknown element leaves a partial wildcard cell. A concrete-index load includes possible contents from every overlapping wildcard, even when the concrete cell is definitely initialized. A partial wildcard cannot make an absent concrete cell definitely initialized. A wildcard load over a partial cell gives unknown provenance. A copy with known coverage updates only the covered cells and carries their initialization. When source shape or contents cannot establish pointer provenance, the copy poisons the affected destination.

Trusted summaries describe effects and use the same deallocation checks as visible bodies. One free checks each distinct allocation base once, even when joined tokens have different borrow origins. The checker checks lifetime, allocation base, extent, and allocator identity before accepting the operation.

**Predicates.** Constants and known booleans are tracked in values; `cmp_*`, arithmetic and `is_non_null`/`is_null` fold them. A `cond_br` on a known boolean explores only the feasible arm. Predicate facts are scoped to the frame and definition, invalidated when that definition runs again, and intersected across all joined alternatives. Repeated conditions use only facts from the same still-valid definition. A call's success is tracked, so `is_non_err` on a call with no normal (or no error) exit folds to a constant and prunes the dead arm. Stores mark initialised cells and keep uncertain wildcard writes partial, which is separate from unknown provenance. `assume(condition, value)` proves a configuration infeasible when it contradicts an existing assumption.

**Loads.** A load returns the tokens stored in the cell. **Provenance survives memory round trips.** This is BorrIR's first failure, avoided.

### 5.3 Calls

Resolve direct and known function values to stable instances. Interpret a visible callee with the caller's current state, or apply an applicable contract exactly once. An inline expansion similarly executes its expanded body or an applicable contract exactly once, never both. Carry normal and error outcomes, memory effects, requirements, diagnostics and transitive trust back to the caller. A missing callee, unknown callback or unsupported effect is unproven.

A `noreturn` call still applies its effects before the continuation ends. Only an individually modeled panic contract may provide narrower behavior. General recursion, broad alias and callback modeling are deferred.

#### O7 summary application

The migration target is one symbolic transfer per instantiated function. Its nodes describe reads, writes, allocation, invalidation, callback invocation and return. Edges preserve execution order and branch guards. Each exit carries its own result, memory effects and diagnostics. Substituting the caller’s regions and projection paths for the formals happens **before** applying the first effect. Two parameters can then identify the same storage. An optimization may commute effects only after proving that the observable result, including diagnostics, is identical.

For example, reading a byte through one argument and then releasing the storage through another returns the copied byte. Reversing the operations produces R1 at the read if the arguments alias. Both orders can succeed when their storage is disjoint. An entry-time liveness check alone loses that distinction. Applying a wrapper composes these transfers in call order. A known callback executes its transfer at the invocation point, including effects through other arguments and globals. A no-retention contract constrains what escapes on return. A separate effect describes invalidation during the call. An unknown callback or an unresolved alias or exit that prevents a proof gives `unproven`. Recursive summaries use the same conservative rule when the fixpoint loses a required distinction.

A view names a storage family, the receiver region, a projection path and its generation. Arguments, results and loads from fields carry that identity. Reading through a helper preserves it. Advancing a statement expires that statement’s row generation on the exits specified by its contract. Finalization also ends its owned storage. Another live statement has a separate region. Table growth can invalidate backing slots while separately allocated key payloads survive. An arena can gain a chunk while earlier chunks remain live. Replacing one owned field leaves a disjoint field intact. An append within capacity preserves backing storage. A failed operation keeps the old generation on any exit that actually preserves it. Zig pointer constness alone establishes none of these lifetime effects.

**Summary provenance.** An inferred summary records the effects established by the body. A checked declaration records the proof that the visible body satisfies its declared effects on every supported exit. A trusted boundary identifies the explicit promise used for opaque code, including allocation family, matching release operation, changes to out parameters and borrow origin where applicable. Reports propagate transitive trust and identify unchecked sites separately. A contradiction in a visible body fails declaration checking. An incomplete check remains unproven. A visible wrapper must be inferred or checked even when it calls an explicitly trusted boundary.

The version 7 binding locates a declaration. Reusing an inferred summary or a declaration proof requires its semantic dependencies to agree, including resolved callee summaries, callback targets, selected comptime branches, relevant type layouts and interface implementations. Recompute affected summaries through the call graph until their effects stabilize. An opaque contract must identify the reviewed provider and applicable ABI and configuration. A changed or ambiguous provider requires renewed review before its promise applies. A fresh input digest can force a new analysis while leaving a stale promise intact.

**Migration oracle.** Run the same development roots through body interpretation and summary application. Compare verdict, rule, invalidation and use spans, exit-specific results, unproven reasons and transitive trust. The ordered-view control varies shared or disjoint storage, read order, direct or wrapped calls through a known callback, and normal or error return. A separate pair reads on a preserving error exit or an invalidating success exit. The dependency control keeps the wrapper text fixed and changes first a helper body and then a comptime setting. Keep the existing field, arena, container, mutable-result-from-const-receiver, and unknown-callback cases in the comparison. Successful low-budget export and root selection qualify the input pipeline. Acceptance and rejection rates require normal-budget verdicts.

Safe C at `f5ac1cdc33b5ac7ce5dae774c2dd83de223ed637` informed these controls. Its rules restrict overlapping calls that can restructure an owner. Its trusted library overlays describe release families, emptied out parameters and temporary results. The call handler expires temporaries around calls with exceptions for recognized readers and special handling for a temporary passed into the call. Zig uses receiver-specific storage effects to preserve precision across independent resources. [Current rules](https://github.com/safe-c-project/safe-c/blob/f5ac1cdc33b5ac7ce5dae774c2dd83de223ed637/safe-c-docs/rules.md#5-a-borrow-ends-before-what-it-borrows) · [Library contracts](https://github.com/safe-c-project/safe-c/blob/f5ac1cdc33b5ac7ce5dae774c2dd83de223ed637/safe-c-docs/types.md) · [Call handling](https://github.com/safe-c-project/safe-c/blob/f5ac1cdc33b5ac7ce5dae774c2dd83de223ed637/clang/lib/CIR/FrontendAction/SafeCOwnership.cpp#L2559-L2580)

The historical M2 model tests which rules prevent individual counterexamples. Its theorems cover the modeled operations. Safe C also counts runtime bounds protection in its project evidence. The Zig scoreboard counts static verdicts, with export failures, trust share and cost reported separately. [Model counterexamples](https://github.com/safe-c-project/safe-c/blob/f5ac1cdc33b5ac7ce5dae774c2dd83de223ed637/safe-c-lean/SafeC/OwnHoles.lean) · [Historical model scope](https://github.com/safe-c-project/safe-c/blob/f5ac1cdc33b5ac7ce5dae774c2dd83de223ed637/safe-c-lean/OWNERSHIP.md) · [Safe C evidence](https://github.com/safe-c-project/safe-c/blob/f5ac1cdc33b5ac7ce5dae774c2dd83de223ed637/README.md#evidence)

#### O7 summary record

`spike/ownership/air/summary.py` defines the record that decisions 2 and 3 share: an inferred summary and a declared contract are the same immutable value, serialized by the same strict parser. The module is pure data and algebra; it imports nothing from the checker.

**Paths.** A path names a place. Its root is `param i`, `global id` or `result`. The root alone denotes the cell that holds the argument (or the global, or the result), not the storage the argument points to; `deref` loads the pointer held in the current place and moves to its pointee. A pointer parameter's pointee, which the checker calls region `param:<fn>:<i>`, is therefore `p_i.deref`. The other steps project within one place: `field k`, `elem n` or `elem ?`, `slice ptr` and `slice len` (`len` is always last). Depth is the number of `deref` steps, at most 3. A path with `family` set denotes its place and everything reachable from it through any steps; a recursive type collapses into a family node. Every `deref` in a summary reads memory as it was **at function entry**: a load that the body satisfies from its own earlier store is not a path, it is the stored value. This is what lets a caller substitute every path before the first effect.

**Values, providers and lengths.** A value expression is an unordered union of atoms: `address(path)` (a pointer to that place), `fresh(site)`, `int n`, `bool b`, `null` and `poison`. The empty union is a value that carries no storage. A provider expression is `provider(path)` from a param or global root: the allocator value held at that place. A length expression is a constant, the scalar held at a param-rooted path, or unknown.

**Events.** `use(path, write)`, `free(path, provider, extent)`, `invalidate(path)`, `alloc(site, provider, extent, length)`, `store(dst, value)`, `call(callee path, args)`, `diag(rule, borrow, invalidated, use)`, `unproven(reason)` and `trust(ids)`. Every event except `unproven` and `trust` carries a certainty, `must` or `may`, and a checker location. Extent is `one` or `many`.

**Exits.** A summary has at most one exit per kind: `normal` (also the success exit of an error union), `error` with a non-empty name set or `any`, `unknown`, and `noreturn` for paths that end in a `noreturn` call, `unreach` or `trap`. Each exit has a guard (a conjunction of `eq(path, int|bool)`, `null(path, bool)`, `tag(path, n)` over param-rooted paths, and `callee-error(site, name|null)`), a result value, and effects: either an ordered event list or an unordered footprint. A summary also has a sensitivity set of `(constant|length|provider|container|liveness, path)`, a dependency set of `(instance, sha256)`, and a provenance: `inferred`, or `declared-trusted` / `declared-checked` with the binding `source`, `qualified_name`, `signatures`, `declaration_sha256` and `target` that `contracts/*.json` already uses.

**Canonical form and digest.** The canonical byte form is the JSON of `to_json()` with sorted object keys, no whitespace, ASCII escapes and no floats; the digest is its SHA-256, and it is what a caller's dependency set records. The parser rejects unknown or missing fields, wrong JSON types (a bool where an int is required, a float anywhere), duplicate object keys, duplicate set members, parameter indices outside the declared count, depths above 3, and an unknown schema string (`ownership-summary/1`).

Order is semantic, and kept as written, in exactly these places: the events of an `ordered` list, the arguments of a `call`, the steps of a path, and the items of a location. Everything else is a set, written sorted by the canonical text of each member: exits, guard predicates, value atoms, footprint events, error names, sensitivity, dependencies, signatures and trust ids. Two summaries that differ only in the order of a set, or in construction or hash-seed order, have the same bytes and digest.

**Normalization.** Identical `use` reads are deduplicated between barriers. A barrier is a `free`, `invalidate`, `call`, `store` or write `use`; a write `use` is never deduplicated. An ordered list longer than 64 events after deduplication becomes a footprint.

**Join** (fixpoint iteration of one instance). Both sides need the same parameter count and provenance. Exits join only with the exit of the same kind; an exit present on one side is kept. Error names unite, guards keep their common predicates, results unite. Two ordered lists are aligned on a longest common subsequence of events compared without certainty: an aligned event is `must` only when it is `must` on both sides, and an event from one side only becomes `may` and keeps its place relative to its own side's events. A footprint on either side gives a footprint of all events, `must` only for an event present as `must` on both sides. Sensitivity and dependencies unite. The argument order is canonicalized, so the join is commutative; it is idempotent up to normalization.

**Conservative order.** `conservative(A, B)` holds when applying `A` can accept no caller that applying `B` would not, which is the declaration check (an inferred summary must lie within its declaration). On normalized summaries: equal parameter count; `A`'s sensitivity contains `B`'s; and every exit of `B` has an exit of the same kind in `A` whose error set contains `B`'s, whose guard is a subset of `B`'s, whose result contains `B`'s atoms or `poison`, and whose events cover `B`'s. A `may` event covers the same event at either certainty; a `must` event covers only `must`; a store or call covers when its values contain the other's. Ordered events must embed in order; `A` may add `use`, `diag`, `alloc`, `unproven`, `trust` and `may` events, but not a `must` free, invalidation, store or call. A footprint covers a list or footprint by membership; a list never covers a footprint.

**Substitution.** The caller supplies `root(root)`, its opaque tokens for a root's cell, and `deref(place)`, the tokens a place held at entry or unknown. A substituted place is a caller token plus the projection steps after it. Each event carries the resolution of every path it names and of every prefix it loads through, in event order.

**Applicability.** An exit whose guard is false under the caller's known scalars drops out; guards are three-valued and an undecided exit stays with truth unknown. The summary falls back to interpreting the body, with the first reason found, when:
- `sensitivity`: a sensitive input is concrete in the caller and no guard predicate names it;
- `alias`: a store precedes a read of a place that overlaps it after substitution and the two paths do not share a base (the same root and the same steps up to the last `deref`). A `call` counts as a store to the family of each address it passes, with no shared-base exemption;
- `strict` (R4 only): a write through one parameter precedes a read through another and the two overlap after substitution;
- `footprint`: in a footprint, any store and read overlap as above in either order, or any used place overlaps any freed or invalidated place.

An unresolved path overlaps everything. The test reads only the summary and the caller's answers, never a budget.

#### O7 general summaries

`summaries='general'` gives every function instance one inferred summary in the record format above. The default stays `patterns`; `off` and `patterns` never construct the engine and never record a trace. `summary_infer.py` infers and reads off a summary; `summary_apply.py` decides applicability and replays it.

**Inference context.** An instance is inferred once per checker, on its first call, by a fresh checker with the same options and its own visit budget. Its parameters are regions `param:<fn>:<n>` with entry borrow `(0, 0, '<input>')`; replay takes the borrow and identity of the caller's token in their place. A root check is never an inference run.

**Lazy inputs.** During inference a typed load that finds no cell under a parameter or global region creates an input instead of an empty value. A pointer or allocator load gives a token for region `param:<fn>:<path>`, where `<path>` is the canonical text of the place plus `deref` (a slice adds `slice ptr` first; an allocator handle is the place itself); a scalar load gives an empty value. Past three `deref` steps the region is the family node of the third, with the summary-region suffix. An untyped load from a missing input cell makes the instance opaque.

**Trace.** Each state carries a trace that cloning copies, joining unites into an unordered footprint, and the state signature includes. It records reads of input storage, stores, frees, allocations and stack slots made by the instance or its callees, diagnostics, and the contracts a call trusted. Identical reads are dropped only between two barriers. A loop head collapses the trace to a footprint. A branch on a boolean parameter, or on a boolean loaded from an input, adds `eq(path, bool)` to the guard. Nested calls are applied or interpreted inline, so their events become the caller's events: an inferred record never contains `call` or `invalidate`.

**Consults.** Sensitivity names the facts inference consulted, per input path and fact kind, not every input it saw. Each input value is tainted with its path and records reads of its `constant` and `origin` (kind `constant`) and of its `length` (kind `length`). The state's fact tables record a keyed read against the regions the key names and an iteration, size or comparison against every input region; the table decides the kind:

- `provider`: `kind`, `owner`, `allocation_providers`, `reviewed_backings`;
- `length`: `extent`, `allocation_lengths`;
- `container`: `maps`, `lists`, `list_storage`, `arena_slots`, `byte_contents`, `word_contents`, `byte_regions`, `ambiguous_arenas`;
- `liveness`: `status`, `uncertain`, `suspended`.

Some reads are not consults, because the record already decides the same question at every caller:

- A copy. A value that inference moves, stores or returns without reading the fact is rebuilt from the caller's actual at replay, so the fact flows through unexamined. A field the instance changed is written as inferred.
- A replayed primitive. Reads inside a use, store, free or allocator free whose target is an input are the primitive's own, and replay runs the same primitive against the caller's state. A primitive on internal storage is not replayed, so its iteration of a table counts against the input regions of its arguments.
- Bookkeeping. Cloning, merging, joining, signatures, canonical text and cell keys read whole tables to copy or compare states, never to choose a transfer. A merge can only weaken what both sides hold, and every later decision on the merged fact is a read of its own.
- Type dispatch. `Checker.value`, `cast_array` and `Checker.typed_load` test whether a constant is one of a few marker types (empty slice pointer, union tag, word range, byte count, active field, callback slot, function table, null pointer). The shape check refuses an actual whose constant has one of these types, so the test answers the same at every applicable caller.
- A guarded branch. A constant read by the branch on a path that becomes a guard predicate is decided by `evaluate_guard` at the caller. Any other constant read of a guarded path stays a sensitivity, and it is checked before the guard.
- Region growth. The size of the `kind` table is the region limit check: the record carries the number of regions the instance adds, and a caller whose region count plus that number passes the limit falls back with `region-budget`.

**Read-off.** Each state that reaches an exit becomes one alternative of that exit kind, and each dead end becomes an alternative of `noreturn` unless it only allocates. The record's exit is the join of its alternatives; replay runs every alternative whose own guard is not false. The instance is opaque, with the first cause, when inference raised any unknown other than `budget:visits`, when a state was merged past the alternative bound, or when an effect has no record form: a write outside a store, a store or free through more than one token, a value with fields, an escaping stack address, heap contents written by the instance, allocator use other than allocation and release, a changed container, arena or byte-contents model, or an input read at two shapes. An exhausted budget gives the top record: `normal` and `error(any)` exits with a poison result and `unproven('budget:visits')`, sensitive to every input read before the budget ran out.

**Applicability and replay.** Every input, argument or lazily loaded, must first have its inference shape: a pointer is one token without an unknown index or summary region and, for an interface handle, only the handle's own fields; a scalar has no tokens or fields; neither is poison, undefined, an error, an array or a dispatch marker. Otherwise the call falls back with `shape`. A caller is more concrete in a consulted kind when the input's value has a constant, origin or length that inference did not see, or when a consulted table holds a fact for the input's region that the inferred region lacked; for `kind`, a kind other than the inferred one, where a global or constant region counts as abstract on a global-rooted path. A sensitivity on a concrete input falls back with `sensitivity` unless a guard predicate names it. A guard that stays undecided falls back with `guard`, a path that does not resolve with `resolution`, and an internal region whose kind differs with `sensitivity`. When the only concrete fact is the stack or heap kind of a parameter's pointee, or the address alignment constant of a parameter, the engine infers the instance again with that kind or constant and applies the specialised record; specialised records are memoized per instance and context. Otherwise every alternative replays on its own copy of the caller state through the body's primitives (use, store, free, fresh region), so diagnostics, requirements and stores are recomputed against the caller's memory; a store is strong only for one concrete cell outside a summary region. A free through the declared allocator interface replays through that interface at the caller. Fresh regions take the names that body interpretation gives them at that call site, and locations inside an anchored allocator function take the caller's anchor. Exit states pass through the same alternative selection as an interpreted body. Inside an inference context a callee's inputs that the caller has not loaded become the caller's own inputs before substitution.

**Fallback reasons.** Besides `shape`, `region-budget`, `guard`, `resolution` and the record's `sensitivity`, `alias`, `strict` and `footprint`, the engine falls back with `opaque:<cause>`, with `recursive` for an instance still being inferred, and with `allocator-handle` for the reviewed debug allocator constructor, whose result the call site rewrites. An inferred record contains no write `use`, so `alias` always precedes `strict`. In the root check fallbacks nest without limit. In an inference context a fallback deeper than two nested calls gives `unproven('summary-context:<reason>')`, which makes that instance opaque. Inference contexts nest at most eight deep; a callee not yet inferred at that depth falls back with `inference-depth`.

**Cost.** Inference visits are charged to the inferring context. A root is charged its own body, one visit per applied event, and any fallback interpretation. A summary that exhausted its budget passes `budget:visits` to every caller. Instances reached, discharged or interpreted during inference are reported for every caller that applies the summary, including those reached only on alternatives the caller drops.

### 5.4 Unknowns are never accepted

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

### 5.5 Budgets (deterministic; no wall-clock limits)

| Budget | Default (spike) | On exhaustion |
| --- | --- | --- |
| Instruction visits per instance | 2,000,000 | `unproven(budget:visits)` |
| Alternatives per join destination | 4 | Merge, record `merges`, and report merged violations as `unproven(merged-alternatives:…)` |
| Loop fixpoint iterations | 32 | `unproven(budget:loop)` |
| Regions per instance | 4,096 | Unproven |
| Tokens per value | 64 (then `⊤`) | Uses of `⊤` are unproven |
| Call-context depth for region naming | 2 | Deeper sites merged (sound, less precise) |

### 5.6 BorrIR's audited failures, and how this design avoids them

| BorrIR failure | This design |
| --- | --- |
| Provenance lost on loads from memory | Abstract memory maps cells to tokens; a load returns the stored tokens (§5.2) |
| Loans reset per basic block | State flows across the structured CFG with joins and loop fixpoints; no per-block reset |
| No effects for visible helpers | Interpret instantiated bodies in caller state (§5.3) |
| `free` of a non-heap region not checked | R2 needs a heap child of the handle's slot; stack, global, and const regions are rejected |
| Identity-function alias | `returns alias(arg0)` summary |
| LLVM `readonly`/`noalias` used as ownership | Facts live only in the export; no optimizer-visible attributes |

### 5.7 Result format

The following is illustrative, not an implemented O4 schema. The verdict identity and each source file and span must be included in the final format.

```json
{"kind":"result","version":1,"export":"<sha256>","contracts":"<sha256>","verdict":"rejected",
 "functions":[{"id":"f1:9c41…","decl":"root:local_invalid.zig::main","verdict":"rejected",
   "violations":[{"rule":"R1","use":[18,5],"borrow":[14,19],"invalidated":[17,6],"region":"heap(11·create)"}],"unproven":[]}],
 "trusted":[{"contract":"std.mem.Allocator.destroy","id":"<sha256>","body_check":"failed: vtable call"}],
 "measures":{"instances":312,"checked":3,"visits":48210}}
```

The existing textual AIR prototype writes one JSON record per checked function with `runner.py module … --records=PATH`. A record carries `verdict`, `violations` and `unproven` reasons, and the trusted `contracts` it used. It also carries `requirements`: the preconditions inferred on the function's own parameters, which every caller must discharge. A structured getter that directly returns an untouched parameter field can report a `pointer-content` requirement on that field. The caller must supply an initialized pointer with known provenance. A later dereference checks its lifetime. A `free-capable` requirement names the allocator regions the free used, and requires the allocation base. An `allocator-interface` requirement names a `mem.Allocator` parameter that the reviewed `Allocator` wrappers allocated or freed through. The function cannot see that allocator's implementation, so each caller must supply an allocator whose vtable honors the interface. Within the function, memory allocated through that parameter must be freed through the same parameter. An allocator assembled locally, even over a parameter context, has no reviewed provider and stays unproven. `discharged` lists the visible callees whose bodies were checked against this function's concrete arguments, so their requirements were discharged at these call sites. `missing` and `unresolved` name callees without a body or contract. A `budget:` reason names an exhausted budget.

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
| C | effects of a visible body |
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
| container/element_invalid | rejected | Rb T(slice_elem_ptr on loaded `items`) I Lp J | B ls | rejected | Requires a feasible invalidating path to remain distinguishable |
| container/element_valid | accepted | Rb T K(`list.deinit`) Lp | B ls | accepted | Rests on trusted `ls` |
| container/slice_invalid | rejected | Rb T M I Lp | B ls | rejected | |
| container/slice_valid | accepted | Rb T Lp K | B ls | accepted | |
| control_flow/branch_join_invalid | rejected | Rh I J | B cr ds | rejected | A preserved dead alternative witnesses the violation |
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
| disjoint/dynamic_index_unproven | unproven | Rh P(`elem(?)`) T A memset | B al fr dn | unproven | Strict mode adds `possible-overlap` at `r.* += 1` (20:5). Both modes retain `unknown-provenance`. The `dn` contract discharges its own call effect. |
| disjoint/fields_valid | accepted | Rs P(field 0/1) T A | B | accepted | Disjoint field paths |
| escape/callback_context_invalid | rejected | Rs M C(set: `(*arg0).p := stack`) Esc | B | rejected | Rejected in `set` (R3). The `main` root is rejected with the same R3, because the interpreted `set` stores its local into a live region of the calling frame. Callback is comptime-known |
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

The table describes intended strict-mode verdicts, not completed O4 results. O4 must establish 48/48 fixture agreements in each mode and 8/8 client verdicts at k = 4. Default mode omits R4; strict mode enables it. The following conditions apply.

- **The original 40 depend on trusted contracts.** Without trusted `print` and `DebugAllocator.deinit` contracts, every fixture would be `unproven(missing-effect)`. Their bodies contain stderr locking, atomics, and asm. Every `accepted` is "accepted under trusted B".
- **The allocator and container contracts require trust** where their bodies cannot be verified (§4.2). The `container/*` and `arena/*` pairs test the contract mechanism, not inference.
- **`disjoint/dynamic_index_unproven` exercises both provenance and R4.** Require the independent uncertainty in both modes and the overlap reason in strict mode.
- **`cleanup/errdefer_valid` depends on exit-kind refinement.** The checker carries separate normal and error states into the cleanup body.
- **Gaps closed in the corpus.** Four pairs were added after this design: `copies/var_reload_*` (a `var` alias with a reload), `calls/runtime_pointer_*` (a truly runtime function pointer, `unproven` without a callback contract), `disjoint/overlap_*` (definite overlap, `rejected` under R4), and `arena/copy_deinit_*` (deinit through a by-value copy, `unproven`). O4 must reach these verdicts too.

## 7. Risks and open questions

- **Comptime-generated code.** Comptime execution leaves no AIR. Its runtime residue is interned constants (handled), plus generic and type-generic instances, which can be numerous. `std.fmt` alone instantiates many functions per `print`. The export covers every analyzed instance, so its size scales with instantiations. The contract set does not affect the exported records. Comptime-pruned branches are invisible to the body check, which is correct: the check runs per instance.
- **Function pointers.** Statically known pointers resolve from interned operands when the parameter types, return type, calling convention, varargs, and parameter flags match the declaration. The exporter ignores the inlining hint in this comparison. Runtime pointers are resolved through token sets of function values flowing through memory. Unknown function pointers and vtables are unproven unless an explicit identified callback protocol applies.
- **`@ptrCast`, `@intFromPtr`, `@ptrFromInt`.** `ptr_cast` keeps the token, which is safe for ownership but blind to type punning across fields. Integer round trips lose provenance and become unproven. `std` uses `@ptrFromInt` for zero-size sentinels (`Allocator.zig:320-323`). This is the main reason allocator contracts are trusted. Open: model comptime-known sentinel addresses as zero-size regions to recover body checks.
- **Threads.** Out of scope. The model assumes one thread. Atomics on pointer cells are unproven. Thread-spawn APIs have no contract and are therefore unproven.
- **Side-table cost.** Measure export and analysis costs separately, including time, peak memory, record size and analyzed instance count. No side-table size or disabled-path cost is established yet. Byte identity is preserved only by not applying the patches (§0.5).
- **R4 strictness.** It will reject legitimate Zig aliasing, for example intrusive lists or two cursors writing one buffer. Measure the rejection rate on BPOZ (O5) before treating R4 as default. Default mode drops R4; the fixture expectation for each mode must still account for other independent uncertainty.
- **Identity canonicalization.** Anonymous types rendered by byte offset change when unrelated edits shift the file. A pinned snapshot is the reproducibility boundary. Cross-revision identity stability is deferred.
- **Incremental compilation.** Excluded for the spike. Re-analysis would need record replacement keyed by `AnalUnit`, plus deletion handling.

## 8. Zig port (O8)

The Zig library under `checker/` replaces the Python reference once both give the same verdict, rule and spans on every case. The port follows the reference's semantics exactly, including the order-dependent parts, and each difference is fixed in whichever side is wrong.

### 8.1 What is ported, and when

- **Ported now:** the export reader, the abstract domain (tokens, values, states), memory cells, joins and merges, structured control flow, loops, liveness, and every transfer family that is not a call. The summary work in O7 does not change these.
- **Ported after O7 fixes the summary record:** call application and contracts read from data.
- **Never ported:** the textual-AIR path, `CorpusCapability`, the name-pattern contract tables, the per-library effect interpreters and the state fields that serve only them, and the two pattern shortcuts. O7 deletes or replaces each of them.

### 8.2 Layout

`facts.zig` is the interface both entries produce: functions sorted by export id, bodies as arrays, strings interned. No ordering depends on an interned id; wherever the reference sorts strings, the port compares the strings. `facts/jsonl.zig` reads the export with the reference reader's validation. `canonical.zig` defines the facts digest used for parity. The domain lives under `domain/`, the transfer families under `transfer/`, and the comparison drivers under `parity/`.

The compiler entry renders the export bytes in memory and feeds them to the same reader, so the standalone and in-compiler entries see identical facts. A direct adapter from AIR to the facts interface comes with the cost work in O11, and its acceptance is the same facts digest.

### 8.3 Parity method

Parity is measured per root on captured exports. The reference emits, per root, its result, the set of transfer families the root visited, and an event log of unknowns, violations, state selections and budget events, each stamped with the visit count. A tag the port lacks ends the root with `port-missing:<family>`, so a root counts toward parity once every family it uses is ported, and a divergence names its first differing event.

### 8.4 Reference behaviours the port must mirror or the reference must fix

- State selection keeps the first of equal states, merges onto the first alternative, and lets the last writer win for region kind, owner and extent.
- Flow labels sort as strings, so `br:%12` precedes `br:%9`.
- The reported invalidation span is the minimum of location tuples of mixed length, compared as Python compares tuples.
- R1 and R2 record a violation directly. R3 and R4 go through the path that downgrades a finding from a merged state to `merged-alternatives`. The asymmetry is mirrored until it is decided.
- A merge step iterates a set of keys. Any result that changes with the hash seed is a reference defect, found by running the reference under two seeds.
- The reference interprets callees by native recursion. The port uses an explicit work stack and a named depth reason, and the reference gains the same reason.

## 9. Source contracts and markers (O10)

Contracts and unchecked markers in source are ordinary Zig 0.17.1. The official compiler evaluates them at comptime and emits nothing for them.

### 9.1 Form

A small dependency-free package, `ownership`, exposes functions that take only comptime arguments. Users call them from container-level `comptime` blocks and name the target by its owning type and declaration name:

```zig
comptime {
    own.contract(@This(), "getPtr", .{ .ok = .{
        .effects = &.{ .{ .reads = "self.*.**" } },
        .returns = &.{ .{ .address = "self.*.values.ptr.*[_]" }, .null },
    } });
}
```

- `contract` declares a summary that the body is checked against.
- `trusted` declares a summary for a declaration whose body cannot be checked. It is counted, and for a function with a body it carries the body digest, so an edit makes it stale.
- `interface` declares the summary of a vtable field. A call through the field applies it, and each function stored into the field is checked against it.
- `unchecked` overrides one instance's verdict and records which verdict it overrode. It needs a `trusted` summary beside it when the inferred effects are incomplete.
- `strict` turns on R4 for a namespace when the flag is on.

Each function validates its input and lowers it to the canonical summary JSON of section "O7 summary record", then calls one primitive, `record`. Path strings use parameter names: `.*` is a dereference, `.name` a field, `[_]` an unknown element, `.ptr` and `.len` the slice steps, `result` and `global:name` the other roots, and a trailing `.**` a family.

Rejected alternatives: doc comments are not typed and would need text parsing; adjacent declarations by naming convention are never analyzed unless referenced; wrapper types change call sites and can change the ABI; attributes such as `linksection` change the binary.

### 9.2 Recognition

The patched compiler hooks Sema at a call to `record`, which it recognizes by the declaration digest of the primitive and the package's schema constant, never by name. It stores each record against the comptime block's analysis unit, so incremental re-analysis replaces it. A generic container registers one record per instantiation. Contracts on `std` stay in `contracts/*.json`, because official `std` cannot carry markers. A source contract binds only declarations of its own module, and a declaration with both a source and a data contract is an error.

### 9.3 Declaration checking and reports

A body breaks its contract when the declared summary is not at least as conservative as the inferred one, in the order section "O7 summary record" defines. Callers always apply the declared summary, so one broken declaration yields one error. Within a recursive group, recursive calls apply the declaration.

A rejection prints the rule and three notes: the borrow, the invalidation and the use. An unproven result prints a reason code from a closed, versioned set, the instruction, and the callee chain. The audit, one JSON document per compilation, lists per root the verdict, the reached contracts and unchecked markers, and the trusted share for module-owned and `std` instances separately.

### 9.4 Open before implementation

- The record cannot yet say "everything allocated through this provider", which an arena reset needs.
- Declaration identity must cover dependency modules by package hash, module name and path.
- A mid-file marker shifts line information, so "same binary" holds with stripping or modulo line numbers.
- The distinct exit status for ownership failures has no path through `zig build`, whose runner exits 1 for any failed step.
