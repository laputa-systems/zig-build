noinline fn first() !void {
    return error.Shared;
}

noinline fn second() !void {
    return error.Shared;
}

noinline fn consume(comptime T: type, value: T) u8 {
    value catch return 1;
    return 0;
}

noinline fn useFloat(comptime T: type, value: T) T {
    return value;
}

export fn errorOwners() u8 {
    const a: @TypeOf(first()) = first();
    const b: @TypeOf(second()) = second();
    return consume(@TypeOf(a), a) +% consume(@TypeOf(b), b);
}

export fn floatTypes(a: f16, b: f32, c: f64, d: f80, e: f128, f: c_longdouble) void {
    _ = useFloat(f16, a);
    _ = useFloat(f32, b);
    _ = useFloat(f64, c);
    _ = useFloat(f80, d);
    _ = useFloat(f128, e);
    _ = useFloat(c_longdouble, f);
}
