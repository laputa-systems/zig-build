// expect: rejected
// pair: e0716_scratch_arena_valid
// property: pointer into a scratch arena used after the arena was torn down
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var first: *u8 = undefined;
    {
        var scratch = std.heap.ArenaAllocator.init(a);
        defer scratch.deinit();
        first = try scratch.allocator().create(u8);
        first.* = 7;
    }
    consume(first);
}
