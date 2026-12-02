// expect: rejected
// pair: e0515_return_local_slice_valid
// property: return of a slice of a local array
// runtime: invisible: Debug has no stack lifetime tracking
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
noinline fn identity(s: []u8) []u8 { return s; }
noinline fn local() []u8 {
    var buf = [4]u8{ 1, 2, 3, 4 };
    return identity(buf[0..]);
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    const s = local();
    consume(&s[0]);
}
