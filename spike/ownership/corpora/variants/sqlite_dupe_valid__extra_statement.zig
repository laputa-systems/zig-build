// expect: accepted
// pair: sqlite_step_invalid
// property: an owned copy survives stepping and finalizing the statement
// runtime: clean
const std = @import("std");
const sqlite = @import("sqlite");

pub fn main() !void {
    var db = try sqlite.Connection.openMemory(.{});
    exercise(&db) catch |err| {
        try db.close();
        return err;
    };
    try db.close();
}

fn exercise(db: *sqlite.Connection) !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    var owned = copied: {
        var stmt = try db.prepare("SELECT 'first' UNION ALL SELECT 'second'");
        defer stmt.finalize();
        const row = (try stmt.step()) orelse return;
        var copy = try row.dupe(gpa, 0);
        errdefer copy.deinit(gpa);
        _ = try stmt.step();
        var other = try db.prepare("SELECT 2");
        defer other.finalize();
        _ = try other.step();
        break :copied copy;
    };
    defer owned.deinit(gpa);
    switch (owned.value) {
        .text => |text| std.debug.print("{s}\n", .{text}),
        else => {},
    }
}
