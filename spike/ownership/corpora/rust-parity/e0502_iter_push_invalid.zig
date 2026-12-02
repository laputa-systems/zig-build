// expect: rejected
// pair: e0502_iter_push_valid
// property: iteration over a slice whose backing buffer is reallocated by append
// runtime: Segmentation fault at address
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
    for (list.items) |item| try list.append(a, item);
    std.debug.print("len={d}\n", .{list.items.len});
}
