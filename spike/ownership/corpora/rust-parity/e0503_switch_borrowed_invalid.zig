// expect: rejected
// pair: e0503_switch_borrowed_valid
// property: strict mode: a variable is switched on while a live pointer to it is written in the arms
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var state: u8 = 0;
    const borrow = &state;
    switch (state) {
        0 => borrow.* = 1,
        else => borrow.* = 2,
    }
    consume(borrow);
}
