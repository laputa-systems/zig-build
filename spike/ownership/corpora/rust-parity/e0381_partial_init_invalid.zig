// expect: rejected
// pair: e0381_partial_init_valid
// property: read of a field of a struct whose other field was never initialized
// runtime: invisible: Debug fills undefined with 0xaa and the read prints it
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var pair: Pair = undefined;
    pair.left = 1;
    consume(&pair.left);
    consume(&pair.right);
}
