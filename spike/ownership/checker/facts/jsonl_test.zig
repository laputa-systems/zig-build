const std = @import("std");
const testing = std.testing;
const Allocator = std.mem.Allocator;
const Sha256 = std.crypto.hash.sha2.Sha256;

const facts = @import("../facts.zig");
const jsonl = @import("jsonl.zig");
const canonical = @import("../canonical.zig");

const id_a = "1111111111111111111111111111111111111111111111111111111111111111";
const id_b = "2222222222222222222222222222222222222222222222222222222222222222";
const digest = "3333333333333333333333333333333333333333333333333333333333333333";

fn exportText(gpa: Allocator, version: u8, records: []const []const u8) ![]u8 {
    var out: std.ArrayList(u8) = .empty;
    errdefer out.deinit(gpa);
    try out.print(gpa,
        \\{{"kind":"header","schema":"zig-ownership-export","version":{d},"compiler_build_id":"{s}","inputs_sha256":"{s}","target":"x86_64-linux","optimize":"debug","strip":false}}
        \\
    , .{ version, digest, digest });
    for (records) |record| {
        try out.appendSlice(gpa, record);
        try out.append(gpa, '\n');
    }
    var records_digest: [Sha256.digest_length]u8 = undefined;
    Sha256.hash(out.items, &records_digest, .{});
    try out.print(gpa,
        \\{{"kind":"complete","functions":{d},"sha256":"{s}"}}
        \\
    , .{ records.len, std.fmt.bytesToHex(records_digest, .lower) });
    return out.toOwnedSlice(gpa);
}

fn function(gpa: Allocator, version: u8, id: []const u8, body: []const u8) ![]u8 {
    const binding = if (version >= 7) ",\"binding\":{\"qualified_name\":\"main.f\",\"signature\":\"fn () void\",\"declaration_sha256\":\"" ++ digest ++ "\"}" else "";
    const line = try std.mem.replaceOwned(u8, gpa, body, "\n", " ");
    return std.fmt.allocPrint(gpa, "{{\"kind\":\"func\",\"id\":\"{s}\",\"decl\":\"root:main.zig::f\",\"file\":\"main.zig\"{s},\"body\":{s}}}", .{ id, binding, line });
}

fn instruction(comptime index: []const u8, comptime tag: []const u8, comptime operands: []const u8, comptime extra: []const u8) []const u8 {
    return "{\"index\":" ++ index ++ ",\"tag\":\"" ++ tag ++ "\",\"operands\":" ++ operands ++
        ",\"arms\":[],\"source\":null,\"result_type\":\"*u8\",\"origin\":null" ++ extra ++ "}";
}

/// The operand of a void return: AIR's ret always carries one.
const void_operand = "[{\"constant\":null,\"type\":\"void\"}]";

const Outcome = union(enum) {
    accepted: facts.Facts,
    rejected: jsonl.Diagnostic,
};

fn read(text: []const u8) !Outcome {
    var input: std.Io.Reader = .fixed(text);
    var diagnostic: jsonl.Diagnostic = .{};
    const result = jsonl.read(testing.allocator, &input, &diagnostic) catch |err| switch (err) {
        error.InvalidExport => return .{ .rejected = diagnostic },
        else => return err,
    };
    return .{ .accepted = result };
}

fn readBody(version: u8, body: []const u8) !Outcome {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const text = try exportText(gpa, version, &.{try function(gpa, version, id_a, body)});
    return read(text);
}

fn expectAccepted(outcome: Outcome) !facts.Facts {
    switch (outcome) {
        .accepted => |result| return result,
        .rejected => |diagnostic| {
            std.debug.print("rejected at line {d}: {t} {s}\n", .{ diagnostic.line, diagnostic.reason, diagnostic.field });
            return error.TestUnexpectedResult;
        },
    }
}

fn expectRejected(reason: jsonl.Reason, outcome: Outcome) !void {
    switch (outcome) {
        .accepted => |result| {
            var owned = result;
            owned.deinit();
            return error.TestUnexpectedResult;
        },
        .rejected => |diagnostic| try testing.expectEqual(reason, diagnostic.reason),
    }
}

test "every operand kind reads into the facts IR" {
    const operands =
        \\[{"function":"2222222222222222222222222222222222222222222222222222222222222222"},
        \\ {"ref":0},{"type":"u8"},{"unsupported":"x"},{"constant":null},{"constant":true},{"constant":""},
        \\ {"constant":-12,"type":"i8"},{"constant":1180591620717411303424,"type":"u128"},
        \\ {"aggregate":[{"constant":1,"type":"u8"},{"undefined":true,"type":"u8"},{"unsupported":"y"},
        \\   {"byte_slice":3,"type":"[]const u8"},{"void_variant":{"constant":0,"type":"E"},"type":"U"},
        \\   {"void_variant":{"unsupported":"tag"},"type":"U"},{"error":"Oops","type":"error{Oops}"},
        \\   {"error_union":{"error":"Oops"},"type":"error{Oops}!u8"},
        \\   {"error_union":{"payload":{"constant":1,"type":"u8"}},"type":"anyerror!u8"},
        \\   {"static_address":"root:main.zig::@12","type":"*const u8"},{"empty_mutable_slice":true,"type":"[]u8"},
        \\   {"function_table":[{"function":"2222222222222222222222222222222222222222222222222222222222222222","type":"*const fn () void"}],"type":"*const T"}],
        \\  "type":"S"},
        \\ {"function_table":[{"function":"2222222222222222222222222222222222222222222222222222222222222222","type":"*align(8) const noinline fn () void"}],"type":"*const T","declaration":"root:main.zig::@40"}]
    ;
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const callee = try function(gpa, 17, id_b, "[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]");
    const caller = try function(gpa, 17, id_a, "[" ++ comptime instruction("0", "call", operands, "") ++ "]");
    var result = try expectAccepted(try read(try exportText(gpa, 17, &.{ caller, callee })));
    defer result.deinit();

    try testing.expectEqual(@as(usize, 2), result.functions.len);
    const body = result.functions[0].body;
    const call = result.instructions.get(body.start);
    try testing.expectEqual(facts.Tag{ .air = .call }, call.tag);
    const top = result.operands[call.operands.start..call.operands.end()];
    const expected_top = [_]std.meta.Tag(facts.Operand.Value){ .function, .ref, .type, .unsupported, .constant, .constant, .constant, .constant, .constant, .aggregate, .function_table };
    try testing.expectEqual(expected_top.len, top.len);
    for (expected_top, top) |kind, operand| try testing.expectEqual(kind, std.meta.activeTag(operand.value));
    try testing.expectEqualStrings("1180591620717411303424", result.string(top[8].value.constant.integer.big));
    try testing.expectEqual(facts.Integer{ .small = -12 }, top[7].value.constant.integer);
    try testing.expectEqualStrings("", result.string(top[6].value.constant.string));
    try testing.expectEqual(@as(?facts.StringId, null), top[2].type_name);

    const elements = result.operands[top[9].value.aggregate.start..top[9].value.aggregate.end()];
    const expected_elements = [_]std.meta.Tag(facts.Operand.Value){ .constant, .undefined, .unsupported, .byte_slice, .void_variant, .unsupported, .@"error", .error_union_error, .error_union_payload, .static_address, .empty_mutable_slice, .function_table };
    for (expected_elements, elements) |kind, operand| try testing.expectEqual(kind, std.meta.activeTag(operand.value));
    try testing.expectEqual(@as(?facts.StringId, null), elements[5].type_name);
    try testing.expectEqual(@as(u64, 3), elements[3].value.byte_slice);
    const tag = result.operand(elements[4].value.void_variant);
    try testing.expectEqual(facts.Integer{ .small = 0 }, tag.value.constant.integer);
    const table = top[10].value.function_table;
    try testing.expectEqualStrings("root:main.zig::@40", result.string(table.declaration.?));
    try testing.expectEqual(@as(?facts.StringId, null), elements[11].value.function_table.declaration);
}

const Gate = struct {
    version: u8,
    tag: []const u8,
    operands: []const u8,
    field: []const u8,
    result_type: []const u8 = "*u8",
};

const gates = [_]Gate{
    .{ .version = 8, .tag = "switch_br", .operands = "[{\"ref\":0}]", .field = ",\"switch_cases\":[]" },
    .{ .version = 8, .tag = "bit_cast", .operands = "[{\"ref\":0}]", .field = ",\"integer_cast\":{\"bits\":8,\"signed\":true}" },
    .{ .version = 10, .tag = "struct_field_ptr", .operands = "[{\"ref\":0},{\"constant\":1,\"type\":\"u32\"}]", .field = ",\"field_origin\":{\"container\":\"" ++ digest ++ "\",\"index\":1}" },
    .{ .version = 11, .tag = "arg", .operands = "[]", .field = ",\"parameter_index\":0" },
    .{ .version = 12, .tag = "errunion_payload_ptr_set", .operands = "[{\"ref\":0}]", .field = ",\"payload_fields\":2" },
    .{ .version = 13, .tag = "cmp_vector", .operands = "[{\"ref\":0},{\"ref\":0}]", .field = ",\"vector_operation\":\"lte\"" },
    .{ .version = 14, .tag = "alloc", .operands = "[]", .field = ",\"alignment_bytes\":16" },
    .{ .version = 15, .tag = "cmpxchg_weak", .operands = "[{\"ref\":0},{\"ref\":0},{\"ref\":0}]", .field = ",\"atomic_order\":{\"success\":\"acq_rel\",\"failure\":\"acquire\"}", .result_type = "?u8" },
    .{ .version = 17, .tag = "set_union_tag", .operands = "[{\"ref\":0},{\"constant\":1,\"type\":\"E\"}]", .field = ",\"union_field\":{\"index\":1,\"type\":\"u8\"}", .result_type = "void" },
    .{ .version = 17, .tag = "agg_field_val", .operands = "[{\"ref\":0},{\"constant\":1,\"type\":\"u32\"}]", .field = ",\"union_member\":-9223372036854775808" },
    .{ .version = 18, .tag = "loop_switch_br", .operands = "[{\"ref\":0}]", .field = ",\"switch_cases\":[]" },
    .{ .version = 18, .tag = "cmp_vector_optimized", .operands = "[{\"ref\":0},{\"ref\":0}]", .field = ",\"vector_operation\":\"gt\"" },
    .{ .version = 18, .tag = "reduce_optimized", .operands = "[{\"ref\":0}]", .field = ",\"vector_operation\":\"Mul\"" },
};

fn gatedBody(gpa: Allocator, gate: Gate, with_field: bool) ![]u8 {
    return std.fmt.allocPrint(gpa,
        \\[{{"index":0,"tag":"alloc","operands":[],"arms":[],"source":null,"result_type":"*u8","origin":null{s}}},
        \\ {{"index":1,"tag":"{s}","operands":{s},"arms":[],"source":null,"result_type":"{s}","origin":null{s}}}]
    , .{ if (gate.version > 14 or std.mem.eql(u8, gate.tag, "alloc")) ",\"alignment_bytes\":8" else "", gate.tag, gate.operands, gate.result_type, if (with_field) gate.field else "" });
}

test "each tag-specific field is required from its version and unexpected before it" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    for (gates) |gate| {
        errdefer std.debug.print("gate {s} at version {d}\n", .{ gate.tag, gate.version });
        var result = try expectAccepted(try readBody(gate.version, try gatedBody(gpa, gate, true)));
        const detail = result.instructions.items(.detail)[result.functions[0].body.start + 1];
        result.deinit();
        try testing.expect(detail != .none or std.mem.eql(u8, gate.tag, "switch_br") or std.mem.eql(u8, gate.tag, "loop_switch_br"));
        const missing: jsonl.Reason = if (std.mem.eql(u8, gate.tag, "alloc")) .alloc_alignment else .instruction_fields;
        try expectRejected(missing, try readBody(gate.version, try gatedBody(gpa, gate, false)));
        if (!std.mem.eql(u8, gate.tag, "alloc")) {
            try expectRejected(.instruction_fields, try readBody(gate.version - 1, try gatedBody(gpa, gate, true)));
        }
    }
}

test "header versions outside 4 to 19 are rejected" {
    for ([_]u8{ 3, 20 }) |version| try expectRejected(.unsupported_header, try readBody(version, "[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]"));
    for ([_]u8{ 4, 18, 19 }) |version| {
        var result = try expectAccepted(try readBody(version, "[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]"));
        result.deinit();
    }
}

fn lifetimeBody(comptime borrow_operands: []const u8, comptime borrow_type: []const u8, comptime end_type: []const u8) []const u8 {
    return "[{\"index\":0,\"tag\":\"alloc\",\"operands\":[],\"arms\":[],\"source\":null,\"result_type\":\"*u8\",\"origin\":null,\"alignment_bytes\":1}," ++
        "{\"index\":1,\"tag\":\"borrow\",\"operands\":" ++ borrow_operands ++ ",\"arms\":[],\"source\":null,\"result_type\":" ++ borrow_type ++ ",\"origin\":null}," ++
        "{\"index\":2,\"tag\":\"lifetime_end\",\"operands\":[{\"ref\":0}],\"arms\":[],\"source\":null,\"result_type\":" ++ end_type ++ ",\"origin\":null}," ++
        comptime instruction("3", "ret", void_operand, "") ++ "]";
}

test "version 19 borrow and lifetime_end take one reference and fixed result types" {
    try expectRejected(.lifetime_fact, try readBody(18, comptime lifetimeBody("[{\"ref\":0}]", "\"*u8\"", "\"void\"")));
    var result = try expectAccepted(try readBody(19, comptime lifetimeBody("[{\"ref\":0}]", "\"*u8\"", "\"void\"")));
    result.deinit();
    try expectRejected(.lifetime_fact, try readBody(19, comptime lifetimeBody("[{\"constant\":0,\"type\":\"u8\"}]", "\"*u8\"", "\"void\"")));
    try expectRejected(.lifetime_fact, try readBody(19, comptime lifetimeBody("[{\"ref\":0},{\"ref\":0}]", "\"*u8\"", "\"void\"")));
    try expectRejected(.lifetime_fact, try readBody(19, comptime lifetimeBody("[{\"ref\":0}]", "\"u8\"", "\"void\"")));
    try expectRejected(.lifetime_fact, try readBody(19, comptime lifetimeBody("[{\"ref\":0}]", "\"*u8\"", "\"*u8\"")));
    try expectRejected(.operand_arity, try readBody(19, comptime lifetimeBody("[]", "\"*u8\"", "\"void\"")));
    try expectRejected(.lifetime_fact, try readBody(18, comptime lifetimeBody("[{\"ref\":0},{\"ref\":0}]", "\"u8\"", "\"*u8\"")));
}

const v18_constants =
    \\{"float":"3c00","type":"f16"},{"integer":"18446744073709551616","type":"u128"},{"bytes":3,"type":"[3]u8"},
    \\{"optional":{"constant":1,"type":"u8"},"type":"?u8"},{"bitpack":{"constant":5,"type":"u8"},"type":"Flags"},
    \\{"union":{"tag":null,"payload":{"constant":2,"type":"u8"}},"type":"Choice"},
    \\{"union":{"tag":{"constant":1,"type":"Tag"},"payload":{"float":"00000000","type":"f32"}},"type":"Choice"},
    \\{"pointer":{"base":{"integer":true},"offset":8},"type":"*u8"},
    \\{"pointer":{"base":{"declaration":"root:main.zig::@3"},"offset":0},"type":"*const u8"},
    \\{"pointer":{"base":{"element":{"base":{"pointer":{"base":{"anonymous":{"bytes":2,"type":"[2]u8"}},"offset":0},"type":"*const [2]u8"},"index":1}},"offset":1},"type":"[*]const u8"},
    \\{"slice":{"pointer":{"pointer":{"base":{"integer":true},"offset":16},"type":"[*]u8"},"length":{"constant":0,"type":"usize"}},"type":"[]u8"}
;

test "version 18 constants are read as uninterpreted operands and unknown before it" {
    const body = "[" ++ comptime instruction("0", "ret", "[" ++ v18_constants ++ "]", "") ++ "]";
    var result = try expectAccepted(try readBody(18, body));
    defer result.deinit();
    const operands = result.operands[result.instructions.items(.operands)[result.functions[0].body.start].start..][0..11];
    const kinds = [_][]const u8{ "float", "integer", "bytes", "optional", "bitpack", "union", "union", "pointer", "pointer", "pointer", "slice" };
    for (operands, kinds) |operand, kind| {
        try testing.expectEqualStrings(kind, @tagName(operand.value));
        try testing.expect(operand.uninterpreted());
    }
    try testing.expectEqual(@as(u32, 1), operands[5].value.@"union".len);
    const element = result.constant_pointers[operands[9].value.pointer];
    try testing.expectEqual(facts.ConstantPointer.Base.element, element.base);
    try testing.expectEqual(@as(?u64, 1), element.index);
    try expectRejected(.operand_fields, try readBody(17, "[" ++ comptime instruction("0", "ret", "[{\"float\":\"3c00\",\"type\":\"f16\"}]", "") ++ "]"));
    try expectRejected(.large_integer, try readBody(18, "[" ++ comptime instruction("0", "ret", "[{\"integer\":\"-9223372036854775808\",\"type\":\"i64\"}]", "") ++ "]"));
    try expectRejected(.optional_payload_type, try readBody(18, "[" ++ comptime instruction("0", "ret", "[{\"optional\":{\"constant\":1,\"type\":\"u16\"},\"type\":\"?u8\"}]", "") ++ "]"));
    try expectRejected(.derived_pointer_base, try readBody(18, "[" ++ comptime instruction("0", "ret", "[{\"pointer\":{\"base\":{\"field\":{\"base\":{\"constant\":0,\"type\":\"usize\"},\"index\":0}},\"offset\":0},\"type\":\"*u8\"}]", "") ++ "]"));
}

test "definition bindings are required from version 7 and rejected before it" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const without = "{\"kind\":\"func\",\"id\":\"" ++ id_a ++ "\",\"decl\":\"root:main.zig::f\",\"file\":\"main.zig\",\"body\":[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]}";
    try expectRejected(.missing_binding, try read(try exportText(gpa, 7, &.{without})));
    const with_null = "{\"kind\":\"func\",\"id\":\"" ++ id_a ++ "\",\"decl\":\"root:main.zig::f\",\"file\":\"main.zig\",\"binding\":null,\"body\":[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]}";
    try expectRejected(.function_fields, try read(try exportText(gpa, 6, &.{with_null})));
    var result = try expectAccepted(try read(try exportText(gpa, 7, &.{with_null})));
    defer result.deinit();
    try testing.expectEqual(@as(?facts.DefinitionBinding, null), result.functions[0].identity.defined.binding);
}

test "unsupported identities exist from version 5 and sort after defined functions" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const unsupported = "{\"kind\":\"unsupported_identity\",\"decl\":\"root:main.zig::g\",\"file\":\"main.zig\",\"source_digest\":\"" ++ digest ++ "\"}";
    const defined = try function(gpa, 5, id_a, "[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]");
    try expectRejected(.record_kind, try read(try exportText(gpa, 4, &.{ unsupported, defined })));
    var result = try expectAccepted(try read(try exportText(gpa, 5, &.{ unsupported, defined })));
    defer result.deinit();
    var buffer: facts.FunctionNameBuffer = undefined;
    try testing.expectEqualStrings(id_a, result.functionName(result.functions[0], &buffer));
    try testing.expectEqualStrings("unsupported:2", result.functionName(result.functions[1], &buffer));
    try testing.expectEqual(@as(usize, 0), result.functions[1].body.len);
}

test "external callees exist from version 6 at a call's first operand only" {
    const external = "{\"external\":{\"symbol\":\"write\",\"library\":null,\"signature\":\"fn () void\",\"declaration_sha256\":\"" ++ digest ++ "\"}}";
    try expectRejected(.operand_kind, try readBody(5, "[" ++ comptime instruction("0", "call", "[" ++ external ++ "]", "") ++ "]"));
    try expectRejected(.operand_kind, try readBody(6, "[" ++ comptime instruction("0", "call", "[{\"ref\":0}," ++ external ++ "]", "") ++ "]"));
    try expectRejected(.operand_kind, try readBody(6, "[" ++ comptime instruction("0", "ret", "[" ++ external ++ "]", "") ++ "]"));
    var result = try expectAccepted(try readBody(6, "[" ++ comptime instruction("0", "call_always_tail", "[" ++ external ++ "]", "") ++ "]"));
    defer result.deinit();
    try testing.expectEqual(@as(?facts.StringId, null), result.operands[0].value.external.library);
}

test "function tables are top-level operands from version 9 and nest from version 16" {
    const table = "{\"function_table\":[{\"function\":\"" ++ id_a ++ "\",\"type\":\"*const fn () void\"}],\"type\":\"*const T\"}";
    const top = "[" ++ comptime instruction("0", "ret", "[" ++ table ++ "]", "") ++ "]";
    const nested = "[" ++ comptime instruction("0", "ret", "[{\"aggregate\":[" ++ table ++ "],\"type\":\"S\"}]", "") ++ "]";
    try expectRejected(.operand_fields, try readBody(8, top));
    try expectRejected(.aggregate_element, try readBody(15, nested));
    for ([_][]const u8{ top, nested }) |body| {
        var result = try expectAccepted(try readBody(16, body));
        result.deinit();
    }
    const declared = "[" ++ comptime instruction("0", "ret", "[{\"function_table\":[{\"function\":\"" ++ id_a ++ "\",\"type\":\"*const fn () void\"}],\"type\":\"*const T\",\"declaration\":\"root:main.zig::@3\"}]", "") ++ "]";
    try expectRejected(.table_fields, try readBody(15, declared));
    var result = try expectAccepted(try readBody(16, declared));
    result.deinit();
    const named = "[" ++ comptime instruction("0", "ret", "[{\"function_table\":[{\"function\":\"" ++ id_a ++ "\",\"type\":\"*const fn () void\"}],\"type\":\"*const T\",\"declaration\":\"root:main.zig::f\"}]", "") ++ "]";
    try expectRejected(.table_declaration_offset, try readBody(16, named));
}

test "table targets must exist and agree with the target's signature, ignoring noinline" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const table = "[" ++ comptime instruction("0", "ret", "[{\"function_table\":[{\"function\":\"" ++ id_b ++ "\",\"type\":\"*const noinline fn () void\"}],\"type\":\"*const T\"}]", "") ++ "]";
    const callee = try function(gpa, 17, id_b, "[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]");
    var result = try expectAccepted(try read(try exportText(gpa, 17, &.{ try function(gpa, 17, id_a, table), callee })));
    result.deinit();
    try expectRejected(.unresolved_function, try read(try exportText(gpa, 17, &.{try function(gpa, 17, id_a, table)})));
    const other = "{\"kind\":\"func\",\"id\":\"" ++ id_b ++ "\",\"decl\":\"root:main.zig::g\",\"file\":\"main.zig\",\"binding\":{\"qualified_name\":\"g\",\"signature\":\"fn () u8\",\"declaration_sha256\":\"" ++ digest ++ "\"},\"body\":[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]}";
    try expectRejected(.table_signature, try read(try exportText(gpa, 17, &.{ try function(gpa, 17, id_a, table), other })));
}

test "references resolve across arms and by integer value of any size" {
    const body =
        \\[{"index":1180591620717411303424,"tag":"block","operands":[],"arms":[[{"index":5,"tag":"br","operands":[{"ref":1180591620717411303424},{"constant":null,"type":"void"}],"arms":[],"source":null,"result_type":null,"origin":null}]],"source":null,"result_type":null,"origin":null},
        \\ {"index":6,"tag":"ret","operands":[{"ref":5}],"arms":[],"source":null,"result_type":null,"origin":null}]
    ;
    var result = try expectAccepted(try readBody(17, body));
    defer result.deinit();
    const block = result.instructions.get(result.functions[0].body.start);
    try testing.expectEqual(@as(u32, 1), block.arms.len);
    const arm = result.bodies[block.arms.start];
    try testing.expectEqual(facts.Integer{ .small = 5 }, result.instructions.items(.number)[arm.start]);
    try expectRejected(.unresolved_reference, try readBody(17, "[" ++ comptime instruction("0", "ret", "[{\"ref\":1}]", "") ++ "]"));
    try expectRejected(.duplicate_index, try readBody(17,
        \\[{"index":0,"tag":"block","operands":[],"arms":[[{"index":0,"tag":"unreach","operands":[],"arms":[],"source":null,"result_type":null,"origin":null}]],"source":null,"result_type":null,"origin":null}]
    ));
}

test "parameter indices must increase from version 11" {
    const body = "[" ++ comptime instruction("0", "arg", "[]", ",\"parameter_index\":1") ++ "," ++ instruction("1", "arg", "[]", ",\"parameter_index\":1") ++ "]";
    try expectRejected(.parameter_order, try readBody(11, body));
}

test "declarations follow Python's Unicode word rule and path rules" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const accepted = [_][]const u8{ "root:main.zig::f\u{e9}", "root:main.zig::f\u{660}", "dep/a-b/c:main.zig::@0", "test_runner:main.zig::a.b", "root:main.zig::f__func_1x" };
    const rejected = [_][]const u8{ "root:main.zig::f\u{b7}", "root:main.zig::\u{e9}", "dep:main.zig::f", "root:main.zig::@01", "root:main.zig::f.__func_12", "root:main.zig::a..b" };
    for (accepted) |declaration| {
        const record = try std.fmt.allocPrint(gpa, "{{\"kind\":\"func\",\"id\":\"{s}\",\"decl\":\"{s}\",\"file\":\"main.zig\",\"binding\":null,\"body\":[{s}]}}", .{ id_a, declaration, instruction("0", "ret", void_operand, "") });
        var result = try expectAccepted(try read(try exportText(gpa, 17, &.{record})));
        result.deinit();
    }
    for (rejected) |declaration| {
        const record = try std.fmt.allocPrint(gpa, "{{\"kind\":\"func\",\"id\":\"{s}\",\"decl\":\"{s}\",\"file\":\"main.zig\",\"binding\":null,\"body\":[{s}]}}", .{ id_a, declaration, instruction("0", "ret", void_operand, "") });
        try expectRejected(.invalid_declaration, try read(try exportText(gpa, 17, &.{record})));
    }
}

test "empty mutable slices follow Python's whitespace and word-boundary rules" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const accepted = [_][]const u8{ "[]u8", "[]constx", "[]const\u{e9}", "[]alignment" };
    const rejected = [_][]const u8{ "[]", "[] u8", "[]\u{3000}u8", "[]\u{85}u8", "[]const u8", "[]align(4) u8", "[]volatile" };
    for (accepted ++ rejected, 0..) |slice_type, position| {
        const body = try std.fmt.allocPrint(gpa, "[{{\"index\":0,\"tag\":\"ret\",\"operands\":[{{\"empty_mutable_slice\":true,\"type\":\"{s}\"}}],\"arms\":[],\"source\":null,\"result_type\":null,\"origin\":null}}]", .{slice_type});
        if (position < accepted.len) {
            var result = try expectAccepted(try readBody(17, body));
            result.deinit();
        } else {
            try expectRejected(.empty_mutable_slice, try readBody(17, body));
        }
    }
}

test "arm nesting is bounded at the reference reader's depth" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    for ([_]usize{ jsonl.max_arm_depth, jsonl.max_arm_depth + 1 }) |depth| {
        var body: std.ArrayList(u8) = .empty;
        for (0..depth) |level| try body.print(gpa, "[{{\"index\":{d},\"tag\":\"block\",\"operands\":[],\"arms\":[", .{level + 1});
        try body.appendSlice(gpa, "[" ++ comptime instruction("0", "unreach", "[]", "") ++ "]");
        for (0..depth) |_| try body.appendSlice(gpa, "],\"source\":null,\"result_type\":null,\"origin\":null}]");
        if (depth == jsonl.max_arm_depth) {
            var result = try expectAccepted(try readBody(17, body.items));
            result.deinit();
        } else {
            try expectRejected(.arm_nesting, try readBody(17, body.items));
        }
    }
}

test "export framing: termination, footer digest and count, trailing records" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const valid = try exportText(gpa, 17, &.{try function(gpa, 17, id_a, "[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]")});
    try expectRejected(.unterminated_record, try read(valid[0 .. valid.len - 1]));
    try expectRejected(.incomplete, try read(valid[0 .. std.mem.lastIndexOfScalar(u8, valid[0 .. valid.len - 1], '\n').? + 1]));
    try expectRejected(.record_after_complete, try read(try std.mem.concat(gpa, u8, &.{ valid, valid[0 .. std.mem.indexOfScalar(u8, valid, '\n').? + 1] })));
    try expectRejected(.incomplete, try read(""));
    const wrong_count = try std.mem.replaceOwned(u8, gpa, valid, "\"functions\":1", "\"functions\":2");
    try expectRejected(.function_count, try read(wrong_count));
    const tampered = try std.mem.replaceOwned(u8, gpa, valid, "\"optimize\":\"debug\"", "\"optimize\":\"fast\"");
    try expectRejected(.footer_digest, try read(tampered));
    try expectRejected(.invalid_utf8, try read(try std.mem.replaceOwned(u8, gpa, valid, "main.f", "main.\xff")));
}

test "the canonical digest is independent of record order" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const gpa = arena.allocator();
    const a = try function(gpa, 17, id_a, "[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]");
    const b = try function(gpa, 17, id_b, "[" ++ comptime instruction("0", "ret", void_operand, "") ++ "]");
    var first = try expectAccepted(try read(try exportText(gpa, 17, &.{ a, b })));
    defer first.deinit();
    var second = try expectAccepted(try read(try exportText(gpa, 17, &.{ b, a })));
    defer second.deinit();
    var first_block: std.Io.Writer.Allocating = .init(gpa);
    try canonical.writeFunction(gpa, &first, first.functions[0], &first_block.writer);
    var second_block: std.Io.Writer.Allocating = .init(gpa);
    try canonical.writeFunction(gpa, &second, second.functions[0], &second_block.writer);
    try testing.expectEqualStrings(first_block.written(), second_block.written());
    try testing.expect(!std.mem.eql(u8, &first.export_sha256, &second.export_sha256));
}

test "an instruction with fewer operands than its tag's arity is rejected" {
    const arg = comptime instruction("0", "arg", "[]", "");
    const rejected = [_][]const u8{
        comptime instruction("1", "store", "[{\"ref\":0}]", ""),
        comptime instruction("1", "ptr_cast", "[]", ""),
        comptime instruction("1", "load", "[{\"type\":\"*u8\"}]", ""),
        comptime instruction("1", "memset", "[{\"ref\":0}]", ""),
        comptime instruction("1", "struct_field_val", "[]", ""),
    };
    inline for (rejected) |node| try expectRejected(.operand_arity, try readBody(6, "[" ++ arg ++ "," ++ node ++ "]"));
    const accepted = [_][]const u8{
        comptime instruction("1", "store", "[{\"unsupported\":\"instruction\"}]", ""),
        comptime instruction("1", "load", "[{\"type\":\"*u8\"},{\"ref\":0}]", ""),
        comptime instruction("1", "frobnicate", "[]", ""),
    };
    inline for (accepted) |node| {
        var result = try expectAccepted(try readBody(6, "[" ++ arg ++ "," ++ node ++ "]"));
        result.deinit();
    }
}

test "a struct_field_ptr_index tag beyond 3 is rejected" {
    for ([_][]const u8{ "struct_field_ptr_index_4", "struct_field_ptr_index_", "struct_field_ptr_index_00" }) |tag| {
        var buffer: [256]u8 = undefined;
        const node = try std.fmt.bufPrint(&buffer, "[{{\"index\":0,\"tag\":\"{s}\",\"operands\":[],\"arms\":[],\"source\":null,\"result_type\":\"*u8\",\"origin\":null}}]", .{tag});
        try expectRejected(.field_pointer_tag, try readBody(6, node));
    }
}
