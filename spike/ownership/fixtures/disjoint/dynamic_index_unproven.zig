// expect: unproven
// pair: fields_valid
// property: writes through two runtime-indexed element pointers are disjoint only if i != j; needs an index-disjointness contract
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
pub fn main() !void {
    std.debug.print("fixture-start\n", .{});
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const values = try a.alloc(u8, 4);
    defer a.free(values);
    @memset(values, 1);
    var i: usize = 1;
    var j: usize = 2;
    std.mem.doNotOptimizeAway(&i);
    std.mem.doNotOptimizeAway(&j);
    const l = &values[i];
    const r = &values[j];
    l.* += 1;
    r.* += 1;
    l.* += 1;
    consume(l);
}
