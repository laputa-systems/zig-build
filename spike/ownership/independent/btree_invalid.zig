//! Price index: an ordered map from item number to a running price, built with
//! stdx.btree, updated through getPtr, pruned, and torn down.
const std = @import("std");
const stdx = @import("stdx");

const Index = stdx.btree.Auto(u32, u64);

pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer std.debug.assert(debug.deinit() == .ok);
    const gpa = debug.allocator();

    var index: Index = .empty;
    defer index.clearAndFree(gpa);

    // First batch: 150 even item numbers, inserted in a scrambled order. That is
    // five times the default node size of 31, so the tree has several leaves.
    for (0..150) |i| {
        const item: u32 = @intCast((i * 37) % 150 * 2);
        try index.put(gpa, item, @as(u64, item) * 10);
    }
    if (index.count() != 150) return error.Mismatch;

    // Pointer to the price of item 14, inside a leaf.
    const hot = index.getPtr(14) orelse return error.Missing;

    // Second batch: 150 odd item numbers that land between the first batch, so
    // every leaf takes inserts and the tree splits.
    for (0..150) |i| {
        const item: u32 = @intCast((i * 37) % 150 * 2 + 1);
        try index.put(gpa, item, @as(u64, item) * 10);
    }
    if (index.count() != 300) return error.Mismatch;

    hot.* += 5;
    if (index.get(14) != 145) return error.Mismatch;

    // Every other item is readable through getPtr.
    var checked: usize = 0;
    for (0..300) |item| {
        const price = index.getPtr(@intCast(item)) orelse return error.Missing;
        if (item != 14 and price.* != item * 10) return error.Mismatch;
        checked += 1;
    }

    // Drop every multiple of three.
    var removed: usize = 0;
    for (0..300) |item| {
        if (item % 3 == 0 and index.remove(gpa, @intCast(item))) removed += 1;
    }
    if (index.count() != 300 - removed) return error.Mismatch;
    if (index.getPtr(3) != null) return error.Mismatch;

    std.debug.print("checked={d} removed={d} left={d}\n", .{ checked, removed, index.count() });
}
