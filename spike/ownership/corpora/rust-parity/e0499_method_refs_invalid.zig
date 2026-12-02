// expect: rejected
// pair: e0499_method_refs_valid
// property: strict mode: two live pointers returned by a mutating method are both written
// runtime: invisible: aliasing writes are defined behaviour in Zig; only the strict-mode exclusivity rule forbids this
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
    const second = counter.slot();
    first.* += 1;
    second.* += 1;
    first.* += 1;
    consume(first);
}
