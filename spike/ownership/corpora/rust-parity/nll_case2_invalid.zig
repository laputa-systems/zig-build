// expect: rejected
// pair: nll_case2_valid
// property: map value pointer used after inserts rehashed the map
// runtime: Segmentation fault at address
const std = @import("std");
fn processOrDefault(map: *std.AutoHashMap(u8, u8), key: u8) !void {
    if (map.getPtr(key)) |value| {
        for (0..64) |i| try map.put(@intCast(128 + i), 0);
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
    std.debug.print("count={d}\n", .{map.count()});
}
