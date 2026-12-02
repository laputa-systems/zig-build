// expect: rejected
// pair: e0515_return_holder_valid
// property: return of a struct holding the address of a local
// runtime: invisible: Debug has no stack lifetime tracking
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Holder = struct { p: *u8 };
noinline fn identity(p: *u8) *u8 { return p; }
noinline fn local() Holder {
    var x: u8 = 7;
    return Holder{ .p = identity(&x) };
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    const holder = local();
    consume(holder.p);
}
