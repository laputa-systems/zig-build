// expect: rejected
// pair: slice_valid
// property: slice invalidated by append reallocation
// runtime: invisible: Debug does not reliably diagnose a stale pointer read
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var list: std.ArrayList(u8) = .empty;
    defer list.deinit(a);
    try list.append(a, 7);
    const items = list.items;
    for (0..10000) |_| try list.append(a, 8);
    consume(&items[0]);
}
