// expect: rejected
// pair: overlap_valid
// property: strict mode: a write through one pointer to a field suspends another live pointer to the same field, which is then used
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var value = Pair{ .left = 1, .right = 2 };
    const l = &value.left;
    const m = &value.left;
    l.* += 1;
    m.* += 1;
    l.* += 1;
    consume(l);
    consume(&value.right);
}
