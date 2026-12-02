// expect: rejected
// pair: e0597_heap_owner_dropped_valid
// property: use of a heap pointer after the block that owns it freed it
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var borrow: *u8 = undefined;
    {
        const owner = try a.create(u8);
        defer a.destroy(owner);
        owner.* = 5;
        borrow = owner;
    }
    consume(borrow);
}
