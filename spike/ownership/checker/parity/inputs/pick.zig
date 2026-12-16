noinline fn choose(comptime T: type, first: *T, second: *T) *T {
    _ = first;
    return second;
}
export fn good(arg: *u8) *u8 {
    var temp: u8 = 42;
    return choose(u8, &temp, arg);
}
export fn bad(arg: *u8) *u8 {
    var temp: u8 = 42;
    return choose(u8, arg, &temp);
}
noinline fn writeThenReturn(dest: *u8, value: *u8) *u8 {
    dest.* = value.*;
    return value;
}
export fn effect(arg: *u8) *u8 {
    var temp: u8 = 42;
    return writeThenReturn(&temp, arg);
}
export fn reuse(arg: *u8) *u8 {
    var temp: u8 = 42;
    const first = choose(u8, &temp, arg);
    return choose(u8, first, &temp);
}
noinline fn pickAfterEmpty(empty: void, first: *u8, second: *u8) *u8 {
    _ = empty;
    _ = first;
    return second;
}
export fn sparse(arg: *u8) *u8 {
    var temp: u8 = 42;
    return pickAfterEmpty({}, arg, &temp);
}
