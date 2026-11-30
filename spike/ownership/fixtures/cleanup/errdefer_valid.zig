// expect: accepted
// pair: errdefer_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
fn make(a: std.mem.Allocator, fail: bool) !*u8 {
    const p = try a.create(u8);
    p.* = 7;
    errdefer a.destroy(p);
    if (fail) return error.Failed;
    return p;
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = make(a, true) catch |err| switch (err) {
        error.Failed => return,
        else => return err,
    };
    consume(p);
    a.destroy(p);
}
