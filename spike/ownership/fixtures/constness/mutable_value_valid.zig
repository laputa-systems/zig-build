// expect: accepted
// pair: mutable_value_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Map = struct {
    value: *u8,
    fn getPtr(self: *const Map) *u8 { return self.value; }
};
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    p.* = 7;
    const map = Map{ .value = p };
    map.getPtr().* = 8;
    consume(p);
    a.destroy(p);
}
