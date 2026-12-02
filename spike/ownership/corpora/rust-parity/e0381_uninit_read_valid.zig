// expect: accepted
// pair: e0381_uninit_read_invalid
// property: none
// runtime: clean
const std = @import("std");
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var x: u8 = undefined;
    x = 7;
    std.debug.print("value={d}\n", .{x});
}
