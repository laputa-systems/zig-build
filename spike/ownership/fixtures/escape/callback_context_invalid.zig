// expect: rejected
// pair: callback_context_valid
// property: stack address escapes via callback context
// runtime: invisible: Debug has no stack lifetime tracking
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Context = struct { p: *u8 };
noinline fn set(ctx: *Context) void { var local: u8 = 7; ctx.p = &local; }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    _ = a;
    var spare: u8 = 0;
    var ctx = Context{ .p = &spare };
    const callback: *const fn (*Context) void = &set;
    callback(&ctx);
    consume(ctx.p);
}
