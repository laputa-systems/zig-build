// expect: rejected
// pair: e0502_push_realloc_valid
// property: element pointer invalidated by append reallocation
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var list: std.ArrayList(u8) = .empty;
    defer list.deinit(a);
    try list.append(a, 1);
    const first = &list.items[0];
    for (0..10000) |_| try list.append(a, 2);
    consume(first);
}
