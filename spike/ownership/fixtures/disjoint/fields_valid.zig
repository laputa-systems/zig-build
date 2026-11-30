// expect: accepted
// pair: dynamic_index_unproven
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    _ = a;
    var value = Pair{ .left = 1, .right = 2 };
    const l = &value.left;
    const r = &value.right;
    l.* += 1;
    r.* += 1;
    l.* += 1;
    consume(l);
}
