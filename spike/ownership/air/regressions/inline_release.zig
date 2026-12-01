const std = @import("std");

pub inline fn release(allocator: std.mem.Allocator, item: *u8) void {
    allocator.destroy(item);
}
