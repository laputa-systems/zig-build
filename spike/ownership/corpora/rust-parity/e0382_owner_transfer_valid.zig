// expect: accepted
// pair: e0382_owner_transfer_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Owner = struct { ptr: *u8 };
fn release(a: std.mem.Allocator, owner: Owner) void { a.destroy(owner.ptr); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const owner = Owner{ .ptr = try a.create(u8) };
    owner.ptr.* = 5;
    consume(owner.ptr);
    release(a, owner);
}
