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
    var stmt = try db.prepare("SELECT :a, :b, :c");
    defer stmt.finalize();
    const name = stmt.parameterName(3) orelse return;
    _ = try stmt.step();
    stmt.reset();
    std.debug.print("{s}\n", .{name});
}
