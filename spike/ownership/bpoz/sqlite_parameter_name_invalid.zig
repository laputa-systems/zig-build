// expect: rejected
// pair: sqlite_parameter_name_valid
// property: a borrowed parameter name becomes invalid when the statement is finalized
// runtime: invisible: SQLite may leave the freed allocation mapped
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
    const name = borrowed: {
        var stmt = try db.prepare("SELECT :name");
        defer stmt.finalize();
        const parameter = stmt.parameterName(1) orelse return;
        _ = try stmt.step();
        stmt.reset();
        break :borrowed parameter;
    };
    std.debug.print("{s}\n", .{name});
}
