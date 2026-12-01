// expect: rejected
// pair: btree_mutable_valid
// property: clearing the tree frees the storage behind a value pointer
// runtime: invisible: an allocator can keep released storage mapped
const std = @import("std");
const stdx = @import("stdx");

pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    var tree: stdx.btree.Auto(u32, u32) = .init;
    try tree.put(gpa, 1, 2);
    tree.lockPointers();
    const view: *const @TypeOf(tree) = &tree;
    const value = view.getPtr(1) orelse unreachable;
    tree.unlockPointers();
    tree.clearAndFree(gpa);
    value.* = 3;
}
