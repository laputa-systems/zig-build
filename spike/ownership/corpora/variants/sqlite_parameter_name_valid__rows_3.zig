// expect: accepted
// pair: sqlite_parameter_name_invalid
// property: a parameter name borrows the statement across row invalidations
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
    var stmt = try db.prepare("SELECT :name UNION ALL SELECT :name UNION ALL SELECT :name");
    defer stmt.finalize();
    const name = stmt.parameterName(1) orelse return;
    _ = try stmt.step();
    while (try stmt.step()) |_| {}
    stmt.reset();
    std.debug.print("{s}\n", .{name});
}
