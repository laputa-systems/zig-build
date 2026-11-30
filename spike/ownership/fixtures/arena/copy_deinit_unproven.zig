// expect: unproven
// pair: copy_deinit_valid
// property: deinit through a by-value copy of the arena; relating the copy to the original arena slot needs a contract on ArenaAllocator copies
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var arena = std.heap.ArenaAllocator.init(a);
    const p = try arena.allocator().create(u8);
    p.* = 7;
    consume(p);
    var copy = arena;
    std.mem.doNotOptimizeAway(&copy);
    copy.deinit();
}
