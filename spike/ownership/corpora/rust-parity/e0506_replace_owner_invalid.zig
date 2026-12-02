// expect: rejected
// pair: e0506_replace_owner_valid
// property: element pointer used after its owning buffer was replaced and freed
// runtime: invisible: Debug overwrites the freed slot with 0xaa and the bucket stays mapped
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Buffer = struct { data: []u8 };
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var buf = Buffer{ .data = try a.alloc(u8, 4) };
    @memset(buf.data, 7);
    const first = &buf.data[0];
    const next = try a.alloc(u8, 4);
    @memset(next, 8);
    a.free(buf.data);
    buf.data = next;
    consume(first);
    a.free(buf.data);
}
