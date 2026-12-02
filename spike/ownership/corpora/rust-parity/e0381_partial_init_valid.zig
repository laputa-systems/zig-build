// expect: accepted
// pair: e0381_partial_init_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var pair: Pair = undefined;
    pair.left = 1;
    pair.right = 2;
    consume(&pair.left);
    consume(&pair.right);
}
