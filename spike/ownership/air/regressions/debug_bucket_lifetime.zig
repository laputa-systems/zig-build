const std = @import("std");

export fn bucketLifetime() u8 {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const allocator = debug.allocator();
    const first = allocator.create(u8) catch return 0;
    const second = allocator.create(u8) catch {
        allocator.destroy(first);
        return 0;
    };
    const shared_bucket = debug.buckets[0];
    allocator.destroy(first);
    const kept = shared_bucket != null and debug.buckets[0] == shared_bucket;
    allocator.destroy(second);
    return @as(u8, @intFromBool(kept)) * 2 + @intFromBool(debug.buckets[0] == null);
}
