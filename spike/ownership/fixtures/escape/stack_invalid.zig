// expect: rejected
// pair: stack_valid
// property: return of stack address
// runtime: invisible: Debug has no stack lifetime tracking
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
noinline fn identity(p: *u8) *u8 { return p; }
noinline fn local() *u8 { var x: u8 = 7; return identity(&x); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    _ = a;
    const p = local();
    consume(p);
}
