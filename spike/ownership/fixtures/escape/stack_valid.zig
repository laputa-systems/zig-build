// expect: accepted
// pair: stack_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
fn owned(a: std.mem.Allocator) !*u8 {
    const p = try a.create(u8);
    p.* = 7;
    return p;
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try owned(a);
    consume(p);
    a.destroy(p);
}
