// expect: rejected
// pair: intern_growth_valid
// property: use of an interned string after the pool is destroyed
// runtime: invisible: the debug allocator keeps freed pages readable
const std = @import("std");
const stdx = @import("stdx");
fn show(name: []const u8) void { std.debug.print("{s}\n", .{name}); }
pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    var pool: stdx.intern.Pool = .init;
    const name = pool.get(try pool.intern(gpa, "retained"));
    var buffer: [16]u8 = @splat('x');
    for (0..600) |i| {
        buffer[0] = @truncate(i);
        buffer[1] = @truncate(i >> 8);
        _ = try pool.intern(gpa, &buffer);
    }
    pool.deinit(gpa);
    show(name);
}
