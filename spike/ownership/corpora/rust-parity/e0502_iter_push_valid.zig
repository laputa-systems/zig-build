// expect: accepted
// pair: e0502_iter_push_invalid
// property: none
// runtime: clean
const std = @import("std");
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var list: std.ArrayList(u8) = .empty;
    defer list.deinit(a);
    try list.ensureTotalCapacityPrecise(a, 4);
    for (0..4) |i| try list.append(a, @intCast(i));
    const n = list.items.len;
    for (0..n) |i| try list.append(a, list.items[i]);
    std.debug.print("len={d}\n", .{list.items.len});
}
