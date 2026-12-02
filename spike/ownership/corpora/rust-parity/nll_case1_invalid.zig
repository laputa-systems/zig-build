// expect: rejected
// pair: nll_case1_valid
// property: slice used after appends reallocated its list
// runtime: Segmentation fault at address
const std = @import("std");
fn capitalize(slice: []u8) void {
    for (slice) |*c| c.* = std.ascii.toUpper(c.*);
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var list: std.ArrayList(u8) = .empty;
    defer list.deinit(a);
    try list.ensureTotalCapacityPrecise(a, 3);
    try list.appendSlice(a, "abc");
    const slice = list.items[0..];
    try list.append(a, 'd');
    try list.append(a, 'e');
    try list.append(a, 'f');
    capitalize(slice);
    std.debug.print("{s}\n", .{list.items});
}
