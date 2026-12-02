// expect: rejected
// pair: e0716_block_temporary_valid
// property: pointer into a temporary that its block frees before the pointer is used
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Text = struct {
    buf: []u8,
    fn make(a: std.mem.Allocator) !Text {
        const buf = try a.alloc(u8, 4);
        @memset(buf, 7);
        return Text{ .buf = buf };
    }
    fn first(self: Text) *u8 { return &self.buf[0]; }
    fn deinit(self: Text, a: std.mem.Allocator) void { a.free(self.buf); }
};
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const first = blk: {
        const temp = try Text.make(a);
        defer temp.deinit(a);
        break :blk temp.first();
    };
    consume(first);
}
