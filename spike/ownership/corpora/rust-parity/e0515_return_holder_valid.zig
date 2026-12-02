// expect: accepted
// pair: e0515_return_holder_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Holder = struct { p: *u8 };
noinline fn identity(p: *u8) *u8 { return p; }
noinline fn wrap(x: *u8) Holder {
    return Holder{ .p = identity(x) };
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var x: u8 = 7;
    const holder = wrap(&x);
    consume(holder.p);
}
