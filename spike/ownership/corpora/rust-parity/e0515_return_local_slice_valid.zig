// expect: accepted
// pair: e0515_return_local_slice_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
noinline fn identity(s: []u8) []u8 { return s; }
noinline fn fill(buf: *[4]u8) []u8 {
    buf.* = [4]u8{ 1, 2, 3, 4 };
    return identity(buf[0..]);
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var storage: [4]u8 = undefined;
    const s = fill(&storage);
    consume(&s[0]);
}
