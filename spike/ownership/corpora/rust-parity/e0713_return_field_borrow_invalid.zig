// expect: rejected
// pair: e0713_return_field_borrow_valid
// property: pointer into a buffer returned while a deferred deinit frees the buffer
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Holder = struct {
    buf: []u8,
    fn deinit(self: Holder, a: std.mem.Allocator) void { a.free(self.buf); }
};
noinline fn demo(a: std.mem.Allocator, holder: Holder) *u8 {
    defer holder.deinit(a);
    return &holder.buf[0];
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const buf = try a.alloc(u8, 4);
    @memset(buf, 7);
    const p = demo(a, Holder{ .buf = buf });
    consume(p);
}
