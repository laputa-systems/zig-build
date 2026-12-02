// expect: rejected
// pair: e0506_assign_while_ref_valid
// property: strict mode: a variable is assigned while a live pointer to it is read later
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value: u8 = 5;
    const borrow = &value;
    value = 6;
    consume(borrow);
}
