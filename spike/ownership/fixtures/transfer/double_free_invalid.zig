// expect: rejected
// pair: double_free_valid
// property: double free after transfer
// runtime: Double free detected
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
fn take(a: std.mem.Allocator, p: *u8) void { a.destroy(p); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{ .never_unmap = true, .retain_metadata = true }) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    p.* = 7;
    take(a, p);
    a.destroy(p);
}
