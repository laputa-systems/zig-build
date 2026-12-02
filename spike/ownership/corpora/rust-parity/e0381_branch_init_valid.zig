// expect: accepted
// pair: e0381_branch_init_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
noinline fn enabled() bool { return false; }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var x: u8 = undefined;
    if (enabled()) x = 7 else x = 8;
    consume(&x);
}
