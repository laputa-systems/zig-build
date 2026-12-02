// expect: rejected
// pair: e0503_use_while_mut_valid
// property: strict mode: a variable is read while a live pointer to it is written afterwards
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value: u8 = 3;
    const borrow = &value;
    const sum = value + 1;
    borrow.* = sum;
    consume(borrow);
}
