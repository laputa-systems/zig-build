// expect: accepted
// pair: var_reload_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    p.* = 7;
    var slot: *u8 = undefined;
    slot = p;
    std.mem.doNotOptimizeAway(&slot);
    consume(slot);
    a.destroy(p);
}
