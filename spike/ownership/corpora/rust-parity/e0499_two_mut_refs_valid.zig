// expect: accepted
// pair: e0499_two_mut_refs_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value: u8 = 1;
    const first = &value;
    first.* += 1;
    first.* += 1;
    const second = &value;
    second.* += 1;
    consume(second);
}
