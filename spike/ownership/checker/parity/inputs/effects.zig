noinline fn replace(slot: **u8, value: *u8) *u8 {
    slot.* = value;
    return slot.*;
}
export fn restored(arg: *u8) *u8 {
    var temp: u8 = 0;
    var slot = arg;
    _ = replace(&slot, &temp);
    _ = replace(&slot, arg);
    return slot;
}
export fn escaped(arg: *u8) *u8 {
    var temp: u8 = 0;
    var slot = arg;
    _ = replace(&slot, arg);
    _ = replace(&slot, &temp);
    return slot;
}
const Pair = struct { ptr: *anyopaque, other: *u8 };
noinline fn pair(first: *u8, second: *u8) Pair {
    return .{ .ptr = first, .other = second };
}
export fn expose(out: *Pair, arg: *u8) void {
    var temp: u8 = 0;
    out.* = pair(arg, &temp);
}
export fn preserve(out: *Pair, arg: *u8) void {
    out.* = pair(arg, arg);
}
noinline fn conditional(slot: **u8, value: *u8, set: bool) *u8 {
    if (set) slot.* = value;
    return slot.*;
}
export fn uncertain(arg: *u8, set: bool) *u8 {
    var temp: u8 = 0;
    var slot = arg;
    return conditional(&slot, &temp, set);
}
