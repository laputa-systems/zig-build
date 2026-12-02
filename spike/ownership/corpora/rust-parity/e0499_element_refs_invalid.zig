// expect: rejected
// pair: e0499_element_refs_valid
// property: strict mode: two live pointers to one list element are both written
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    var list: std.ArrayList(u8) = .empty;
    defer list.deinit(a);
    try list.append(a, 1);
    try list.append(a, 2);
    const first = &list.items[0];
    const second = &list.items[0];
    first.* += 1;
    second.* += 1;
    first.* += 1;
    consume(first);
}
