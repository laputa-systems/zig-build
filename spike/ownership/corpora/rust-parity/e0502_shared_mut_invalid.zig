// expect: rejected
// pair: e0502_shared_mut_valid
// property: strict mode: a write through one pointer while a const pointer to the same variable is read later
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
const std = @import("std");
fn show(p: *const u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var value: u8 = 1;
    const shared: *const u8 = &value;
    const mutable = &value;
    mutable.* += 1;
    show(shared);
}
