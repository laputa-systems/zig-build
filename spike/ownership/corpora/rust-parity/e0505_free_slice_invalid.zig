// expect: rejected
// pair: e0505_free_slice_valid
// property: element pointer used after its slice was freed
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const items = try a.alloc(u8, 4);
    @memset(items, 7);
    const first = &items[0];
    a.free(items);
    consume(first);
}
