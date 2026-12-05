//! The synthetic exports under parity/fixtures, each checked against the
//! text checker/parity/reference.py prints for it with --trace 2, its root
//! records replaced by the canonical results they carry. Each export
//! exercises the rules of one ported family that the captured corpora
//! reach rarely or not at all.

const std = @import("std");
const testing = std.testing;

const jsonl = @import("facts/jsonl.zig");
const value = @import("domain/value.zig");
const control = @import("transfer/control.zig");

const Fixture = struct {
    name: []const u8,
    export_text: []const u8,
    expected: []const u8,
};

const fixtures = [_]Fixture{
    .{ .name = "fields", .export_text = @embedFile("parity/fixtures/fields.jsonl"), .expected = @embedFile("parity/fixtures/fields.expected") },
    .{ .name = "errors", .export_text = @embedFile("parity/fixtures/errors.jsonl"), .expected = @embedFile("parity/fixtures/errors.expected") },
    .{ .name = "unions", .export_text = @embedFile("parity/fixtures/unions.jsonl"), .expected = @embedFile("parity/fixtures/unions.expected") },
    .{ .name = "optionals", .export_text = @embedFile("parity/fixtures/optionals.jsonl"), .expected = @embedFile("parity/fixtures/optionals.expected") },
    .{ .name = "slices", .export_text = @embedFile("parity/fixtures/slices.jsonl"), .expected = @embedFile("parity/fixtures/slices.expected") },
    .{ .name = "scalars", .export_text = @embedFile("parity/fixtures/scalars.jsonl"), .expected = @embedFile("parity/fixtures/scalars.expected") },
};

test "each fixture checks as the reference does" {
    for (fixtures) |fixture| {
        errdefer std.debug.print("fixture {s}\n", .{fixture.name});
        var input: std.Io.Reader = .fixed(fixture.export_text);
        var diagnostic: jsonl.Diagnostic = .{};
        var export_facts = try jsonl.read(testing.allocator, &input, &diagnostic);
        defer export_facts.deinit();
        var tables = try value.Tables.init(testing.allocator, &export_facts);
        defer tables.deinit();
        var out: std.Io.Writer.Allocating = .init(testing.allocator);
        defer out.deinit();
        var run = try control.Checker.init(testing.allocator, &tables, .{ .trace = .states }, &out.writer);
        defer run.deinit();
        for (0..export_facts.functions.len) |root| {
            const result = try run.check(@intCast(root));
            try result.writeJson(&tables, &out.writer);
            try out.writer.writeByte('\n');
        }
        try testing.expectEqualStrings(fixture.expected, out.written());
    }
}
