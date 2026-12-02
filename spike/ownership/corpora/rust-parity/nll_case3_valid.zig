// expect: accepted
// pair: nll_case3_invalid
// property: none
// runtime: clean
const std = @import("std");
fn getDefault(map: *std.AutoHashMap(u8, u8), key: u8) !*u8 {
    if (map.getPtr(key)) |value| return value;
    try map.put(key, 0);
    return map.getPtr(key).?;
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var map = std.AutoHashMap(u8, u8).init(a);
    defer map.deinit();
    const first = try getDefault(&map, 1);
    first.* += 5;
    const again = try getDefault(&map, 1);
    std.debug.print("value={d}\n", .{again.*});
}
