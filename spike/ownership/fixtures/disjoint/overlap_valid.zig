// expect: accepted
// pair: overlap_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var value = Pair{ .left = 1, .right = 2 };
    const l = &value.left;
    l.* += 1;
    l.* += 1;
    const m = &value.left;
    m.* += 1;
    consume(m);
    consume(&value.right);
}
