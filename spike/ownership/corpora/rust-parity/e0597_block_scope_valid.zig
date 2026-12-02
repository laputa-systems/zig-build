// expect: accepted
// pair: e0597_block_scope_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var borrow: *u8 = undefined;
    {
        var inner: u8 = 5;
        borrow = &inner;
        consume(borrow);
    }
}
