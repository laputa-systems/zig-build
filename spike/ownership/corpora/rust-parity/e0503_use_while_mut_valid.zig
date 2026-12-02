// expect: accepted
// pair: e0503_use_while_mut_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value: u8 = 3;
    const sum = value + 1;
    const borrow = &value;
    borrow.* = sum;
    consume(borrow);
}
