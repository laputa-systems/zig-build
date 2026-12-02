// expect: rejected
// pair: e0381_uninit_read_valid
// property: read of a local that was never initialized
// runtime: invisible: Debug fills undefined with 0xaa and the read prints it
const std = @import("std");
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    const x: u8 = undefined;
    std.debug.print("value={d}\n", .{x});
}
