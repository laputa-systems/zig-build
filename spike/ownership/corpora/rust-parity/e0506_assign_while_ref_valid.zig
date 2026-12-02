// expect: accepted
// pair: e0506_assign_while_ref_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value: u8 = 5;
    const borrow = &value;
    consume(borrow);
    value = 6;
    const again = &value;
    consume(again);
}
