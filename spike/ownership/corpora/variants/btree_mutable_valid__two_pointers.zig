// expect: accepted
// pair: btree_free_invalid
// property: a const receiver returns a mutable value pointer into live storage
// runtime: clean
const std = @import("std");
const stdx = @import("stdx");

pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    var tree: stdx.btree.Auto(u32, u32) = .init;
    try tree.put(gpa, 1, 2);
    try tree.put(gpa, 2, 4);
    defer tree.clearAndFree(gpa);
    tree.lockPointers();
    defer tree.unlockPointers();
    const view: *const @TypeOf(tree) = &tree;
    const first = view.getPtr(1) orelse unreachable;
    const second = view.getPtr(2) orelse unreachable;
    first.* = 3;
    second.* = first.*;
}
