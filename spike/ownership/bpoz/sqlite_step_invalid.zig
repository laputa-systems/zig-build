// expect: rejected
// pair: sqlite_dupe_valid
// property: a borrowed column becomes invalid at the next step
// runtime: invisible: SQLite may reuse the row buffer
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
    var stmt = try db.prepare("SELECT 'first' UNION ALL SELECT 'second'");
    defer stmt.finalize();
    const row = (try stmt.step()) orelse return;
    const value = try row.column(0);
    _ = try stmt.step();
    switch (value) {
        .text => |text| std.debug.print("{s}\n", .{text}),
        else => {},
    }
}
