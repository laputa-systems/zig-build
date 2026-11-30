// expect: accepted
// pair: callback_context_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Context = struct { p: *u8 };
fn set(ctx: *Context, p: *u8) void { ctx.p = p; }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    p.* = 7;
    var spare: u8 = 0;
    var ctx = Context{ .p = &spare };
    const callback: *const fn (*Context, *u8) void = &set;
    callback(&ctx, p);
    consume(ctx.p);
    a.destroy(p);
}
