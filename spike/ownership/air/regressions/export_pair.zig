const std = @import("std");
const release = @import("inline_release.zig").release;

export fn live() u8 {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const allocator = debug.allocator();
    const item = allocator.create(u8) catch return 0;
    item.* = 7;
    const value = item.*;
    release(allocator, item);
    return value;
}

export fn stale() u8 {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const allocator = debug.allocator();
    const item = allocator.create(u8) catch return 0;
    item.* = 7;
    release(allocator, item);
    return item.*;
}
