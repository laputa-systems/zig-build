// expect: accepted
// pair: e0499_method_refs_invalid
// property: none
// runtime: clean
const std = @import("std");
fn consume(p: *u8) void { std.debug.print("value={d}\n", .{p.*}); }
const Counter = struct {
    value: u8,
    fn slot(self: *Counter) *u8 { return &self.value; }
};
pub fn main() void {
    std.debug.print("fixture-start\n", .{});
    var counter = Counter{ .value = 1 };
    const first = counter.slot();
    first.* += 1;
    first.* += 1;
    const second = counter.slot();
    second.* += 1;
    consume(second);
}
