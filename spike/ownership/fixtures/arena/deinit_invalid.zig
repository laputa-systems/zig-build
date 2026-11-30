// expect: rejected
// pair: deinit_valid
// property: use after arena deinit
// runtime: invisible: Debug does not reliably diagnose a stale pointer read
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
    arena.deinit();
    consume(p);
}
