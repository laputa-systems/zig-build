// expect: rejected
// pair: e0597_block_scope_valid
// property: use of the address of a block local after its block ended
// runtime: invisible: Debug has no stack lifetime tracking
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var borrow: *u8 = undefined;
    {
        var inner: u8 = 5;
        borrow = &inner;
    }
    consume(borrow);
}
