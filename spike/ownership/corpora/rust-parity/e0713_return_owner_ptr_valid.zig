// expect: accepted
// pair: e0713_return_owner_ptr_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Owner = struct {
    ptr: *u8,
    fn deinit(self: Owner, a: std.mem.Allocator) void { a.destroy(self.ptr); }
};
noinline fn peek(owner: Owner) *u8 {
    return owner.ptr;
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const ptr = try a.create(u8);
    ptr.* = 7;
    const owner = Owner{ .ptr = ptr };
    defer owner.deinit(a);
    const p = peek(owner);
    consume(p);
}
