// expect: rejected
// pair: mutable_value_valid
// property: mutable pointer returned from const receiver outlives allocation
// runtime: invisible: Debug does not reliably diagnose a stale pointer read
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
    a.destroy(p);
    consume(map.getPtr());
}
