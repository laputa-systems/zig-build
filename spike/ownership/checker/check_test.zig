//! End-to-end check of two roots against the reference. The expected text is
//! what checker/parity/reference.py prints for the same export with --trace 2,
//! each of its root records replaced by the canonical result it carries.

const std = @import("std");
const testing = std.testing;

const jsonl = @import("facts/jsonl.zig");
const value = @import("domain/value.zig");
const control = @import("transfer/control.zig");

const export_text =
    \\{"kind":"header","schema":"zig-ownership-export","version":16,"compiler_build_id":"3333333333333333333333333333333333333333333333333333333333333333","inputs_sha256":"3333333333333333333333333333333333333333333333333333333333333333","target":"x86_64-linux","optimize":"debug","strip":false}
    \\{"kind":"func","id":"1111111111111111111111111111111111111111111111111111111111111111","decl":"root:main.zig::@10","file":"main.zig","binding":{"qualified_name":"main.leak","signature":"fn (**u8) void","declaration_sha256":"4444444444444444444444444444444444444444444444444444444444444444"},"source_digest":null,"body":[{"index":0,"tag":"arg","operands":[],"arms":[],"parameter_index":0,"source":null,"result_type":"**u8","origin":null},{"index":1,"tag":"alloc","operands":[],"arms":[],"alignment_bytes":1,"source":{"file":"root:main.zig","line":3,"column":5},"result_type":"*u8","origin":null},{"index":2,"tag":"dbg_stmt","operands":[],"arms":[],"source":{"file":"root:main.zig","line":4,"column":5},"result_type":"void","origin":null},{"index":3,"tag":"store_safe","operands":[{"ref":0},{"ref":1}],"arms":[],"source":{"file":"root:main.zig","line":4,"column":5},"result_type":"void","origin":null},{"index":4,"tag":"ret_safe","operands":[{"constant":null,"type":"void"}],"arms":[],"source":{"file":"root:main.zig","line":5,"column":5},"result_type":"noreturn","origin":null}]}
    \\{"kind":"func","id":"2222222222222222222222222222222222222222222222222222222222222222","decl":"root:main.zig::@20","file":"main.zig","binding":{"qualified_name":"main.pick","signature":"fn (u32) u64","declaration_sha256":"4444444444444444444444444444444444444444444444444444444444444444"},"source_digest":null,"body":[{"index":0,"tag":"arg","operands":[],"arms":[],"parameter_index":0,"source":null,"result_type":"u32","origin":null},{"index":1,"tag":"block","operands":[],"arms":[[{"index":2,"tag":"int_cast","operands":[{"type":"u64"},{"constant":7,"type":"u32"}],"arms":[],"source":{"file":"root:main.zig","line":8,"column":9},"result_type":"u64","origin":null},{"index":3,"tag":"br","operands":[{"ref":1},{"ref":2}],"arms":[],"source":{"file":"root:main.zig","line":8,"column":5},"result_type":"noreturn","origin":null}]],"source":null,"result_type":"u64","origin":null},{"index":4,"tag":"ret_safe","operands":[{"ref":1}],"arms":[],"source":{"file":"root:main.zig","line":9,"column":5},"result_type":"noreturn","origin":null}]}
    \\{"kind":"complete","functions":2,"sha256":"03fee8e77a6a4bb990a77eba6fad5025002c57991347848cbdc6751620382e5b"}
++ "\n";

const expected =
    \\{"digest":"fea0d6929f340165253c19b359bd1d6478104909a6507bace17eec284210b60d","event":"state","flow":"","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":0,"loc":[0,0],"visits":1}
    \\{"digest":"96d5b37e2ac1c24b7ddef7f1e18eca8ee8976c794f4f4ab1a6427cb2538c9459","event":"state","flow":"","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":1,"loc":[3,5,"root:main.zig"],"visits":2}
    \\{"digest":"d2511038a9c212f562e9a2b1b6bddbef1d8aa058bb67f8685aeea43fadaa9c78","event":"state","flow":"","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":2,"loc":[4,5,"root:main.zig"],"visits":3}
    \\{"digest":"16d832d294f8f8da05da0aefb3fe9d2c6752196db99adb1647e36ebf77513e90","event":"state","flow":"","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":3,"loc":[4,5,"root:main.zig"],"visits":4}
    \\{"event":"violation","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":4,"rule":"R3","spans":[[3,5,"root:main.zig"],[5,5,"root:main.zig"],[5,5,"root:main.zig"]],"visits":5}
    \\{"event":"select","function":"1111111111111111111111111111111111111111111111111111111111111111","in":0,"instruction":null,"out":0,"site":"error-return:1111111111111111111111111111111111111111111111111111111111111111","visits":5}
    \\{"event":"select","function":"1111111111111111111111111111111111111111111111111111111111111111","in":1,"instruction":null,"out":1,"site":"return:1111111111111111111111111111111111111111111111111111111111111111","visits":5}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"1111111111111111111111111111111111111111111111111111111111111111","interpreted_instance_count":1,"interpreted_instances":["1111111111111111111111111111111111111111111111111111111111111111"],"iterations":0,"merges":[],"missing":[],"reached_instances":["1111111111111111111111111111111111111111111111111111111111111111"],"requirements":[["live","param:1111111111111111111111111111111111111111111111111111111111111111:0",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"rejected","violations":[["R3",[3,5,"root:main.zig"],[5,5,"root:main.zig"],[5,5,"root:main.zig"]]],"visits":5}
    \\{"digest":"891803075abcaed16f66fde84bc5e2203d22115664f36114de954a526339fff0","event":"state","flow":"","function":"2222222222222222222222222222222222222222222222222222222222222222","instruction":0,"loc":[0,0],"visits":1}
    \\{"digest":"27a6265f1ecbd400d5ba9bc513fada73c67c4145dba3c9936539c9f31e9ecb7e","event":"state","flow":"","function":"2222222222222222222222222222222222222222222222222222222222222222","instruction":2,"loc":[8,9,"root:main.zig"],"visits":2}
    \\{"digest":"4ccc76009b36df7fa658fde9e48e9d2ea2862a5d2b8e62cb1a1e222bcce2851d","event":"state","flow":"br:1","function":"2222222222222222222222222222222222222222222222222222222222222222","instruction":3,"loc":[8,5,"root:main.zig"],"visits":3}
    \\{"event":"select","function":"2222222222222222222222222222222222222222222222222222222222222222","in":1,"instruction":1,"out":1,"site":"block:2222222222222222222222222222222222222222222222222222222222222222:1","visits":3}
    \\{"event":"select","function":"2222222222222222222222222222222222222222222222222222222222222222","in":0,"instruction":null,"out":0,"site":"error-return:2222222222222222222222222222222222222222222222222222222222222222","visits":4}
    \\{"event":"select","function":"2222222222222222222222222222222222222222222222222222222222222222","in":1,"instruction":null,"out":1,"site":"return:2222222222222222222222222222222222222222222222222222222222222222","visits":4}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"2222222222222222222222222222222222222222222222222222222222222222","interpreted_instance_count":1,"interpreted_instances":["2222222222222222222222222222222222222222222222222222222222222222"],"iterations":0,"merges":[],"missing":[],"reached_instances":["2222222222222222222222222222222222222222222222222222222222222222"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":4}
++ "\n";

test "a stack address stored through a parameter and a folded block value check as the reference does" {
    var input: std.Io.Reader = .fixed(export_text);
    var diagnostic: jsonl.Diagnostic = .{};
    var export_facts = try jsonl.read(testing.allocator, &input, &diagnostic);
    defer export_facts.deinit();
    var tables = try value.Tables.init(testing.allocator, &export_facts);
    defer tables.deinit();
    var out: std.Io.Writer.Allocating = .init(testing.allocator);
    defer out.deinit();
    var run = control.Checker.init(testing.allocator, &tables, .{ .visit_budget = 200_000, .trace = .states }, &out.writer);
    defer run.deinit();
    for (0..export_facts.functions.len) |root| {
        const result = try run.check(@intCast(root));
        try result.writeJson(&tables, &out.writer);
        try out.writer.writeByte('\n');
    }
    try testing.expectEqualStrings(expected, out.written());
}

const raising_export =
    \\{"kind":"header","schema":"zig-ownership-export","version":16,"compiler_build_id":"3333333333333333333333333333333333333333333333333333333333333333","inputs_sha256":"3333333333333333333333333333333333333333333333333333333333333333","target":"x86_64-linux","optimize":"debug","strip":false}
    \\{"kind":"func","id":"7777777777777777777777777777777777777777777777777777777777777777","decl":"root:main.zig::@30","file":"main.zig","binding":{"qualified_name":"main.f","signature":"fn () void","declaration_sha256":"4444444444444444444444444444444444444444444444444444444444444444"},"source_digest":null,"body":[{"index":0,"tag":"ptr_cast","operands":[],"arms":[],"source":{"file":"root:main.zig","line":2,"column":3},"result_type":"*u8","origin":null},{"index":1,"tag":"ret_safe","operands":[{"constant":null,"type":"void"}],"arms":[],"source":{"file":"root:main.zig","line":3,"column":3},"result_type":"noreturn","origin":null}]}
    \\{"kind":"func","id":"8888888888888888888888888888888888888888888888888888888888888888","decl":"root:main.zig::@30","file":"main.zig","binding":{"qualified_name":"main.f","signature":"fn () void","declaration_sha256":"4444444444444444444444444444444444444444444444444444444444444444"},"source_digest":null,"body":[{"index":0,"tag":"store","operands":[],"arms":[],"source":{"file":"root:main.zig","line":2,"column":3},"result_type":"void","origin":null},{"index":1,"tag":"ret_safe","operands":[{"constant":null,"type":"void"}],"arms":[],"source":{"file":"root:main.zig","line":3,"column":3},"result_type":"noreturn","origin":null}]}
    \\{"kind":"complete","functions":2,"sha256":"3cbcbe4562e3d1e5d677a890980039c8dd860abfb65c6d60d4c8b54ff7c5f74c"}
++ "\n";

test "the reader rejects a pointer cast or a store without operands" {
    var input: std.Io.Reader = .fixed(raising_export);
    var diagnostic: jsonl.Diagnostic = .{};
    try testing.expectError(error.InvalidExport, jsonl.read(testing.allocator, &input, &diagnostic));
    try testing.expectEqual(jsonl.Reason.operand_arity, diagnostic.reason);
    try testing.expectEqual(@as(u64, 2), diagnostic.line);
}

/// Checks every root of a synthetic parity export and compares the result
/// lines with what checker/parity/reference.py records for them.
fn expectFixtureResults(export_bytes: []const u8, expected_results: []const u8) !void {
    var input: std.Io.Reader = .fixed(export_bytes);
    var diagnostic: jsonl.Diagnostic = .{};
    var export_facts = try jsonl.read(testing.allocator, &input, &diagnostic);
    defer export_facts.deinit();
    var tables = try value.Tables.init(testing.allocator, &export_facts);
    defer tables.deinit();
    var out: std.Io.Writer.Allocating = .init(testing.allocator);
    defer out.deinit();
    var run = control.Checker.init(testing.allocator, &tables, .{ .visit_budget = 200_000 }, null);
    defer run.deinit();
    for (0..export_facts.functions.len) |root| {
        const result = try run.check(@intCast(root));
        try result.writeJson(&tables, &out.writer);
        try out.writer.writeByte('\n');
    }
    try testing.expectEqualStrings(expected_results, out.written());
}

const branches_results =
    \\{"alternatives":8,"contract_instances":[],"contracts":[],"discharged":[],"function":"a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1","interpreted_instance_count":1,"interpreted_instances":["a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1"],"iterations":0,"merges":["block:a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1:18"],"missing":[],"reached_instances":["a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["merged-alternatives:block:a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1:18"],"unresolved":[],"verdict":"unproven","violations":[],"visits":56}
    \\{"alternatives":2,"contract_instances":[],"contracts":[],"discharged":[],"function":"a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2","interpreted_instance_count":1,"interpreted_instances":["a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2"],"iterations":0,"merges":[],"missing":[],"reached_instances":["a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"rejected","violations":[["R3",[28,5,"root:main.zig"],[46,5,"root:main.zig"],[46,5,"root:main.zig"]]],"visits":13}
    \\{"alternatives":3,"contract_instances":[],"contracts":[],"discharged":[],"function":"a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3","interpreted_instance_count":1,"interpreted_instances":["a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3"],"iterations":0,"merges":[],"missing":[],"reached_instances":["a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"rejected","violations":[["R3",[47,5,"root:main.zig"],[68,5,"root:main.zig"],[68,5,"root:main.zig"]]],"visits":22}
    \\{"alternatives":6,"contract_instances":[],"contracts":[],"discharged":[],"function":"a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4","interpreted_instance_count":1,"interpreted_instances":["a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4"],"iterations":0,"merges":["block:a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4:23"],"missing":[],"reached_instances":["a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["merged-alternatives:block:a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4:23"],"unresolved":[],"verdict":"unproven","violations":[],"visits":47}
++ "\n";

test "the synthetic branches roots check as the reference does" {
    try expectFixtureResults(@embedFile("parity/fixtures/branches.jsonl"), branches_results);
}

const loops_results =
    \\{"alternatives":4,"contract_instances":[],"contracts":[],"discharged":[],"function":"b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1","interpreted_instance_count":1,"interpreted_instances":["b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1"],"iterations":5,"merges":[],"missing":[],"reached_instances":["b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1"],"requirements":[["live","param:b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1b1:0",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"rejected","violations":[["R3",[301,5,"root:main.zig"],[315,5,"root:main.zig"],[315,5,"root:main.zig"]]],"visits":53}
    \\{"alternatives":5,"contract_instances":[],"contracts":[],"discharged":[],"function":"b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2","interpreted_instance_count":1,"interpreted_instances":["b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2"],"iterations":32,"merges":["loop:b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2:40:exit"],"missing":[],"reached_instances":["b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2"],"requirements":[["live","param:b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2:0",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["budget:loop"],"unresolved":[],"verdict":"unproven","violations":[],"visits":2444}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3","interpreted_instance_count":1,"interpreted_instances":["b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3"],"iterations":3,"merges":[],"missing":[],"reached_instances":["b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3b3"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":8}
++ "\n";

test "the synthetic loops roots check as the reference does" {
    try expectFixtureResults(@embedFile("parity/fixtures/loops.jsonl"), loops_results);
}

const memops_results =
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1","interpreted_instance_count":1,"interpreted_instances":["c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1"],"iterations":0,"merges":[],"missing":[],"reached_instances":["c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":6}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2","interpreted_instance_count":1,"interpreted_instances":["c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2"],"iterations":0,"merges":[],"missing":[],"reached_instances":["c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2c2"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["memory-copy"],"unresolved":[],"verdict":"unproven","violations":[],"visits":4}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3","interpreted_instance_count":1,"interpreted_instances":["c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3"],"iterations":0,"merges":[],"missing":[],"reached_instances":["c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3"],"requirements":[["live","param:c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3:0",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"rejected","violations":[["R3",[447,5,"root:main.zig"],[451,5,"root:main.zig"],[451,5,"root:main.zig"]]],"visits":6}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4","interpreted_instance_count":1,"interpreted_instances":["c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4"],"iterations":0,"merges":[],"missing":[],"reached_instances":["c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4"],"requirements":[["live","param:c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4c4:0",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":4}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5","interpreted_instance_count":1,"interpreted_instances":["c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5"],"iterations":0,"merges":[],"missing":[],"reached_instances":["c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5c5"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":5}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6","interpreted_instance_count":1,"interpreted_instances":["c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6"],"iterations":0,"merges":[],"missing":[],"reached_instances":["c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["immutable-storage-write"],"unresolved":[],"verdict":"unproven","violations":[],"visits":4}
++ "\n";

test "the synthetic memops roots check as the reference does" {
    try expectFixtureResults(@embedFile("parity/fixtures/memops.jsonl"), memops_results);
}

const vectors_results =
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1","interpreted_instance_count":1,"interpreted_instances":["d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1"],"iterations":0,"merges":[],"missing":[],"reached_instances":["d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["vector-operands"],"unresolved":[],"verdict":"unproven","violations":[],"visits":4}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2","interpreted_instance_count":1,"interpreted_instances":["d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2"],"iterations":0,"merges":[],"missing":[],"reached_instances":["d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2d2"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":7}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3","interpreted_instance_count":1,"interpreted_instances":["d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3"],"iterations":0,"merges":[],"missing":[],"reached_instances":["d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["unsupported:shuffle_one","vector-operands"],"unresolved":[],"verdict":"unproven","violations":[],"visits":6}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4","interpreted_instance_count":1,"interpreted_instances":["d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4"],"iterations":0,"merges":[],"missing":[],"reached_instances":["d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["vector-operands"],"unresolved":[],"verdict":"unproven","violations":[],"visits":5}
    \\{"alternatives":0,"contract_instances":[],"contracts":[],"discharged":[],"function":"d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5","interpreted_instance_count":1,"interpreted_instances":["d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5"],"iterations":0,"merges":[],"missing":[],"reached_instances":["d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5d5"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["port-missing:integers"],"unresolved":[],"verdict":"unproven","violations":[],"visits":2}
++ "\n";

test "the synthetic vectors roots check as the reference does" {
    try expectFixtureResults(@embedFile("parity/fixtures/vectors.jsonl"), vectors_results);
}

const atomics_results =
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1","interpreted_instance_count":1,"interpreted_instances":["e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1"],"iterations":0,"merges":[],"missing":[],"reached_instances":["e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":6}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2","interpreted_instance_count":1,"interpreted_instances":["e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2"],"iterations":0,"merges":[],"missing":[],"reached_instances":["e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2"],"requirements":[["live","param:e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2e2:0",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"rejected","violations":[["R3",[499,5,"root:main.zig"],[501,5,"root:main.zig"],[501,5,"root:main.zig"]]],"visits":4}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3","interpreted_instance_count":1,"interpreted_instances":["e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3"],"iterations":0,"merges":[],"missing":[],"reached_instances":["e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3e3"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["unsupported:atomic_rmw","unsupported:cmpxchg_strong","unsupported:cmpxchg_weak"],"unresolved":[],"verdict":"unproven","violations":[],"visits":6}
++ "\n";

test "the synthetic atomics roots check as the reference does" {
    try expectFixtureResults(@embedFile("parity/fixtures/atomics.jsonl"), atomics_results);
}

const function_tables_results =
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0","interpreted_instance_count":1,"interpreted_instances":["f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0"],"iterations":0,"merges":[],"missing":[],"reached_instances":["f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":1}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1","interpreted_instance_count":1,"interpreted_instances":["f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1"],"iterations":0,"merges":[],"missing":[],"reached_instances":["f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1f1"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":5}
    \\{"alternatives":2,"contract_instances":[],"contracts":[],"discharged":[],"function":"f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2","interpreted_instance_count":1,"interpreted_instances":["f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2"],"iterations":0,"merges":[],"missing":[],"reached_instances":["f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2f2"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":14}
    \\{"alternatives":8,"contract_instances":[],"contracts":[],"discharged":[],"function":"f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3","interpreted_instance_count":1,"interpreted_instances":["f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3"],"iterations":0,"merges":["block:f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3:22"],"missing":[],"reached_instances":["f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":53}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9","interpreted_instance_count":1,"interpreted_instances":["f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9"],"iterations":0,"merges":[],"missing":[],"reached_instances":["f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9f9"],"requirements":[],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"accepted","violations":[],"visits":1}
++ "\n";

test "the synthetic function_tables roots check as the reference does" {
    try expectFixtureResults(@embedFile("parity/fixtures/function-tables.jsonl"), function_tables_results);
}

const merged_flow_results =
    \\{"alternatives":6,"contract_instances":[],"contracts":[],"discharged":[],"function":"a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7","interpreted_instance_count":1,"interpreted_instances":["a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7"],"iterations":0,"merges":["branch:a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7:11:br:9"],"missing":[],"reached_instances":["a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7"],"requirements":[["live","param:a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7:0",[],[]],["live","param:a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7:4",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["merged-alternatives:branch:a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7a7:11:br:9"],"unresolved":[],"verdict":"unproven","violations":[],"visits":36}
    \\{"alternatives":5,"contract_instances":[],"contracts":[],"discharged":[],"function":"b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2","interpreted_instance_count":1,"interpreted_instances":["b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2"],"iterations":32,"merges":["loop:b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2:40:exit:br:39"],"missing":[],"reached_instances":["b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2"],"requirements":[["live","param:b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2:0",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":["budget:loop"],"unresolved":[],"verdict":"unproven","violations":[],"visits":2444}
++ "\n";

test "the synthetic merged-flow roots check as the reference does" {
    try expectFixtureResults(@embedFile("parity/fixtures/merged-flow.jsonl"), merged_flow_results);
}

test "direct return origins follow the selected actual across reads and writes" {
    var input: std.Io.Reader = .fixed(@embedFile("parity/fixtures/pick.jsonl"));
    var diagnostic: jsonl.Diagnostic = .{};
    var f = try jsonl.read(testing.allocator, &input, &diagnostic);
    defer f.deinit();
    var tables = try value.Tables.init(testing.allocator, &f);
    defer tables.deinit();
    try testing.expectEqual(8, f.functions.len);
    for ([_]bool{ false, true }) |strict| {
        var run = control.Checker.init(testing.allocator, &tables, .{ .strict = strict }, null);
        defer run.deinit();
        for (f.functions, 0..) |function, i| {
            const name = f.string(function.identity.defined.binding.?.qualified_name);
            const result = try run.check(@intCast(i));
            if (std.mem.eql(u8, name, "pick.bad") or std.mem.eql(u8, name, "pick.reuse") or
                std.mem.eql(u8, name, "pick.sparse")) {
                try testing.expectEqual(.rejected, result.verdict);
                try testing.expectEqual(1, result.violations.len);
                try testing.expectEqual(.R3, result.violations[0].rule);
                try testing.expectEqual(1, result.callees.len);
                try testing.expectEqual(0, result.unproven.len);
            } else if (std.mem.eql(u8, name, "pick.good") or std.mem.eql(u8, name, "pick.choose") or
                std.mem.eql(u8, name, "pick.pickAfterEmpty")) {
                try testing.expectEqual(.accepted, result.verdict);
            } else {
                try testing.expectEqual(.accepted, result.verdict);
                const caller = std.mem.eql(u8, name, "pick.effect");
                try testing.expectEqual(@as(usize, @intFromBool(caller)), result.callees.len);
                try testing.expectEqual(@as(u64, if (caller) 12 else 5), result.visits);
            }
        }
    }
}

test "cached effects read current storage and preserve pointer provenance in aggregate returns" {
    var input: std.Io.Reader = .fixed(@embedFile("parity/fixtures/effects.jsonl"));
    var diagnostic: jsonl.Diagnostic = .{};
    var f = try jsonl.read(testing.allocator, &input, &diagnostic);
    defer f.deinit();
    var tables = try value.Tables.init(testing.allocator, &f);
    defer tables.deinit();
    try testing.expectEqual(8, f.functions.len);
    for ([_]bool{ false, true }) |strict| {
        var run = control.Checker.init(testing.allocator, &tables, .{ .strict = strict }, null);
        defer run.deinit();
        for (f.functions, 0..) |function, i| {
            const name = f.string(function.identity.defined.binding.?.qualified_name);
            const result = try run.check(@intCast(i));
            if (std.mem.eql(u8, name, "effects.escaped") or std.mem.eql(u8, name, "effects.expose")) {
                try testing.expectEqual(.rejected, result.verdict);
                try testing.expectEqual(1, result.violations.len);
                try testing.expectEqual(.R3, result.violations[0].rule);
                try testing.expectEqual(1, result.callees.len);
                try testing.expectEqual(0, result.unproven.len);
            } else if (std.mem.eql(u8, name, "effects.uncertain") or std.mem.eql(u8, name, "effects.conditional")) {
                try testing.expectEqual(.unproven, result.verdict);
                try testing.expectEqual(0, result.callees.len);
                try testing.expectEqualStrings(if (std.mem.eql(u8, name, "effects.uncertain"))
                    "port-missing:calls" else "unknown-provenance", result.unproven[0]);
            } else {
                try testing.expectEqual(.accepted, result.verdict);
            }
        }
    }
}
