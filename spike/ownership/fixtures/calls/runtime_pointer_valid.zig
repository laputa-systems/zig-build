// expect: accepted
// pair: runtime_pointer_unproven
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
fn keep(p: *u8) void { p.* += 1; }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    defer a.destroy(p);
    p.* = 7;
    const f: *const fn (*u8) void = &keep;
    f(p);
    consume(p);
}
