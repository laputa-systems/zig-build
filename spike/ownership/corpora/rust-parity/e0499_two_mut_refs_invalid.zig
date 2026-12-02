// expect: rejected
// pair: e0499_two_mut_refs_valid
// property: strict mode: two live pointers to one variable are both written
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value: u8 = 1;
    const first = &value;
    const second = &value;
    first.* += 1;
    second.* += 1;
    first.* += 1;
    consume(first);
}
