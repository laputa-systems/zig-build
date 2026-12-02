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
    defer tree.clearAndFree(gpa);
    tree.lockPointers();
    defer tree.unlockPointers();
    tree.lockPointers();
    defer tree.unlockPointers();
    const view: *const @TypeOf(tree) = &tree;
    const value = view.getPtr(1) orelse unreachable;
    value.* = 3;
}
