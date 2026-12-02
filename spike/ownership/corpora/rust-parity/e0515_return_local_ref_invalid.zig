// expect: rejected
// pair: e0515_return_local_ref_valid
// property: return of the address of a local struct field
// runtime: invisible: Debug has no stack lifetime tracking
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Pair = struct { left: u8, right: u8 };
noinline fn identity(p: *u8) *u8 { return p; }
noinline fn local() *u8 {
    var pair = Pair{ .left = 1, .right = 2 };
    return identity(&pair.right);
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    const p = local();
    consume(p);
}
