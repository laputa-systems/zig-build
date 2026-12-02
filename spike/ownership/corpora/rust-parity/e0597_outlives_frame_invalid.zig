// expect: rejected
// pair: e0597_outlives_frame_valid
// property: address of a callee local stored in a caller's struct
// runtime: invisible: Debug has no stack lifetime tracking
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Context = struct { p: *u8 };
noinline fn set(ctx: *Context) void {
    var local: u8 = 7;
    ctx.p = &local;
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var spare: u8 = 0;
    var ctx = Context{ .p = &spare };
    set(&ctx);
    consume(ctx.p);
}
