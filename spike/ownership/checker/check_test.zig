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
    \\{"digest":"d09f896ef6da65b715ad45802664ac39fa28ed1c7c1a78a7d0c6ecb0d64f583a","event":"state","flow":"","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":0,"loc":[0,0],"visits":1}
    \\{"digest":"3c3efb9bbf3878625b513a4922398b448941f35e7e93c2a6192446f66de8c252","event":"state","flow":"","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":1,"loc":[3,5,"root:main.zig"],"visits":2}
    \\{"digest":"644140d98d323355ebc0e7809119e1e0cd1e4369a68401e92a17c5c9a494dc60","event":"state","flow":"","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":2,"loc":[4,5,"root:main.zig"],"visits":3}
    \\{"digest":"0dcf26e9171ae1ee977f286ea843a0df502b2bc1b0704bcf32caedbaeca28cb2","event":"state","flow":"","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":3,"loc":[4,5,"root:main.zig"],"visits":4}
    \\{"event":"violation","function":"1111111111111111111111111111111111111111111111111111111111111111","instruction":4,"rule":"R3","spans":[[3,5,"root:main.zig"],[5,5,"root:main.zig"],[5,5,"root:main.zig"]],"visits":5}
    \\{"event":"select","function":"1111111111111111111111111111111111111111111111111111111111111111","in":0,"instruction":null,"out":0,"site":"error-return:1111111111111111111111111111111111111111111111111111111111111111","visits":5}
    \\{"event":"select","function":"1111111111111111111111111111111111111111111111111111111111111111","in":1,"instruction":null,"out":1,"site":"return:1111111111111111111111111111111111111111111111111111111111111111","visits":5}
    \\{"alternatives":1,"contract_instances":[],"contracts":[],"discharged":[],"function":"1111111111111111111111111111111111111111111111111111111111111111","interpreted_instance_count":1,"interpreted_instances":["1111111111111111111111111111111111111111111111111111111111111111"],"iterations":0,"merges":[],"missing":[],"reached_instances":["1111111111111111111111111111111111111111111111111111111111111111"],"requirements":[["live","param:1111111111111111111111111111111111111111111111111111111111111111:0",[],[]]],"trusted_instance_count":0,"trusted_only_instance_count":0,"trusted_only_instances":[],"unproven":[],"unresolved":[],"verdict":"rejected","violations":[["R3",[3,5,"root:main.zig"],[5,5,"root:main.zig"],[5,5,"root:main.zig"]]],"visits":5}
    \\{"digest":"e07bf9e95b5162245f8a0bdb73f1d4ac7404ec1381937d732708246f164e03f1","event":"state","flow":"","function":"2222222222222222222222222222222222222222222222222222222222222222","instruction":0,"loc":[0,0],"visits":1}
    \\{"digest":"b4623ef1f379035d442089d893f39e68ed93979b9c666e1dd3f9343516c8e7ce","event":"state","flow":"","function":"2222222222222222222222222222222222222222222222222222222222222222","instruction":2,"loc":[8,9,"root:main.zig"],"visits":2}
    \\{"digest":"bd432d1d5f1336b1576975a4020e7edd25539ecf6d0bbd8775b33079dcc2bd5d","event":"state","flow":"br:1","function":"2222222222222222222222222222222222222222222222222222222222222222","instruction":3,"loc":[8,5,"root:main.zig"],"visits":3}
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

test "a pointer cast or a store without operands ends the root where the reference raises" {
    var input: std.Io.Reader = .fixed(raising_export);
    var diagnostic: jsonl.Diagnostic = .{};
    var export_facts = try jsonl.read(testing.allocator, &input, &diagnostic);
    defer export_facts.deinit();
    var tables = try value.Tables.init(testing.allocator, &export_facts);
    defer tables.deinit();
    var run = control.Checker.init(testing.allocator, &tables, .{}, null);
    defer run.deinit();
    for (0..export_facts.functions.len) |root| {
        const result = try run.check(@intCast(root));
        try testing.expectEqual(@as(usize, 1), result.unproven.len);
        try testing.expectEqualStrings("port-missing:reference-raises", result.unproven[0]);
    }
}
