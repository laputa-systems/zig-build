noinline fn biased(comptime bias: f64, value: u32) u32 {
    return value +% @as(u32, @intFromFloat(bias));
}

export fn mixed(value: u32) u32 {
    return biased(1.25, value) +% biased(2.75, value);
}

export fn independent(value: u32) u32 {
    return value;
}

noinline fn identity(ptr: *u32) *u32 {
    return ptr;
}

export fn escape(value: u32) *u32 {
    var local = value;
    return identity(&local);
}

test "independent entry" {
    const expectEqual = @import("std").testing.expectEqual;
    try expectEqual(@as(u32, 3), independent(3));
    try expectEqual(@as(u32, 9), mixed(3));
}
