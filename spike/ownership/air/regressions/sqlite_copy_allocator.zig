const std = @import("std");
const sqlite = @import("sqlite");

fn refuse(context: *anyopaque, _: usize, _: std.mem.Alignment, _: usize) ?[*]u8 {
    const called: *u8 = @ptrCast(context);
    called.* = 1;
    return null;
}

export fn copyWithRefusingAllocator() u8 {
    var db = sqlite.Connection.openMemory(.{}) catch return 3;
    defer db.close() catch unreachable;
    var stmt = db.prepare("SELECT 'value'") catch return 3;
    defer stmt.finalize();
    const row = (stmt.step() catch return 3) orelse return 3;
    var called: u8 = 0;
    const allocator: std.mem.Allocator = .{
        .ptr = &called,
        .vtable = &.{ .alloc = refuse, .resize = std.mem.Allocator.noResize,
            .remap = std.mem.Allocator.noRemap, .free = std.mem.Allocator.noFree },
    };
    var copy = row.dupe(allocator, 0) catch return called;
    copy.deinit(allocator);
    return 2;
}
