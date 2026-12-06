//! Reads an ownership export (JSON Lines) into `facts.Facts`, accepting and
//! rejecting exactly the inputs the reference reader
//! (`spike/ownership/air/structured.py`, `read_export`) accepts and rejects.
//! The input streams one record at a time; memory beyond the facts themselves
//! is bounded by the longest record.

const std = @import("std");
const Allocator = std.mem.Allocator;

const facts = @import("../facts.zig");
const intern = @import("../intern.zig");
const json = @import("json.zig");
const air_tags = @import("tags.zig");
const unicode_tables = @import("unicode_tables.zig");

const Value = json.Value;
const Member = json.Member;
const Range = facts.Range;

pub const min_version = 4;
pub const max_version = 19;

/// The deepest arm nesting the reference reader accepts when called from a
/// shallow Python stack: CPython's default recursion limit of 1000 frames
/// bounds it, so the exact limit of the reference shifts with its caller.
pub const max_arm_depth = 995;

/// Why an export was rejected. Each value corresponds to one rejection site of
/// the reference reader.
pub const Reason = enum {
    invalid_utf8,
    invalid_json,
    integer_digits,
    json_nesting,
    duplicate_json_field,
    arm_nesting,
    unhashable_tag,
    expected_object,
    expected_string,
    expected_index,
    expected_sha256,
    invalid_declaration,
    binding_fields,
    unsupported_header,
    header_fields,
    strip_not_bool,
    table_declaration_offset,
    table_fields,
    table_empty,
    table_field,
    table_function_pointer,
    table_pointer,
    operand_nesting,
    external_callee_fields,
    operand_kind,
    aggregate_element,
    literal_type,
    void_variant_tag,
    byte_slice_type,
    byte_slice_length,
    empty_mutable_slice,
    error_type,
    error_union_type,
    error_union_error_set,
    error_union_variant,
    error_union_payload_type,
    error_union_payload_error_set,
    static_address_type,
    static_address_offset,
    float_bits,
    large_integer,
    byte_storage_length,
    optional_type,
    optional_payload_type,
    bitpack_backing,
    union_value_fields,
    slice_value,
    slice_parts,
    pointer_value,
    pointer_offset,
    pointer_base,
    pointer_declaration_offset,
    integer_address,
    pointer_parent,
    pointer_parent_index,
    derived_pointer_base,
    undefined_marker,
    aggregate_elements,
    operand_fields,
    aggregate_constant_type,
    constant_value,
    span_fields,
    span_order,
    context_fields,
    context_values,
    integer_cast,
    integer_cast_width,
    switch_case_count,
    switch_case_empty,
    switch_range,
    switch_label,
    switch_descending,
    field_pointer_operands,
    field_pointer_index,
    field_origin_result,
    field_origin_index,
    body_not_array,
    alloc_alignment,
    instruction_fields,
    duplicate_index,
    field_pointer_tag,
    instruction_origin,
    trace_restore,
    operands_arms_arrays,
    parameter_instruction,
    single_operand,
    union_tag_store,
    union_field,
    union_tag_field,
    union_tag_type,
    projected_union_member,
    compare_exchange,
    compare_exchange_order,
    vector_operation,
    payload_slot,
    payload_field_count,
    compiler_error_return_call,
    branch_reference,
    call_callee,
    operand_arity,
    lifetime_fact,
    unterminated_record,
    record_after_complete,
    missing_binding,
    function_fields,
    duplicate_function,
    empty_body,
    parameter_order,
    unresolved_reference,
    unsupported_identity_fields,
    function_count,
    footer_digest,
    completion_fields,
    record_kind,
    incomplete,
    unresolved_function,
    table_signature,
};

pub const Diagnostic = struct {
    /// 1-based export line, or 0 for a condition of the whole export.
    line: u64 = 0,
    reason: Reason = .incomplete,
    /// The field a generic check (`expected_*`) applied to.
    field: []const u8 = "",
};

pub const Error = error{ InvalidExport, ReadFailed, OutOfMemory };

/// Reads the whole export from `input`. On `error.InvalidExport`,
/// `diagnostic` says where and why. The caller owns the result and frees it
/// with `Facts.deinit`.
pub fn read(gpa: Allocator, input: *std.Io.Reader, diagnostic: *Diagnostic) Error!facts.Facts {
    var reader: Reader = .{ .gpa = gpa, .diagnostic = diagnostic, .arena = .init(gpa), .record_arena = .init(gpa) };
    defer reader.deinit();
    try reader.readRecords(input);
    return reader.finish();
}

const FunctionReference = struct {
    target: facts.DigestId,
    pointer_type: ?facts.StringId,
};

const Header = struct {
    version: u8,
    target: facts.StringId,
};

const Reader = struct {
    gpa: Allocator,
    diagnostic: *Diagnostic,
    arena: std.heap.ArenaAllocator,
    record_arena: std.heap.ArenaAllocator,
    strings: intern.Strings(facts.StringId) = .{},
    digests: intern.Values(facts.DigestId, facts.Sha256) = .{},
    file_hash: std.crypto.hash.sha2.Sha256 = .init(.{}),
    records_hash: std.crypto.hash.sha2.Sha256 = .init(.{}),
    line: u64 = 0,
    header: ?Header = null,
    complete: bool = false,
    functions: std.ArrayList(facts.Function) = .empty,
    defined: std.AutoHashMapUnmanaged(facts.DigestId, u32) = .empty,
    function_references: std.ArrayList(FunctionReference) = .empty,
    indices: std.AutoHashMapUnmanaged(facts.Integer, void) = .empty,
    references: std.ArrayList(facts.Integer) = .empty,
    bodies: std.ArrayList(Range) = .empty,
    instructions: std.MultiArrayList(facts.Instruction) = .empty,
    operands: std.ArrayList(facts.Operand) = .empty,
    function_pointers: std.ArrayList(facts.FunctionPointer) = .empty,
    constant_pointers: std.ArrayList(facts.ConstantPointer) = .empty,
    sources: std.ArrayList(facts.SourceLocation) = .empty,
    inline_calls: std.ArrayList(facts.SourceSpan) = .empty,
    switch_cases: std.ArrayList(Range) = .empty,
    switch_intervals: std.ArrayList(facts.Interval) = .empty,

    fn deinit(r: *Reader) void {
        const gpa = r.gpa;
        r.arena.deinit();
        r.record_arena.deinit();
        r.strings.deinit(gpa);
        r.digests.deinit(gpa);
        r.functions.deinit(gpa);
        r.defined.deinit(gpa);
        r.function_references.deinit(gpa);
        r.indices.deinit(gpa);
        r.references.deinit(gpa);
        r.bodies.deinit(gpa);
        r.instructions.deinit(gpa);
        r.operands.deinit(gpa);
        r.function_pointers.deinit(gpa);
        r.constant_pointers.deinit(gpa);
        r.sources.deinit(gpa);
        r.inline_calls.deinit(gpa);
        r.switch_cases.deinit(gpa);
        r.switch_intervals.deinit(gpa);
    }

    fn finish(r: *Reader) Allocator.Error!facts.Facts {
        const gpa = r.gpa;
        const Context = struct {
            reader: *const Reader,
            fn lessThan(context: @This(), a: facts.Function, b: facts.Function) bool {
                var a_buffer: facts.FunctionNameBuffer = undefined;
                var b_buffer: facts.FunctionNameBuffer = undefined;
                const digests = context.reader.digests.map.keys();
                return std.mem.order(u8, facts.identityName(a.identity, digests, &a_buffer), facts.identityName(b.identity, digests, &b_buffer)) == .lt;
            }
        };
        std.mem.sort(facts.Function, r.functions.items, Context{ .reader = r }, Context.lessThan);

        const strings = try r.arena.allocator().dupe([]const u8, r.strings.slice());
        const digests = try r.digests.toOwnedSlice(gpa);
        errdefer gpa.free(digests);
        const functions = try r.functions.toOwnedSlice(gpa);
        errdefer gpa.free(functions);
        const bodies = try r.bodies.toOwnedSlice(gpa);
        errdefer gpa.free(bodies);
        const operands = try r.operands.toOwnedSlice(gpa);
        errdefer gpa.free(operands);
        const function_pointers = try r.function_pointers.toOwnedSlice(gpa);
        errdefer gpa.free(function_pointers);
        const constant_pointers = try r.constant_pointers.toOwnedSlice(gpa);
        errdefer gpa.free(constant_pointers);
        const sources = try r.sources.toOwnedSlice(gpa);
        errdefer gpa.free(sources);
        const inline_calls = try r.inline_calls.toOwnedSlice(gpa);
        errdefer gpa.free(inline_calls);
        const switch_cases = try r.switch_cases.toOwnedSlice(gpa);
        errdefer gpa.free(switch_cases);
        const switch_intervals = try r.switch_intervals.toOwnedSlice(gpa);
        errdefer gpa.free(switch_intervals);

        var export_sha256: facts.Sha256 = undefined;
        r.file_hash.final(&export_sha256);
        const arena = r.arena;
        r.arena = .init(gpa);
        return .{
            .gpa = gpa,
            .arena = arena,
            .export_sha256 = export_sha256,
            .target = r.header.?.target,
            .strings = strings,
            .digests = digests,
            .functions = functions,
            .bodies = bodies,
            .instructions = r.instructions.toOwnedSlice(),
            .operands = operands,
            .function_pointers = function_pointers,
            .constant_pointers = constant_pointers,
            .sources = sources,
            .inline_calls = inline_calls,
            .switch_cases = switch_cases,
            .switch_intervals = switch_intervals,
        };
    }

    fn fail(r: *Reader, reason: Reason) error{InvalidExport} {
        r.diagnostic.* = .{ .line = r.line, .reason = reason };
        return error.InvalidExport;
    }

    fn failField(r: *Reader, reason: Reason, field: []const u8) error{InvalidExport} {
        r.diagnostic.* = .{ .line = r.line, .reason = reason, .field = field };
        return error.InvalidExport;
    }

    fn exportVersion(r: *const Reader) u8 {
        return r.header.?.version;
    }

    fn internString(r: *Reader, bytes: []const u8) Allocator.Error!facts.StringId {
        return r.strings.intern(r.gpa, r.arena.allocator(), bytes);
    }

    fn readRecords(r: *Reader, input: *std.Io.Reader) Error!void {
        var line: std.Io.Writer.Allocating = .init(r.gpa);
        defer line.deinit();
        while (true) {
            line.clearRetainingCapacity();
            _ = input.streamDelimiterLimit(&line.writer, '\n', .unlimited) catch |err| switch (err) {
                error.ReadFailed => return error.ReadFailed,
                error.WriteFailed => return error.OutOfMemory,
                error.StreamTooLong => unreachable,
            };
            const terminated = if (input.takeByte()) |_| true else |err| switch (err) {
                error.EndOfStream => false,
                error.ReadFailed => return error.ReadFailed,
            };
            if (terminated) line.writer.writeByte('\n') catch return error.OutOfMemory;
            const bytes = line.written();
            if (bytes.len == 0) break;
            r.line += 1;
            r.file_hash.update(bytes);
            if (!terminated) return r.fail(.unterminated_record);
            try r.record(bytes);
        }
        if (!r.complete) {
            r.line = 0;
            return r.fail(.incomplete);
        }
        r.line = 0;
        try r.resolveFunctionReferences();
    }

    fn record(r: *Reader, bytes: []const u8) Error!void {
        if (!std.unicode.utf8ValidateSlice(bytes)) return r.fail(.invalid_utf8);
        _ = r.record_arena.reset(.retain_capacity);
        const document = json.parse(r.record_arena.allocator(), bytes) catch |err| return switch (err) {
            error.OutOfMemory => error.OutOfMemory,
            error.Syntax => r.fail(.invalid_json),
            error.IntegerDigits => r.fail(.integer_digits),
            error.Nesting => r.fail(.json_nesting),
            error.DuplicateKey => r.fail(.duplicate_json_field),
        };
        const fields = try r.expectObject(document, "record");
        const kind = get(fields, "kind");
        const is_completion = isString(kind, "complete");
        if (r.header == null) {
            try r.readHeader(fields);
        } else if (r.complete) {
            return r.fail(.record_after_complete);
        } else if (isString(kind, "func")) {
            try r.parseFunction(fields);
        } else if (isString(kind, "unsupported_identity") and r.exportVersion() >= 5) {
            try r.unsupportedIdentity(fields);
        } else if (is_completion) {
            try r.completion(fields);
        } else {
            return r.fail(.record_kind);
        }
        if (!is_completion) r.records_hash.update(bytes);
    }

    fn readHeader(r: *Reader, fields: []const Member) Error!void {
        const version_value = get(fields, "version");
        const header_version: ?u8 = if (version_value) |value| switch (value) {
            .integer => |integer| integer.to(u8),
            else => null,
        } else null;
        if (!isString(get(fields, "kind"), "header") or !isString(get(fields, "schema"), "zig-ownership-export") or
            header_version == null or header_version.? < min_version or header_version.? > max_version)
        {
            return r.fail(.unsupported_header);
        }
        if (!keysEqual(fields, &.{ "kind", "schema", "version", "compiler_build_id", "inputs_sha256", "target", "optimize", "strip" })) {
            return r.fail(.header_fields);
        }
        _ = try r.expectSha256(get(fields, "compiler_build_id"), "compiler_build_id");
        _ = try r.expectSha256(get(fields, "inputs_sha256"), "inputs_sha256");
        const target = try r.expectString(get(fields, "target"), "target");
        _ = try r.expectString(get(fields, "optimize"), "optimize");
        if (get(fields, "strip").? != .bool) return r.fail(.strip_not_bool);
        r.header = .{ .version = header_version.?, .target = try r.internString(target) };
    }

    fn parseFunction(r: *Reader, fields: []const Member) Error!void {
        var binding: ?facts.DefinitionBinding = null;
        var allowed: []const []const u8 = &.{ "kind", "id", "decl", "file", "body", "source_digest" };
        if (r.exportVersion() >= 7) {
            const binding_value = get(fields, "binding") orelse return r.fail(.missing_binding);
            binding = try r.definitionBinding(binding_value);
            allowed = &.{ "kind", "id", "decl", "file", "body", "source_digest", "binding" };
        }
        if (!keysSubset(fields, allowed)) return r.fail(.function_fields);
        const id = try r.internDigest(try r.expectSha256(get(fields, "id"), "function id"));
        const entry = try r.defined.getOrPut(r.gpa, id);
        if (entry.found_existing) return r.fail(.duplicate_function);
        entry.value_ptr.* = @intCast(r.functions.items.len);

        r.indices.clearRetainingCapacity();
        r.references.clearRetainingCapacity();
        const body = try r.parseBody(get(fields, "body"), 0);
        if (body.len == 0) return r.fail(.empty_body);
        if (r.exportVersion() >= 11) {
            var previous: ?u32 = null;
            const tags = r.instructions.items(.tag)[body.start..body.end()];
            const details = r.instructions.items(.detail)[body.start..body.end()];
            for (tags, details) |tag, detail| {
                if (!std.meta.eql(tag, facts.Tag{ .air = .arg })) continue;
                const position = detail.parameter_index;
                if (previous) |before| if (position <= before) return r.fail(.parameter_order);
                previous = position;
            }
        }
        for (r.references.items) |reference| {
            if (!r.indices.contains(reference)) return r.fail(.unresolved_reference);
        }
        const file = try r.expectString(get(fields, "file"), "function file");
        const source_digest_value = get(fields, "source_digest");
        const source_digest: ?facts.DigestId = if (source_digest_value == null or source_digest_value.? == .null)
            null
        else
            try r.internDigest(try r.expectSha256(source_digest_value, "source digest"));
        const declaration = try r.parseDeclaration(get(fields, "decl"), file);
        try r.functions.append(r.gpa, .{
            .identity = .{ .defined = .{ .id = id, .binding = binding } },
            .declaration = declaration,
            .source_file = try r.internString(file),
            .source_digest = source_digest,
            .body = body,
        });
    }

    fn unsupportedIdentity(r: *Reader, fields: []const Member) Error!void {
        if (!keysEqual(fields, &.{ "kind", "decl", "file", "source_digest" })) return r.fail(.unsupported_identity_fields);
        const file = try r.expectString(get(fields, "file"), "function file");
        const declaration = try r.parseDeclaration(get(fields, "decl"), file);
        const source_digest = try r.internDigest(try r.expectSha256(get(fields, "source_digest"), "source digest"));
        try r.functions.append(r.gpa, .{
            .identity = .{ .unsupported_identity = r.line },
            .declaration = declaration,
            .source_file = try r.internString(file),
            .source_digest = source_digest,
            .body = .empty,
        });
    }

    fn completion(r: *Reader, fields: []const Member) Error!void {
        const count = try r.expectIndex(get(fields, "functions"), 0, "function count");
        const expected_count = count.to(u64) orelse return r.fail(.function_count);
        if (r.functions.items.len == 0 or expected_count != r.functions.items.len) return r.fail(.function_count);
        var records_sha256: facts.Sha256 = undefined;
        r.records_hash.final(&records_sha256);
        const expected = std.fmt.bytesToHex(records_sha256, .lower);
        if (!isString(get(fields, "sha256"), &expected)) return r.fail(.footer_digest);
        if (!keysEqual(fields, &.{ "kind", "functions", "sha256" })) return r.fail(.completion_fields);
        r.complete = true;
    }

    fn resolveFunctionReferences(r: *Reader) Error!void {
        for (r.function_references.items) |reference| {
            if (!r.defined.contains(reference.target)) return r.fail(.unresolved_function);
        }
        for (r.function_references.items) |reference| {
            const pointer_type = reference.pointer_type orelse continue;
            const target = r.functions.items[r.defined.get(reference.target).?];
            const binding = target.identity.defined.binding orelse continue;
            const pointer = r.strings.get(pointer_type);
            const signature = removePrefix(pointer[constPointerPrefix(pointer).?..], "noinline ");
            if (!std.mem.eql(u8, removePrefix(r.strings.get(binding.signature), "noinline "), signature)) {
                return r.fail(.table_signature);
            }
        }
    }

    fn parseBody(r: *Reader, value: ?Value, depth: u32) Error!Range {
        const items = switch (value orelse Value.null) {
            .array => |items| items,
            else => return r.fail(.body_not_array),
        };
        if (depth > max_arm_depth) return r.fail(.arm_nesting);
        const start = r.instructions.len;
        try r.instructions.resize(r.gpa, start + items.len);
        for (items, start..) |item, slot| {
            const instruction = try r.parseInstruction(item, depth);
            r.instructions.set(slot, instruction);
        }
        return .{ .start = @intCast(start), .len = @intCast(items.len) };
    }

    fn parseInstruction(r: *Reader, item: Value, depth: u32) Error!facts.Instruction {
        const raw = try r.expectObject(item, "instruction");
        const version = r.exportVersion();
        const tag_value = get(raw, "tag");
        const tag_text: ?[]const u8 = if (tag_value) |value| switch (value) {
            .string => |text| text,
            else => null,
        } else null;
        const labeled_switch = version >= 8 and isText(tag_text, "switch_br") or version >= 18 and isText(tag_text, "loop_switch_br");
        const typed_cast = version >= 8 and (isText(tag_text, "bit_cast") or isText(tag_text, "bit_cast_safe"));
        var extra_field: ?[]const u8 = if (labeled_switch) "switch_cases" else if (typed_cast) "integer_cast" else null;
        if (version >= 10 and tag_value != null and (tag_value.? == .array or tag_value.? == .object)) {
            return r.failField(.unhashable_tag, "instruction tag");
        }
        const field_pointer = version >= 10 and tag_text != null and isFieldTag(tag_text.?);
        if (field_pointer) extra_field = "field_origin";
        const indexed_arg = version >= 11 and isText(tag_text, "arg");
        if (indexed_arg) extra_field = "parameter_index";
        const payload_slot = version >= 12 and isText(tag_text, "errunion_payload_ptr_set");
        if (payload_slot) extra_field = "payload_fields";
        const vector_op = version >= 13 and (isText(tag_text, "cmp_vector") or isText(tag_text, "reduce")) or
            version >= 18 and (isText(tag_text, "cmp_vector_optimized") or isText(tag_text, "reduce_optimized"));
        if (vector_op) extra_field = "vector_operation";
        var alignment_bytes: ?u64 = null;
        if (version >= 14 and isText(tag_text, "alloc")) {
            extra_field = "alignment_bytes";
            alignment_bytes = stackAlignment(raw) orelse return r.fail(.alloc_alignment);
        }
        const compare_exchange = version >= 15 and (isText(tag_text, "cmpxchg_strong") or isText(tag_text, "cmpxchg_weak"));
        if (compare_exchange) extra_field = "atomic_order";
        const union_store = version >= 17 and isText(tag_text, "set_union_tag");
        if (union_store) extra_field = "union_field";
        const projection = version >= 17 and isText(tag_text, "agg_field_val");
        if (projection) extra_field = "union_member";
        if (!instructionKeys(raw, extra_field)) return r.fail(.instruction_fields);

        const number = try r.factsInteger((try r.expectIndex(get(raw, "index"), 0, "instruction index")));
        const index_entry = try r.indices.getOrPut(r.gpa, number);
        if (index_entry.found_existing) return r.fail(.duplicate_index);
        const tag = try r.expectString(get(raw, "tag"), "instruction tag");
        if (std.mem.startsWith(u8, tag, "struct_field_ptr_index_") and !air_tags.isDirectFieldTag(tag)) return r.fail(.field_pointer_tag);
        const result_type_value = get(raw, "result_type").?;
        const result_type_text: ?[]const u8 = switch (result_type_value) {
            .string => |text| text,
            else => null,
        };

        var origin: ?facts.Origin = null;
        const origin_value = get(raw, "origin").?;
        if (origin_value != .null) {
            if (!isString(origin_value, "error_trace_bookkeeping") or !isTraceBookkeepingTag(tag)) return r.fail(.instruction_origin);
            if (std.mem.eql(u8, tag, "err_return_trace") and
                (truthy(get(raw, "operands").?) or truthy(get(raw, "arms").?) or !isText(result_type_text, "*lang.StackTrace")))
            {
                return r.fail(.trace_restore);
            }
            origin = .error_trace_bookkeeping;
        }
        const operand_values = switch (get(raw, "operands").?) {
            .array => |items| items,
            else => return r.fail(.operands_arms_arrays),
        };
        const arm_values = switch (get(raw, "arms").?) {
            .array => |items| items,
            else => return r.fail(.operands_arms_arrays),
        };
        var detail: facts.Detail = .none;
        if (indexed_arg) {
            const parameter_index = try r.expectIndex(get(raw, "parameter_index"), 0, "parameter index");
            if (operand_values.len != 0 or arm_values.len != 0) return r.fail(.parameter_instruction);
            detail = .{ .parameter_index = parameter_index.to(u32) orelse return r.fail(.parameter_instruction) };
        }
        if ((typed_cast or labeled_switch) and operand_values.len != 1) return r.fail(.single_operand);
        const call = isCallTag(tag);
        const operands = try r.reserveOperands(operand_values.len);
        for (operand_values, @as(usize, operands.start).., 0..) |operand_value, slot, position| {
            const operand = try r.parseOperand(operand_value, 0, version >= 6 and call and position == 0);
            r.operands.items[slot] = operand;
        }
        const parsed = r.operands.items[operands.start..operands.end()];

        if (union_store) {
            if (parsed.len != 2 or arm_values.len != 0 or !isText(result_type_text, "void")) return r.fail(.union_tag_store);
            const field_value = get(raw, "union_field").?;
            if (field_value != .null) {
                const field = try r.expectObject(field_value, "union field");
                if (!keysEqual(field, &.{ "index", "type" })) return r.fail(.union_field);
                const field_index = try r.expectIndex(get(field, "index"), 0, "union field index");
                const tag_operand = parsed[1];
                if (field_index.to(u32) == null or (tag_operand.value != .constant and tag_operand.value != .unsupported and tag_operand.value != .integer)) {
                    return r.fail(.union_tag_field);
                }
                if (tag_operand.value == .constant and (tag_operand.value.constant != .integer or tag_operand.type_name == null)) {
                    return r.fail(.union_tag_type);
                }
                detail = .{ .union_field = .{
                    .index = field_index.to(u32).?,
                    .payload_type = try r.internString(try r.expectString(get(field, "type"), "union payload type")),
                } };
            }
        }
        if (projection) {
            const member_value = get(raw, "union_member").?;
            if (member_value != .null) {
                const member: ?i65 = switch (member_value) {
                    .integer => |integer| integer.to(i65),
                    else => null,
                };
                if (member == null or member.? < -(1 << 63) or arm_values.len != 0 or parsed.len != 2 or
                    !isU32Constant(r, parsed[1]))
                {
                    return r.fail(.projected_union_member);
                }
                detail = .{ .union_member = member.? };
            }
        }
        if (compare_exchange) {
            const orders = try r.expectObject(get(raw, "atomic_order").?, "compare-exchange order");
            if (!keysEqual(orders, &.{ "success", "failure" }) or parsed.len != 3 or arm_values.len != 0 or
                result_type_text == null or !std.mem.startsWith(u8, result_type_text.?, "?"))
            {
                return r.fail(.compare_exchange);
            }
            const success = try r.expectString(get(orders, "success"), "compare-exchange success order");
            const failure = try r.expectString(get(orders, "failure"), "compare-exchange failure order");
            const success_order = std.meta.stringToEnum(facts.AtomicOrder, success) orelse return r.fail(.compare_exchange_order);
            const failure_order = std.meta.stringToEnum(facts.AtomicOrder, failure) orelse return r.fail(.compare_exchange_order);
            if (failure_order == .release or failure_order == .acq_rel or @intFromEnum(failure_order) > @intFromEnum(success_order)) {
                return r.fail(.compare_exchange_order);
            }
            detail = .{ .atomic_order = .{ .success = success_order, .failure = failure_order } };
        }
        if (vector_op) {
            const text = try r.expectString(get(raw, "vector_operation"), "vector operation");
            const comparison = std.mem.eql(u8, tag, "cmp_vector") or std.mem.eql(u8, tag, "cmp_vector_optimized");
            const operation = std.meta.stringToEnum(facts.VectorOperation, text) orelse return r.fail(.vector_operation);
            const is_comparison = @intFromEnum(operation) <= @intFromEnum(facts.VectorOperation.gte);
            if (is_comparison != comparison or arm_values.len != 0 or parsed.len != @as(usize, if (comparison) 2 else 1)) {
                return r.fail(.vector_operation);
            }
            detail = .{ .vector_operation = operation };
        }
        if (payload_slot) {
            if (parsed.len != 1 or arm_values.len != 0 or result_type_text == null) return r.fail(.payload_slot);
            const fields_value = get(raw, "payload_fields").?;
            if (fields_value != .null) {
                const count = try r.expectIndex(fields_value, 0, "error union payload field count");
                const fields = count.to(u32) orelse return r.fail(.payload_field_count);
                if (!std.mem.startsWith(u8, result_type_text.?, "*")) return r.fail(.payload_field_count);
                detail = .{ .payload_fields = fields };
            }
        }
        if (origin != null and std.mem.eql(u8, tag, "call_never_tail") and
            (parsed.len != 1 or parsed[0].value != .function or arm_values.len != 0 or !isText(result_type_text, "void")))
        {
            return r.fail(.compiler_error_return_call);
        }
        if ((std.mem.eql(u8, tag, "br") or std.mem.eql(u8, tag, "repeat") or std.mem.eql(u8, tag, "try") or
            version >= 18 and std.mem.eql(u8, tag, "switch_dispatch")) and
            (parsed.len == 0 or parsed[0].value != .ref))
        {
            return r.fail(.branch_reference);
        }
        if (std.mem.startsWith(u8, tag, "call") and parsed.len == 0) return r.fail(.call_callee);
        if (!hasOperandArity(tag, parsed)) return r.fail(.operand_arity);
        if (version >= 19 and (std.mem.eql(u8, tag, "borrow") or std.mem.eql(u8, tag, "lifetime_end")) and
            (parsed.len != 1 or parsed[0].value != .ref or arm_values.len != 0 or
                !(if (std.mem.eql(u8, tag, "lifetime_end"))
                    isText(result_type_text, "void")
                else
                    result_type_text != null and std.mem.startsWith(u8, result_type_text.?, "*"))))
        {
            return r.fail(.lifetime_fact);
        }
        try r.collectReferences(operands);
        if (field_pointer) {
            if (try r.fieldOrigin(get(raw, "field_origin").?, tag, parsed, result_type_text)) |field_origin| {
                detail = .{ .field_origin = field_origin };
            }
        }

        const arms_start = r.bodies.items.len;
        try r.bodies.resize(r.gpa, arms_start + arm_values.len);
        for (arm_values, arms_start..) |arm_value, slot| {
            const arm = try r.parseBody(arm_value, depth + 1);
            r.bodies.items[slot] = arm;
        }
        const source = try r.sourceLocation(get(raw, "source").?);
        const result_type: ?facts.StringId = if (result_type_value == .null)
            null
        else
            try r.internString(try r.expectString(result_type_value, "result type"));
        if (labeled_switch) {
            if (try r.switchCases(get(raw, "switch_cases").?, arm_values.len)) |cases| detail = .{ .switch_cases = cases };
        }
        if (typed_cast) {
            if (try r.integerCast(get(raw, "integer_cast").?)) |cast| detail = .{ .integer_cast = cast };
        }
        if (alignment_bytes) |bytes| detail = .{ .alignment_bytes = bytes };
        return .{
            .number = number,
            .tag = try r.instructionTag(tag),
            .operands = operands,
            .arms = .{ .start = @intCast(arms_start), .len = @intCast(arm_values.len) },
            .source = source,
            .result_type = result_type,
            .origin = origin,
            .detail = detail,
        };
    }

    fn instructionTag(r: *Reader, name: []const u8) Allocator.Error!facts.Tag {
        if (std.meta.stringToEnum(facts.AirTag, name)) |air| return .{ .air = air };
        return .{ .other = try r.internString(name) };
    }

    fn collectReferences(r: *Reader, range: Range) Allocator.Error!void {
        for (range.start..range.end()) |slot| {
            const operand = r.operands.items[slot];
            switch (operand.value) {
                .ref => |number| try r.references.append(r.gpa, number),
                .function => |target| try r.function_references.append(r.gpa, .{ .target = target, .pointer_type = null }),
                .function_table => |table| {
                    for (r.function_pointers.items[table.fields.start..table.fields.end()]) |pointer| {
                        try r.function_references.append(r.gpa, .{ .target = pointer.target, .pointer_type = pointer.pointer_type });
                    }
                },
                .aggregate => |items| try r.collectReferences(items),
                .void_variant, .error_union_payload, .optional, .bitpack => |child| try r.collectReferences(.{ .start = @intFromEnum(child), .len = 1 }),
                .@"union", .slice => |items| try r.collectReferences(items),
                .pointer => |pointer| switch (r.constant_pointers.items[pointer].target) {
                    .operand => |child| try r.collectReferences(.{ .start = @intFromEnum(child), .len = 1 }),
                    .none, .declaration => {},
                },
                .type, .constant, .unsupported, .external, .undefined, .static_address, .@"error", .error_union_error, .byte_slice, .empty_mutable_slice, .float, .integer, .bytes => {},
            }
        }
    }

    fn reserveOperands(r: *Reader, count: usize) Allocator.Error!Range {
        const start = r.operands.items.len;
        try r.operands.resize(r.gpa, start + count);
        return .{ .start = @intCast(start), .len = @intCast(count) };
    }

    fn appendOperand(r: *Reader, operand: facts.Operand) Allocator.Error!facts.OperandId {
        try r.operands.append(r.gpa, operand);
        return @enumFromInt(r.operands.items.len - 1);
    }

    fn parseOperand(r: *Reader, raw_value: Value, depth: u32, external_callee: bool) Error!facts.Operand {
        if (depth > 64) return r.fail(.operand_nesting);
        const fields = try r.expectObject(raw_value, "operand");
        const version = r.exportVersion();
        if (get(fields, "function_table") != null and (version >= 16 or version >= 9 and depth == 0)) {
            return r.functionTable(fields);
        }
        if (external_callee and fields.len == 1 and std.mem.eql(u8, fields[0].key, "external")) {
            const target = try r.expectObject(fields[0].value, "external callee");
            if (!keysEqual(target, &.{ "symbol", "library", "signature", "declaration_sha256" })) return r.fail(.external_callee_fields);
            const symbol = try r.internString(try r.expectString(get(target, "symbol"), "external symbol"));
            const library_value = get(target, "library").?;
            const library: ?facts.StringId = if (library_value == .null) null else try r.internString(try r.expectString(library_value, "external library"));
            const signature = try r.internString(try r.expectString(get(target, "signature"), "external signature"));
            const digest = try r.internDigest(try r.expectSha256(get(target, "declaration_sha256"), "external declaration digest"));
            return .{ .value = .{ .external = .{ .symbol = symbol, .library = library, .signature = signature, .declaration_sha256 = digest } }, .type_name = null };
        }

        var kind: ?OperandKind = null;
        var kind_count: usize = 0;
        var has_type = false;
        for (fields) |member| {
            const member_kind = std.meta.stringToEnum(OperandKind, member.key) orelse continue;
            if (version < 18 and member_kind.isConstant()) continue;
            if (member_kind == .type) {
                has_type = true;
                continue;
            }
            kind = member_kind;
            kind_count += 1;
        }
        const literal_or_constant = kind != null and (kind.?.isLiteral() or kind.? == .constant);
        if (!literal_or_constant and has_type) {
            kind = .type;
            kind_count += 1;
        }
        if (kind_count != 1) return r.fail(.operand_kind);
        const operand_kind = kind.?;
        if (depth > 0 and !operand_kind.isLiteral() and operand_kind != .constant and operand_kind != .unsupported) {
            return r.fail(.aggregate_element);
        }
        const item = get(fields, @tagName(operand_kind)).?;
        if (operand_kind.isLiteral()) return r.parseLiteral(fields, operand_kind, item, depth);

        if (operand_kind == .constant) {
            if (!keysEqual(fields, &.{"constant"}) and !keysEqual(fields, &.{ "constant", "type" })) return r.fail(.operand_fields);
        } else if (fields.len != 1) {
            return r.fail(.operand_fields);
        }
        if (depth > 0 and operand_kind == .constant and get(fields, "type") == null) return r.fail(.aggregate_constant_type);
        return switch (operand_kind) {
            .ref => .{ .value = .{ .ref = try r.factsInteger(try r.expectIndex(item, 0, "reference")) }, .type_name = null },
            .constant => .{
                .value = .{ .constant = switch (item) {
                    .null => .null,
                    .bool => |flag| .{ .bool = flag },
                    .integer => |integer| .{ .integer = try r.factsInteger(integer) },
                    .string => |text| .{ .string = try r.internString(text) },
                    .array, .object => return r.fail(.constant_value),
                } },
                .type_name = if (get(fields, "type")) |type_value| try r.internString(try r.expectString(type_value, "constant type")) else null,
            },
            .function => .{ .value = .{ .function = try r.internDigest(try r.expectSha256(item, "function reference")) }, .type_name = null },
            .type => .{ .value = .{ .type = try r.internString(try r.expectString(item, "type")) }, .type_name = null },
            .unsupported => .{ .value = .{ .unsupported = try r.internString(try r.expectString(item, "unsupported")) }, .type_name = null },
            else => unreachable,
        };
    }

    fn parseLiteral(r: *Reader, fields: []const Member, kind: OperandKind, item: Value, depth: u32) Error!facts.Operand {
        if (!keysEqual(fields, &.{ @tagName(kind), "type" })) return r.fail(.literal_type);
        const type_text = try r.expectString(get(fields, "type"), "operand type");
        const type_name = try r.internString(type_text);
        switch (kind) {
            .void_variant => {
                const tag = try r.parseOperand(item, depth + 1, false);
                if (tag.value == .unsupported or tag.value == .integer) return tag;
                if (tag.value != .constant or tag.value.constant != .integer) return r.fail(.void_variant_tag);
                return .{ .value = .{ .void_variant = try r.appendOperand(tag) }, .type_name = type_name };
            },
            .byte_slice => {
                if (!std.mem.eql(u8, type_text, "[]const u8")) return r.fail(.byte_slice_type);
                const length = try r.expectIndex(item, 0, "byte slice length");
                return .{ .value = .{ .byte_slice = length.to(u64) orelse return r.fail(.byte_slice_length) }, .type_name = type_name };
            },
            .empty_mutable_slice => {
                if (!isOrdinaryMutableSlice(type_text) or !(item == .bool and item.bool)) return r.fail(.empty_mutable_slice);
                return .{ .value = .empty_mutable_slice, .type_name = type_name };
            },
            .@"error" => {
                if (!isErrorSetType(type_text)) return r.fail(.error_type);
                return .{ .value = .{ .@"error" = try r.internString(try r.expectString(item, "error name")) }, .type_name = type_name };
            },
            .error_union => {
                if (std.mem.indexOfScalar(u8, type_text, '!') == null or type_text[0] == '!' or type_text[type_text.len - 1] == '!') {
                    return r.fail(.error_union_type);
                }
                const variant = try r.expectObject(item, "error union");
                if (keysEqual(variant, &.{"error"})) {
                    if (!hasErrorUnionPrefix(type_text)) return r.fail(.error_union_error_set);
                    const name = try r.internString(try r.expectString(variant[0].value, "error name"));
                    return .{ .value = .{ .error_union_error = name }, .type_name = type_name };
                }
                if (!keysEqual(variant, &.{"payload"})) return r.fail(.error_union_variant);
                const payload = try r.parseOperand(variant[0].value, depth + 1, false);
                if (payload.value != .unsupported) {
                    const payload_type = if (payload.type_name) |id| r.strings.get(id) else return r.fail(.error_union_payload_type);
                    if (type_text.len < payload_type.len + 1 or !std.mem.endsWith(u8, type_text, payload_type) or
                        type_text[type_text.len - payload_type.len - 1] != '!')
                    {
                        return r.fail(.error_union_payload_type);
                    }
                    if (!isErrorSetType(type_text[0 .. type_text.len - payload_type.len - 1])) return r.fail(.error_union_payload_error_set);
                }
                return .{ .value = .{ .error_union_payload = try r.appendOperand(payload) }, .type_name = type_name };
            },
            .static_address => {
                if (!std.mem.startsWith(u8, type_text, "*") and !std.mem.startsWith(u8, type_text, "[*")) return r.fail(.static_address_type);
                const address = try r.declarationText(item, null);
                if (!declarationIsOffset(address)) return r.fail(.static_address_offset);
                return .{ .value = .{ .static_address = try r.internString(address) }, .type_name = type_name };
            },
            .undefined => {
                if (!(item == .bool and item.bool)) return r.fail(.undefined_marker);
                return .{ .value = .undefined, .type_name = type_name };
            },
            .aggregate => {
                const items = switch (item) {
                    .array => |items| items,
                    else => return r.fail(.aggregate_elements),
                };
                const elements = try r.reserveOperands(items.len);
                for (items, @as(usize, elements.start)..) |element_value, slot| {
                    const element = try r.parseOperand(element_value, depth + 1, false);
                    r.operands.items[slot] = element;
                }
                return .{ .value = .{ .aggregate = elements }, .type_name = type_name };
            },
            .optional, .float, .integer, .bytes, .@"union", .bitpack, .pointer, .slice => return r.parseConstant(kind, item, type_text, type_name, depth),
            .ref, .type, .constant, .function, .unsupported => unreachable,
        }
    }

    fn parseConstant(r: *Reader, kind: OperandKind, item: Value, type_text: []const u8, type_name: facts.StringId, depth: u32) Error!facts.Operand {
        switch (kind) {
            .float => {
                const bits = try r.expectString(item, "float bits");
                const digits_ok = switch (bits.len) {
                    4, 8, 16, 20, 32 => true,
                    else => false,
                };
                if (!digits_ok) return r.fail(.float_bits);
                for (bits) |byte| if (!std.ascii.isDigit(byte) and !(byte >= 'a' and byte <= 'f')) return r.fail(.float_bits);
                return .{ .value = .{ .float = try r.internString(bits) }, .type_name = type_name };
            },
            .integer => {
                const digits = try r.expectString(item, "large integer");
                if (!isDecimal(digits)) return r.fail(.large_integer);
                const magnitude = if (digits[0] == '-') digits[1..] else digits;
                if (magnitude.len <= 20) {
                    const number = std.fmt.parseInt(i128, digits, 10) catch unreachable;
                    if (number >= std.math.minInt(i64) and number <= std.math.maxInt(u64)) return r.fail(.large_integer);
                }
                return .{ .value = .{ .integer = try r.internString(digits) }, .type_name = type_name };
            },
            .bytes => {
                const length = try r.expectIndex(item, 0, "byte storage length");
                return .{ .value = .{ .bytes = length.to(u64) orelse return r.fail(.byte_storage_length) }, .type_name = type_name };
            },
            .optional => {
                if (!std.mem.startsWith(u8, type_text, "?")) return r.fail(.optional_type);
                const payload = try r.parseOperand(item, depth + 1, false);
                if (payload.value != .unsupported) {
                    const payload_type = if (payload.type_name) |id| r.strings.get(id) else return r.fail(.optional_payload_type);
                    if (!std.mem.eql(u8, payload_type, type_text[1..])) return r.fail(.optional_payload_type);
                }
                return .{ .value = .{ .optional = try r.appendOperand(payload) }, .type_name = type_name };
            },
            .bitpack => {
                const backing = try r.parseOperand(item, depth + 1, false);
                switch (backing.value) {
                    .constant, .integer, .undefined, .unsupported => {},
                    else => return r.fail(.bitpack_backing),
                }
                return .{ .value = .{ .bitpack = try r.appendOperand(backing) }, .type_name = type_name };
            },
            .@"union" => {
                const fields = try r.expectObject(item, "union");
                if (!keysEqual(fields, &.{ "tag", "payload" })) return r.fail(.union_value_fields);
                const tag_value = get(fields, "tag").?;
                const parts = try r.reserveOperands(if (tag_value == .null) 1 else 2);
                const payload = try r.parseOperand(get(fields, "payload").?, depth + 1, false);
                r.operands.items[parts.end() - 1] = payload;
                if (tag_value != .null) {
                    const tag = try r.parseOperand(tag_value, depth + 1, false);
                    r.operands.items[parts.start] = tag;
                }
                return .{ .value = .{ .@"union" = parts }, .type_name = type_name };
            },
            .slice => {
                const fields = try r.expectObject(item, "slice");
                if (!keysEqual(fields, &.{ "pointer", "length" }) or
                    !(std.mem.startsWith(u8, type_text, "[]") or std.mem.startsWith(u8, type_text, "[:")))
                {
                    return r.fail(.slice_value);
                }
                const parts = try r.reserveOperands(2);
                const pointer = try r.parseOperand(get(fields, "pointer").?, depth + 1, false);
                r.operands.items[parts.start] = pointer;
                const length = try r.parseOperand(get(fields, "length").?, depth + 1, false);
                r.operands.items[parts.start + 1] = length;
                const pointer_ok = switch (pointer.value) {
                    .pointer, .undefined, .unsupported => true,
                    else => false,
                };
                const length_ok = switch (length.value) {
                    .constant, .undefined, .unsupported => true,
                    else => false,
                };
                if (!pointer_ok or !length_ok) return r.fail(.slice_parts);
                return .{ .value = .{ .slice = parts }, .type_name = type_name };
            },
            .pointer => return r.constantPointer(item, type_text, type_name, depth),
            else => unreachable,
        }
    }

    fn constantPointer(r: *Reader, item: Value, type_text: []const u8, type_name: facts.StringId, depth: u32) Error!facts.Operand {
        const fields = try r.expectObject(item, "pointer");
        const prefixes = [_][]const u8{ "*", "[*", "?*", "?[*" };
        const typed = for (prefixes) |prefix| {
            if (std.mem.startsWith(u8, type_text, prefix)) break true;
        } else false;
        if (!keysEqual(fields, &.{ "base", "offset" }) or !typed) return r.fail(.pointer_value);
        const offset = (try r.expectIndex(get(fields, "offset"), 0, "pointer offset")).to(u64) orelse return r.fail(.pointer_offset);
        const base_fields = try r.expectObject(get(fields, "base"), "pointer base");
        if (base_fields.len != 1) return r.fail(.pointer_base);
        const base = std.meta.stringToEnum(facts.ConstantPointer.Base, base_fields[0].key) orelse return r.fail(.pointer_base);
        const target_value = base_fields[0].value;
        var pointer: facts.ConstantPointer = .{ .base = base, .target = .none, .index = null, .offset = offset };
        switch (base) {
            .declaration => {
                const declaration = try r.declarationText(target_value, null);
                if (!declarationIsOffset(declaration)) return r.fail(.pointer_declaration_offset);
                pointer.target = .{ .declaration = try r.internString(declaration) };
            },
            .integer => if (!(target_value == .bool and target_value.bool)) return r.fail(.integer_address),
            .anonymous, .comptime_field => pointer.target = .{ .operand = try r.appendOperand(try r.parseOperand(target_value, depth + 1, false)) },
            .error_union_payload, .optional_payload, .field, .element => {
                var parent_value = target_value;
                if (base == .field or base == .element) {
                    const parent = try r.expectObject(target_value, @tagName(base));
                    if (!keysEqual(parent, &.{ "base", "index" })) return r.fail(.pointer_parent);
                    const index = try r.expectIndex(get(parent, "index"), 0, "pointer parent index");
                    pointer.index = index.to(u64) orelse return r.fail(.pointer_parent_index);
                    parent_value = get(parent, "base").?;
                }
                const parent_operand = try r.parseOperand(parent_value, depth + 1, false);
                switch (parent_operand.value) {
                    .pointer, .undefined, .unsupported => {},
                    else => return r.fail(.derived_pointer_base),
                }
                pointer.target = .{ .operand = try r.appendOperand(parent_operand) };
            },
        }
        try r.constant_pointers.append(r.gpa, pointer);
        return .{ .value = .{ .pointer = @intCast(r.constant_pointers.items.len - 1) }, .type_name = type_name };
    }

    fn functionTable(r: *Reader, fields: []const Member) Error!facts.Operand {
        var declaration: ?facts.StringId = null;
        if (r.exportVersion() >= 16) {
            if (get(fields, "declaration")) |declaration_value| {
                const text = try r.declarationText(declaration_value, null);
                if (!declarationIsOffset(text)) return r.fail(.table_declaration_offset);
                declaration = try r.internString(text);
            }
        }
        const expected: []const []const u8 = if (declaration != null) &.{ "function_table", "type", "declaration" } else &.{ "function_table", "type" };
        if (!keysEqual(fields, expected)) return r.fail(.table_fields);
        const entries = switch (get(fields, "function_table").?) {
            .array => |items| items,
            else => return r.fail(.table_empty),
        };
        if (entries.len == 0) return r.fail(.table_empty);
        const start = r.function_pointers.items.len;
        for (entries) |entry| {
            const field = try r.expectObject(entry, "function table field");
            if (!keysEqual(field, &.{ "function", "type" })) return r.fail(.table_field);
            const pointer = try r.expectString(get(field, "type"), "function pointer type");
            const prefix = constPointerPrefix(pointer) orelse return r.fail(.table_function_pointer);
            if (!std.mem.startsWith(u8, removePrefix(pointer[prefix..], "noinline "), "fn (")) return r.fail(.table_function_pointer);
            const target = try r.internDigest(try r.expectSha256(get(field, "function"), "function table target"));
            try r.function_pointers.append(r.gpa, .{ .target = target, .pointer_type = try r.internString(pointer) });
        }
        const pointer_type = try r.expectString(get(fields, "type"), "function table pointer type");
        const prefix = constPointerPrefix(pointer_type) orelse return r.fail(.table_pointer);
        if (prefix == pointer_type.len) return r.fail(.table_pointer);
        const pointer_type_id = try r.internString(pointer_type);
        return .{
            .value = .{ .function_table = .{
                .pointer_type = pointer_type_id,
                .fields = .{ .start = @intCast(start), .len = @intCast(entries.len) },
                .declaration = declaration,
            } },
            .type_name = pointer_type_id,
        };
    }

    fn sourceLocation(r: *Reader, value: Value) Error!?facts.SourceId {
        if (value == .null) return null;
        const fields = try r.expectObject(value, "source");
        var span_fields: std.ArrayList(Member) = .empty;
        for (fields) |member| {
            if (!std.mem.eql(u8, member.key, "context")) try span_fields.append(r.record_arena.allocator(), member);
        }
        const span = try r.sourceSpan(.{ .object = span_fields.items });
        const context = try r.expectObject(get(fields, "context") orelse Value{ .object = &.{} }, "source context");
        if (!keysSubset(context, &.{ "inline_calls", "cleanup" })) return r.fail(.context_fields);
        const inline_values = get(context, "inline_calls") orelse Value{ .array = &.{} };
        const cleanup = get(context, "cleanup") orelse Value{ .bool = false };
        if (inline_values != .array or cleanup != .bool) return r.fail(.context_values);
        const start = r.inline_calls.items.len;
        for (inline_values.array) |site| {
            const inline_span = try r.sourceSpan(site);
            try r.inline_calls.append(r.gpa, inline_span);
        }
        try r.sources.append(r.gpa, .{
            .span = span,
            .inline_calls = .{ .start = @intCast(start), .len = @intCast(inline_values.array.len) },
            .cleanup = cleanup.bool,
        });
        return @enumFromInt(r.sources.items.len - 1);
    }

    fn sourceSpan(r: *Reader, value: Value) Error!facts.SourceSpan {
        const fields = try r.expectObject(value, "source span");
        if (!keysSubset(fields, &.{ "file", "line", "column", "end_line", "end_column" })) return r.fail(.span_fields);
        const file = try r.expectString(get(fields, "file"), "source file");
        const line = try r.expectIndex(get(fields, "line"), 1, "source line");
        const column = try r.expectIndex(get(fields, "column"), 1, "source column");
        var end: ?facts.Position = null;
        if (get(fields, "end_line") != null or get(fields, "end_column") != null) {
            const end_line = try r.expectIndex(get(fields, "end_line"), 1, "source end line");
            const end_column = try r.expectIndex(get(fields, "end_column"), 1, "source end column");
            const order = switch (end_line.order(line)) {
                .eq => end_column.order(column),
                else => |order| order,
            };
            if (order == .lt) return r.fail(.span_order);
            end = .{ .line = try r.factsInteger(end_line), .column = try r.factsInteger(end_column) };
        }
        return .{
            .file = try r.internString(file),
            .start = .{ .line = try r.factsInteger(line), .column = try r.factsInteger(column) },
            .end = end,
        };
    }

    fn integerCast(r: *Reader, value: Value) Error!?facts.IntegerCast {
        if (value == .null) return null;
        const fields = try r.expectObject(value, "integer cast");
        if (!keysEqual(fields, &.{ "bits", "signed" }) or get(fields, "signed").? != .bool) return r.fail(.integer_cast);
        const bits = try r.expectIndex(get(fields, "bits"), 0, "integer cast width");
        return .{ .bits = bits.to(u16) orelse return r.fail(.integer_cast_width), .signed = get(fields, "signed").?.bool };
    }

    fn switchCases(r: *Reader, value: Value, arms: usize) Error!?Range {
        if (value == .null) return null;
        const cases = switch (value) {
            .array => |items| items,
            else => return r.fail(.switch_case_count),
        };
        if (cases.len != arms and cases.len + 1 != arms) return r.fail(.switch_case_count);
        var complete = true;
        const cases_start = r.switch_cases.items.len;
        const first_interval = r.switch_intervals.items.len;
        for (cases) |case| {
            const labels = switch (case) {
                .array => |items| items,
                else => return r.fail(.switch_case_empty),
            };
            if (labels.len == 0) return r.fail(.switch_case_empty);
            const intervals_start = r.switch_intervals.items.len;
            for (labels) |label| {
                var low: Value = label;
                var high: Value = label;
                if (label == .array) {
                    if (label.array.len != 2) return r.fail(.switch_range);
                    low = label.array[0];
                    high = label.array[1];
                }
                if ((low != .null and low != .integer) or (high != .null and high != .integer)) return r.fail(.switch_label);
                if (low == .null or high == .null) {
                    complete = false;
                } else if (low.integer.order(high.integer) == .gt) {
                    return r.fail(.switch_descending);
                } else {
                    try r.switch_intervals.append(r.gpa, .{ .low = try r.factsInteger(low.integer), .high = try r.factsInteger(high.integer) });
                }
            }
            const intervals: Range = .{ .start = @intCast(intervals_start), .len = @intCast(r.switch_intervals.items.len - intervals_start) };
            try r.switch_cases.append(r.gpa, intervals);
        }
        if (!complete) {
            r.switch_cases.shrinkRetainingCapacity(cases_start);
            r.switch_intervals.shrinkRetainingCapacity(first_interval);
            return null;
        }
        return .{ .start = @intCast(cases_start), .len = @intCast(cases.len) };
    }

    fn fieldOrigin(r: *Reader, value: Value, tag: []const u8, operands: []const facts.Operand, result_type: ?[]const u8) Error!?facts.FieldOrigin {
        const direct = std.mem.startsWith(u8, tag, "struct_field_ptr_index_");
        if (operands.len != @as(usize, if (direct) 1 else 2)) return r.fail(.field_pointer_operands);
        var index: u32 = undefined;
        if (direct) {
            index = tag[tag.len - 1] - '0';
        } else {
            if (!isU32Constant(r, operands[1])) return r.fail(.field_pointer_index);
            index = @intCast(operands[1].value.constant.integer.small);
        }
        if (value == .null) return null;
        if (result_type == null or !std.mem.startsWith(u8, result_type.?, "*")) return r.fail(.field_origin_result);
        const origin = try r.expectObject(value, "field origin");
        if (!keysEqual(origin, &.{ "container", "index" }) or get(origin, "index").? != .integer) return r.fail(.field_origin_index);
        const origin_index = get(origin, "index").?.integer.to(u32) orelse return r.fail(.field_origin_index);
        if (origin_index != index) return r.fail(.field_origin_index);
        return .{ .container = try r.internDigest(try r.expectSha256(get(origin, "container"), "field container identity")), .index = index };
    }

    fn definitionBinding(r: *Reader, value: Value) Error!?facts.DefinitionBinding {
        if (value == .null) return null;
        const fields = try r.expectObject(value, "definition binding");
        if (!keysEqual(fields, &.{ "qualified_name", "signature", "declaration_sha256" })) return r.fail(.binding_fields);
        return .{
            .qualified_name = try r.internString(try r.expectString(get(fields, "qualified_name"), "qualified name")),
            .signature = try r.internString(try r.expectString(get(fields, "signature"), "signature")),
            .declaration_sha256 = try r.internDigest(try r.expectSha256(get(fields, "declaration_sha256"), "declaration digest")),
        };
    }

    fn parseDeclaration(r: *Reader, value: ?Value, file: []const u8) Error!facts.StringId {
        return r.internString(try r.declarationText(value, file));
    }

    fn declarationText(r: *Reader, value: ?Value, file: ?[]const u8) Error![]const u8 {
        const text = try r.expectString(value, "declaration");
        if (!isStableDeclaration(text, file)) return r.fail(.invalid_declaration);
        return text;
    }

    fn expectObject(r: *Reader, value: ?Value, field: []const u8) error{InvalidExport}![]const Member {
        return switch (value orelse Value.null) {
            .object => |members| members,
            else => r.failField(.expected_object, field),
        };
    }

    fn expectString(r: *Reader, value: ?Value, field: []const u8) error{InvalidExport}![]const u8 {
        return switch (value orelse Value.null) {
            .string => |text| if (text.len == 0) r.failField(.expected_string, field) else text,
            else => r.failField(.expected_string, field),
        };
    }

    fn expectIndex(r: *Reader, value: ?Value, comptime minimum: u1, field: []const u8) error{InvalidExport}!json.Integer {
        const integer = switch (value orelse Value.null) {
            .integer => |integer| integer,
            else => return r.failField(.expected_index, field),
        };
        if (integer.negative or (minimum == 1 and std.mem.eql(u8, integer.text, "0"))) return r.failField(.expected_index, field);
        return integer;
    }

    fn expectSha256(r: *Reader, value: ?Value, field: []const u8) error{InvalidExport}!facts.Sha256 {
        const text = try r.expectString(value, field);
        if (text.len != 64) return r.failField(.expected_sha256, field);
        for (text) |byte| switch (byte) {
            '0'...'9', 'a'...'f' => {},
            else => return r.failField(.expected_sha256, field),
        };
        var digest: facts.Sha256 = undefined;
        _ = std.fmt.hexToBytes(&digest, text) catch unreachable;
        return digest;
    }

    fn internDigest(r: *Reader, digest: facts.Sha256) Allocator.Error!facts.DigestId {
        return r.digests.intern(r.gpa, digest);
    }

    fn factsInteger(r: *Reader, value: json.Integer) Allocator.Error!facts.Integer {
        if (value.to(i64)) |small| return .{ .small = small };
        return .{ .big = try r.internString(value.text) };
    }
};

const OperandKind = enum {
    ref,
    type,
    constant,
    function,
    unsupported,
    aggregate,
    undefined,
    static_address,
    @"error",
    error_union,
    byte_slice,
    void_variant,
    empty_mutable_slice,
    optional,
    float,
    integer,
    bytes,
    @"union",
    bitpack,
    pointer,
    slice,

    fn isLiteral(kind: OperandKind) bool {
        return switch (kind) {
            .aggregate, .undefined, .static_address, .@"error", .error_union, .byte_slice, .void_variant, .empty_mutable_slice => true,
            .optional, .float, .integer, .bytes, .@"union", .bitpack, .pointer, .slice => true,
            .ref, .type, .constant, .function, .unsupported => false,
        };
    }

    fn isConstant(kind: OperandKind) bool {
        return switch (kind) {
            .optional, .float, .integer, .bytes, .@"union", .bitpack, .pointer, .slice => true,
            else => false,
        };
    }
};

fn isDecimal(text: []const u8) bool {
    const digits = if (std.mem.startsWith(u8, text, "-")) text[1..] else text;
    if (digits.len == 0 or (digits[0] == '0' and digits.len != 1)) return false;
    for (digits) |byte| if (!std.ascii.isDigit(byte)) return false;
    return true;
}

fn get(fields: []const Member, key: []const u8) ?Value {
    for (fields) |member| {
        if (std.mem.eql(u8, member.key, key)) return member.value;
    }
    return null;
}

fn isText(text: ?[]const u8, expected: []const u8) bool {
    return text != null and std.mem.eql(u8, text.?, expected);
}

fn isString(value: ?Value, expected: []const u8) bool {
    const present = value orelse return false;
    return present == .string and std.mem.eql(u8, present.string, expected);
}

fn keysEqual(fields: []const Member, expected: []const []const u8) bool {
    return fields.len == expected.len and keysSubset(fields, expected);
}

fn keysSubset(fields: []const Member, allowed: []const []const u8) bool {
    for (fields) |member| {
        for (allowed) |key| {
            if (std.mem.eql(u8, member.key, key)) break;
        } else return false;
    }
    return true;
}

fn truthy(value: Value) bool {
    return switch (value) {
        .null => false,
        .bool => |flag| flag,
        .integer => |integer| !std.mem.eql(u8, integer.text, "0"),
        .string => |text| text.len != 0,
        .array => |items| items.len != 0,
        .object => |members| members.len != 0,
    };
}

const instruction_keys = [_][]const u8{ "index", "tag", "operands", "arms", "source", "result_type", "origin" };

fn instructionKeys(fields: []const Member, extra_field: ?[]const u8) bool {
    const extra = extra_field orelse return keysEqual(fields, &instruction_keys);
    return fields.len == instruction_keys.len + 1 and keysSubsetWith(fields, &instruction_keys, extra);
}

fn keysSubsetWith(fields: []const Member, allowed: []const []const u8, extra: []const u8) bool {
    for (fields) |member| {
        if (std.mem.eql(u8, member.key, extra)) continue;
        for (allowed) |key| {
            if (std.mem.eql(u8, member.key, key)) break;
        } else return false;
    }
    return true;
}

fn isFieldTag(tag: []const u8) bool {
    const names = [_][]const u8{ "struct_field_ptr", "field_parent_ptr", "struct_field_ptr_index_0", "struct_field_ptr_index_1", "struct_field_ptr_index_2", "struct_field_ptr_index_3" };
    for (names) |name| if (std.mem.eql(u8, tag, name)) return true;
    return false;
}

fn isTraceBookkeepingTag(tag: []const u8) bool {
    const names = [_][]const u8{
        "alloc",                    "struct_field_ptr_index_0", "struct_field_ptr_index_1", "struct_field_ptr_index_2",
        "struct_field_ptr_index_3", "array_to_slice",           "store",                    "store_safe",
        "set_err_return_trace",     "err_return_trace",         "call_never_tail",
    };
    for (names) |name| if (std.mem.eql(u8, tag, name)) return true;
    return false;
}

/// Whether an instruction carries the operands air_tags.minimumOperands gives its
/// tag. One unsupported operand is the exporter's marker for an instruction
/// whose operands it does not serialize, and stands for all of them.
fn hasOperandArity(tag: []const u8, operands: []const facts.Operand) bool {
    if (operands.len == 1 and operands[0].value == .unsupported) return true;
    var count = operands.len;
    if (count != 0 and air_tags.typePrefix(tag) and operands[0].value == .type) count -= 1;
    return count >= air_tags.minimumOperands(tag);
}

fn isCallTag(tag: []const u8) bool {
    const names = [_][]const u8{ "call", "call_always_tail", "call_never_tail", "call_never_inline" };
    for (names) |name| if (std.mem.eql(u8, tag, name)) return true;
    return false;
}

fn stackAlignment(fields: []const Member) ?u64 {
    const alignment_value = get(fields, "alignment_bytes") orelse return null;
    if (alignment_value != .integer) return null;
    const alignment = alignment_value.integer.to(u64) orelse return null;
    if (alignment == 0 or alignment > 1 << 62 or !std.math.isPowerOfTwo(alignment)) return null;
    const operands = get(fields, "operands") orelse return null;
    const arms = get(fields, "arms") orelse return null;
    if (operands != .array or operands.array.len != 0 or arms != .array or arms.array.len != 0) return null;
    const result_type = get(fields, "result_type") orelse return null;
    if (result_type != .string or !std.mem.startsWith(u8, result_type.string, "*")) return null;
    return alignment;
}

fn isU32Constant(r: *const Reader, operand: facts.Operand) bool {
    if (operand.value != .constant or operand.value.constant != .integer) return false;
    const type_name = operand.type_name orelse return false;
    if (!std.mem.eql(u8, r.strings.get(type_name), "u32")) return false;
    return switch (operand.value.constant.integer) {
        .small => |value| value >= 0 and value <= std.math.maxInt(u32),
        .big => false,
    };
}

fn removePrefix(text: []const u8, prefix: []const u8) []const u8 {
    return if (std.mem.startsWith(u8, text, prefix)) text[prefix.len..] else text;
}

/// The length of a match of `^\*(?:align\([0-9]+\) )?const ` at the start of
/// `text`, or null.
fn constPointerPrefix(text: []const u8) ?usize {
    if (!std.mem.startsWith(u8, text, "*")) return null;
    var position: usize = 1;
    if (std.mem.startsWith(u8, text[position..], "align(")) {
        var digits_end = position + "align(".len;
        while (digits_end < text.len and std.ascii.isDigit(text[digits_end])) digits_end += 1;
        if (digits_end > position + "align(".len and std.mem.startsWith(u8, text[digits_end..], ") ")) {
            position = digits_end + ") ".len;
        }
    }
    if (!std.mem.startsWith(u8, text[position..], "const ")) return null;
    return position + "const ".len;
}

fn isErrorSetType(text: []const u8) bool {
    if (std.mem.eql(u8, text, "anyerror") or std.mem.eql(u8, text, "adhoc_inferred_error_set")) return true;
    if (std.mem.startsWith(u8, text, "error{") and std.mem.endsWith(u8, text, "}") and text.len >= "error{}".len) return true;
    const introspection = "@typeInfo(";
    const suffix = ".error_union.error_set";
    return std.mem.startsWith(u8, text, introspection) and std.mem.endsWith(u8, text, suffix) and text.len >= introspection.len + suffix.len;
}

fn hasErrorUnionPrefix(text: []const u8) bool {
    if (std.mem.startsWith(u8, text, "anyerror!") or std.mem.startsWith(u8, text, "adhoc_inferred_error_set!")) return true;
    if (std.mem.startsWith(u8, text, "error{") and std.mem.indexOf(u8, text["error{".len..], "}!") != null) return true;
    const introspection = "@typeInfo(";
    return std.mem.startsWith(u8, text, introspection) and
        std.mem.indexOf(u8, text[introspection.len..], ".error_union.error_set!") != null;
}

fn isOrdinaryMutableSlice(text: []const u8) bool {
    if (!std.mem.startsWith(u8, text, "[]") or text.len == 2) return false;
    const rest = text[2..];
    if (isSpace(firstCodePoint(rest))) return false;
    for ([_][]const u8{ "const", "volatile", "allowzero", "align", "addrspace" }) |keyword| {
        if (std.mem.startsWith(u8, rest, keyword)) {
            const after = rest[keyword.len..];
            if (after.len == 0 or !isWord(firstCodePoint(after))) return false;
        }
    }
    return true;
}

fn declarationIsOffset(declaration_text: []const u8) bool {
    const separator = std.mem.lastIndexOf(u8, declaration_text, "::").?;
    return std.mem.startsWith(u8, declaration_text[separator + 2 ..], "@");
}

/// Whether `text` fully matches the reference reader's stable declaration key
/// `(?:root|test_runner(?:/[A-Za-z0-9_-]+)*|std|dep(?:/[A-Za-z0-9_-]+)+):([^:]+)::(@(?:0|[1-9][0-9]*)|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)`
/// with Python's Unicode `\w`, names `file` when given, has a relative path
/// without empty, `.` or `..` components or backslashes, and does not name a
/// generated `__func_N` function.
fn isStableDeclaration(text: []const u8, file: ?[]const u8) bool {
    const namespace_end = std.mem.indexOfScalar(u8, text, ':') orelse return false;
    if (!isNamespace(text[0..namespace_end])) return false;
    const rest = text[namespace_end + 1 ..];
    const path_end = std.mem.indexOfScalar(u8, rest, ':') orelse return false;
    if (path_end == 0 or !std.mem.startsWith(u8, rest[path_end..], "::")) return false;
    const path = rest[0..path_end];
    const name = rest[path_end + 2 ..];
    if (!isDeclarationName(name)) return false;
    if (file) |expected| if (!std.mem.eql(u8, path, expected)) return false;
    if (std.mem.indexOfScalar(u8, path, '\\') != null) return false;
    var parts = std.mem.splitScalar(u8, path, '/');
    while (parts.next()) |part| {
        if (part.len == 0 or std.mem.eql(u8, part, ".") or std.mem.eql(u8, part, "..")) return false;
    }
    return !namesGeneratedFunction(name);
}

fn isNamespace(text: []const u8) bool {
    if (std.mem.eql(u8, text, "root") or std.mem.eql(u8, text, "std")) return true;
    const segments_start = if (std.mem.startsWith(u8, text, "test_runner"))
        "test_runner".len
    else if (std.mem.startsWith(u8, text, "dep"))
        "dep".len
    else
        return false;
    const segments = text[segments_start..];
    if (segments.len == 0) return segments_start == "test_runner".len;
    if (segments[0] != '/') return false;
    var parts = std.mem.splitScalar(u8, segments[1..], '/');
    while (parts.next()) |part| {
        if (part.len == 0) return false;
        for (part) |byte| switch (byte) {
            'A'...'Z', 'a'...'z', '0'...'9', '_', '-' => {},
            else => return false,
        };
    }
    return true;
}

fn isDeclarationName(name: []const u8) bool {
    if (std.mem.startsWith(u8, name, "@")) {
        const digits = name[1..];
        if (digits.len == 0 or (digits[0] == '0' and digits.len > 1)) return false;
        for (digits) |byte| if (!std.ascii.isDigit(byte)) return false;
        return true;
    }
    var parts = std.mem.splitScalar(u8, name, '.');
    while (parts.next()) |part| {
        if (part.len == 0) return false;
        switch (part[0]) {
            'A'...'Z', 'a'...'z', '_' => {},
            else => return false,
        }
        var position: usize = 1;
        while (position < part.len) {
            const decoded = decodeCodePoint(part[position..]);
            if (!isWord(decoded.point)) return false;
            position += decoded.len;
        }
    }
    return true;
}

fn namesGeneratedFunction(name: []const u8) bool {
    const marker = "__func_";
    var start: usize = 0;
    while (std.mem.indexOfPos(u8, name, start, marker)) |found| {
        var position = found + marker.len;
        const digits_start = position;
        while (position < name.len and std.ascii.isDigit(name[position])) position += 1;
        if (position > digits_start and (position == name.len or name[position] == '.')) return true;
        start = found + 1;
    }
    return false;
}

const CodePoint = struct {
    point: u21,
    len: u3,
};

/// Decodes the first code point of nonempty, well-formed WTF-8.
fn decodeCodePoint(bytes: []const u8) CodePoint {
    const lead = bytes[0];
    if (lead < 0x80) return .{ .point = lead, .len = 1 };
    if (lead < 0xe0) return .{ .point = (@as(u21, lead & 0x1f) << 6) | (bytes[1] & 0x3f), .len = 2 };
    if (lead < 0xf0) return .{ .point = (@as(u21, lead & 0x0f) << 12) | (@as(u21, bytes[1] & 0x3f) << 6) | (bytes[2] & 0x3f), .len = 3 };
    return .{
        .point = (@as(u21, lead & 0x07) << 18) | (@as(u21, bytes[1] & 0x3f) << 12) | (@as(u21, bytes[2] & 0x3f) << 6) | (bytes[3] & 0x3f),
        .len = 4,
    };
}

fn firstCodePoint(bytes: []const u8) u21 {
    return decodeCodePoint(bytes).point;
}

fn inRanges(ranges: []const [2]u21, point: u21) bool {
    var low: usize = 0;
    var high: usize = ranges.len;
    while (low < high) {
        const middle = low + (high - low) / 2;
        if (point < ranges[middle][0]) {
            high = middle;
        } else if (point > ranges[middle][1]) {
            low = middle + 1;
        } else {
            return true;
        }
    }
    return false;
}

/// Python's `re` `\w` for a `str` pattern.
fn isWord(point: u21) bool {
    return inRanges(&unicode_tables.word, point);
}

/// Python's `str.isspace`.
fn isSpace(point: u21) bool {
    return inRanges(&unicode_tables.space, point);
}
