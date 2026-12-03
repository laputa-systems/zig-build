const std = @import("std");
const Allocator = std.mem.Allocator;

noinline fn count(context: *anyopaque, _: usize, _: std.mem.Alignment, _: usize) ?[*]u8 {
    const calls: *u8 = @ptrCast(context);
    calls.* = 1;
    return null;
}

noinline fn counting(context: *u8) Allocator {
    return .{ .ptr = context, .vtable = &.{
        .alloc = count, .resize = Allocator.noResize, .remap = Allocator.noRemap, .free = Allocator.noFree,
    } };
}

export fn checked() u8 {
    var calls: u8 = 0;
    _ = counting(&calls).create(u8) catch return calls;
    return 2;
}

export fn aligned() u8 {
    var calls: u8 = 0;
    _ = counting(&calls).create(u64) catch return calls;
    return 2;
}

export fn observed() u8 {
    var calls: u8 = 0;
    const handle = counting(&calls);
    _ = handle.vtable.alloc(handle.ptr, 1, .@"1", 0);
    return calls;
}

noinline fn countTwo(context: *anyopaque, _: usize, _: std.mem.Alignment, _: usize) ?[*]u8 {
    const calls: *u8 = @ptrCast(context);
    calls.* = 2;
    return null;
}

noinline fn second(context: *u8) Allocator {
    return .{ .ptr = context, .vtable = &.{
        .alloc = countTwo, .resize = Allocator.noResize, .remap = Allocator.noRemap, .free = Allocator.noFree,
    } };
}

export fn alternate() u8 {
    var calls: u8 = 0;
    _ = second(&calls).create(u8) catch return calls;
    return 3;
}

export fn selected(change: bool) u8 {
    var calls: u8 = 0;
    var handle = counting(&calls);
    if (change) handle.vtable = second(&calls).vtable;
    _ = handle.vtable.alloc(handle.ptr, 1, .@"1", 0);
    return calls;
}
