// expect: rejected
// pair: e0713_return_owner_ptr_valid
// property: pointer returned from an owner whose deferred deinit destroys the pointee
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Owner = struct {
    ptr: *u8,
    fn deinit(self: Owner, a: std.mem.Allocator) void { a.destroy(self.ptr); }
};
noinline fn peek(a: std.mem.Allocator, owner: Owner) *u8 {
    defer owner.deinit(a);
    return owner.ptr;
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const ptr = try a.create(u8);
    ptr.* = 7;
    const p = peek(a, Owner{ .ptr = ptr });
    consume(p);
}
