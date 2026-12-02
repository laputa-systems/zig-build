// expect: accepted
// pair: e0515_return_local_ref_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
noinline fn local() u8 {
    const pair = Pair{ .left = 1, .right = 2 };
    return pair.right;
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value = local();
    consume(&value);
}
