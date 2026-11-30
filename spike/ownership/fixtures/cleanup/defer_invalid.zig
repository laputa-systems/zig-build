// expect: rejected
// pair: defer_valid
// property: deferred use after free
// runtime: invisible: Debug does not reliably diagnose a stale pointer read
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    p.* = 7;
    defer consume(p);
    a.destroy(p);
}
