// expect: accepted
// pair: e0597_outlives_frame_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Context = struct { p: *u8 };
noinline fn set(ctx: *Context, p: *u8) void {
    ctx.p = p;
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var spare: u8 = 0;
    var ctx = Context{ .p = &spare };
    var local: u8 = 7;
    set(&ctx, &local);
    consume(ctx.p);
}
