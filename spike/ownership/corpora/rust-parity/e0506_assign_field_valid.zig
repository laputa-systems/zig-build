// expect: accepted
// pair: e0506_assign_field_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var pair = Pair{ .left = 1, .right = 2 };
    const borrow = &pair.left;
    consume(borrow);
    pair.left = 9;
    consume(&pair.left);
    consume(&pair.right);
}
