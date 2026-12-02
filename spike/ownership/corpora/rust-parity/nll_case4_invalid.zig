// expect: rejected
// pair: nll_case4_valid
// property: element pointers used after the list nodes were freed
// runtime: Segmentation fault at address
const std = @import("std");
const Node = struct { value: u8, next: ?*Node };
fn push(a: std.mem.Allocator, value: u8, next: ?*Node) !*Node {
    const node = try a.create(Node);
    node.* = .{ .value = value, .next = next };
    return node;
}
fn destroyAll(a: std.mem.Allocator, head: ?*Node) void {
    var cur = head;
    while (cur) |node| {
        cur = node.next;
        a.destroy(node);
    }
}
fn toRefs(a: std.mem.Allocator, head: *Node) !std.ArrayList(*u8) {
    var result: std.ArrayList(*u8) = .empty;
    errdefer result.deinit(a);
    var cur = head;
    while (true) {
        try result.append(a, &cur.value);
        cur = cur.next orelse return result;
    }
}
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const head = try push(a, 1, try push(a, 2, try push(a, 3, null)));
    var refs = try toRefs(a, head);
    defer refs.deinit(a);
    destroyAll(a, head);
    for (refs.items) |p| p.* += 10;
    for (refs.items) |p| std.debug.print("value={d}\n", .{p.*});
}
