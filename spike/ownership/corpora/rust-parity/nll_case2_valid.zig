// expect: accepted
// pair: nll_case2_invalid
// property: none
// runtime: clean
const std = @import("std");
fn processOrDefault(map: *std.AutoHashMap(u8, u8), key: u8) !void {
    if (map.getPtr(key)) |value| {
        value.* += 1;
    } else {
        try map.put(key, 0);
    }
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var map = std.AutoHashMap(u8, u8).init(a);
    defer map.deinit();
    try processOrDefault(&map, 1);
    try processOrDefault(&map, 1);
    try processOrDefault(&map, 2);
    std.debug.print("count={d}\n", .{map.count()});
}
