// expect: accepted
// pair: nll_case1_invalid
// property: none
// runtime: clean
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
    capitalize(slice);
    try list.append(a, 'd');
    try list.append(a, 'e');
    try list.append(a, 'f');
    std.debug.print("{s}\n", .{list.items});
}
