// expect: rejected
// pair: e0382_loop_transfer_valid
// property: double free after ownership moved in a previous loop iteration
// runtime: Double free detected
const std = @import("std");
fn take(a: std.mem.Allocator, p: *u8) void { a.destroy(p); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{ .never_unmap = true, .retain_metadata = true }) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = try a.create(u8);
    p.* = 5;
    for (0..2) |_| take(a, p);
}
