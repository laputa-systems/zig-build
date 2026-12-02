// expect: rejected
// pair: e0506_assign_field_valid
// property: strict mode: a field is assigned while a live pointer to it is read later
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var pair = Pair{ .left = 1, .right = 2 };
    const borrow = &pair.left;
    pair.left = 9;
    consume(borrow);
    consume(&pair.right);
}
