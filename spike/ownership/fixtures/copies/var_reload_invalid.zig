// expect: rejected
// pair: var_reload_valid
// property: use after free through a pointer stored in a var and reloaded
// runtime: Segmentation fault at address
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
    a.destroy(p);
    consume(slot);
}
