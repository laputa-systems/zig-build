noinline fn tagged(comptime n: u8, value: u8) u8 {
    return n +% value;
}

export fn live(value: u8) u8 {
    return tagged(1, value) +% tagged(2, value);
}

noinline fn identity(p: *u8) *u8 {
    return p;
}

export fn escape(value: u8) *u8 {
    var local = value;
    return identity(&local);
}

noinline fn fromSized(comptime n: usize, value: usize) usize {
    return n +% value;
}

export fn wide(value: usize) usize {
    return fromSized(0, value) +% fromSized(@as(usize, 1) << 63, value);
}

fn Factory(comptime n: u8) type {
    return struct {
        noinline fn value() u8 {
            return n;
        }
    };
}

export fn scoped() u8 {
    return Factory(1).value() +% Factory(2).value();
}
