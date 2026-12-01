const std = @import("std");

export fn loopExit(flag: bool) u8 {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    const item = gpa.create(u8) catch return 0;
    item.* = 1;
    while (true) {
        if (flag) {
            gpa.destroy(item);
            break;
        }
    }
    return item.*;
}

export fn allocationError() u8 {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    const item = gpa.create(u8) catch return 0;
    item.* = 1;
    gpa.destroy(item);
    if (gpa.create(u8)) |other| {
        gpa.destroy(other);
        return 0;
    } else |_| {
        return item.*;
    }
}
