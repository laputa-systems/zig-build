// expect: rejected
// pair: e0515_return_formatted_valid
// property: return of a slice into a local formatting buffer
// runtime: invisible: Debug has no stack lifetime tracking
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
noinline fn formatted() []u8 {
    var buf: [8]u8 = undefined;
    return std.fmt.bufPrint(&buf, "{d}", .{7}) catch unreachable;
}
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    const text = formatted();
    consume(&text[0]);
}
