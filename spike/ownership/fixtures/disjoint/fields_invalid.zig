// expect: rejected
// pair: fields_valid
// property: aliased access after free
// runtime: invisible: Debug does not reliably diagnose a stale pointer read
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    p.* = 1;
    const l = p;
    const r = p;
    a.destroy(l);
    consume(r);
}
