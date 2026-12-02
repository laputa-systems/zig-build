// expect: accepted
// pair: e0503_switch_borrowed_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var state: u8 = 0;
    const borrow = &state;
    switch (borrow.*) {
        0 => borrow.* = 1,
        else => borrow.* = 2,
    }
    consume(borrow);
}
