//! Sensor log: collect readings in an unmanaged std.ArrayList, grow it, then
//! summarise the first reading.
const std = @import("std");

const Reading = struct {
    sensor: u32,
    value: i64,
};

fn sum(readings: []const Reading) i64 {
    var total: i64 = 0;
    for (readings) |r| total += r.value;
    return total;
}

pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer std.debug.assert(debug.deinit() == .ok);
    const gpa = debug.allocator();

    var readings: std.ArrayList(Reading) = .empty;
    defer readings.deinit(gpa);

    // A small first batch.
    try readings.ensureTotalCapacity(gpa, 4);
    for (0..4) |i| {
        try readings.append(gpa, .{ .sensor = @intCast(i), .value = @as(i64, @intCast(i)) * 10 + 7 });
    }
    const initial = sum(readings.items);

    // A much larger batch; the backing buffer is reallocated several times.
    for (4..2000) |i| {
        try readings.append(gpa, .{ .sensor = @intCast(i), .value = @as(i64, @intCast(i)) * 10 + 7 });
    }

    // Take the pointer only once the list has stopped growing.
    const first = &readings.items[0];
    const grown = sum(readings.items);
    if (first.value != 7) return error.Mismatch;
    if (readings.items.len != 2000) return error.Mismatch;
    std.debug.print("initial={d} grown={d} first={d} len={d}\n", .{ initial, grown, first.value, readings.items.len });
}
