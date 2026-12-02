// expect: rejected
// pair: e0505_drop_while_borrowed_valid
// property: field pointer used after its owner was freed
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Box = struct { value: u8 };
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const box = try a.create(Box);
    box.value = 7;
    const borrow = &box.value;
    a.destroy(box);
    consume(borrow);
}
