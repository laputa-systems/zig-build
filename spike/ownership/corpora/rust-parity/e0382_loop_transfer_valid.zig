// expect: accepted
// pair: e0382_loop_transfer_invalid
// property: none
// runtime: clean
const std = @import("std");
fn take(a: std.mem.Allocator, p: *u8) void { a.destroy(p); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{ .never_unmap = true, .retain_metadata = true }) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    for (0..2) |_| {
        const p = try a.create(u8);
        p.* = 5;
        take(a, p);
    }
}
