// expect: rejected
// pair: e0381_branch_init_valid
// property: read of a local that is initialized on only one branch
// runtime: invisible: Debug fills undefined with 0xaa and the read prints it
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
noinline fn enabled() bool { return false; }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var x: u8 = undefined;
    if (enabled()) x = 7;
    consume(&x);
}
