// expect: rejected
// pair: slice_valid
// property: use after free through slice
// runtime: invisible: Debug does not reliably diagnose a stale pointer read
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Box = struct { ptr: *u8 };
fn identity(p: *u8) *u8 { return p; }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    p.* = 7;
    const items = [_]*u8{p};
    const slice: []const *u8 = &items;
    a.destroy(p);
    consume(slice[0]);
}
