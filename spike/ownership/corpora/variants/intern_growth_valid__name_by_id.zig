// expect: accepted
// pair: intern_destroy_invalid
// property: an interned string stays readable across pool and table growth
// runtime: clean
const std = @import("std");
const stdx = @import("stdx");
fn show(name: []const u8) void { std.debug.print("{s}\n", .{name}); }
pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    var pool: stdx.intern.Pool = .init;
    defer pool.deinit(gpa);
    const id = try pool.intern(gpa, "retained");
    const name = pool.get(id);
    var buffer: [16]u8 = @splat('x');
    for (0..600) |i| {
        buffer[0] = @truncate(i);
        buffer[1] = @truncate(i >> 8);
        _ = try pool.intern(gpa, &buffer);
    }
    std.debug.assert(pool.get(id).ptr == name.ptr);
    show(name);
}
