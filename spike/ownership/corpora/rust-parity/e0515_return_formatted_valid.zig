// expect: accepted
// pair: e0515_return_formatted_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
noinline fn formatted(buf: []u8) []u8 {
    return std.fmt.bufPrint(buf, "{d}", .{7}) catch unreachable;
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var buf: [8]u8 = undefined;
    const text = formatted(&buf);
    consume(&text[0]);
}
