// expect: rejected
// pair: errdefer_valid
// property: escaped alias after errdefer cleanup
// runtime: invisible: Debug does not reliably diagnose a stale pointer read
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
var escaped: ?*u8 = null;
fn make(a: std.mem.Allocator, fail: bool) !*u8 {
    const p = try a.create(u8);
    p.* = 7;
    errdefer a.destroy(p);
    escaped = p;
    if (fail) return error.Failed;
    return p;
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    _ = make(a, true) catch {};
    consume(escaped.?);
}
