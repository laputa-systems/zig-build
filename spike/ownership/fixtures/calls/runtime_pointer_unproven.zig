// expect: unproven
// pair: runtime_pointer_valid
// property: the callee is a runtime function pointer, so its effect on the argument needs a contract on the callback type
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
fn keep(p: *u8) void { p.* += 1; }
fn drop(p: *u8) void { p.* -= 1; }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    defer a.destroy(p);
    p.* = 7;
    var f: *const fn (*u8) void = &keep;
    std.mem.doNotOptimizeAway(&f);
    if (p.* == 0) f = &drop;
    f(p);
    consume(p);
}
