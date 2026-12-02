// expect: accepted
// pair: e0502_shared_mut_invalid
// property: none
// runtime: clean
const std = @import("std");
fn show(p: *const u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value: u8 = 1;
    const shared: *const u8 = &value;
    show(shared);
    const mutable = &value;
    mutable.* += 1;
    show(mutable);
}
