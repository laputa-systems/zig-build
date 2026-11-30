// expect: rejected
// pair: stack_free_valid
// property: free of a stack allocation
// runtime: Invalid free
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var local: u8 = 7;
    consume(&local);
    a.destroy(&local);
}
