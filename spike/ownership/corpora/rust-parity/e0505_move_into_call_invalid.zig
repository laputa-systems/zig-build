// expect: rejected
// pair: e0505_move_into_call_valid
// property: field pointer used after its owner was moved into a freeing callee
// runtime: Segmentation fault at address
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Box = struct { value: u8 };
fn take(a: std.mem.Allocator, box: *Box) void { a.destroy(box); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const box = try a.create(Box);
    box.value = 7;
    const borrow = &box.value;
    take(a, box);
    consume(borrow);
}
