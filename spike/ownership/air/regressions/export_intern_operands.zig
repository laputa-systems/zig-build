noinline fn widen(value: u8) u64 {
    return @intCast(value);
}

noinline fn narrow(value: u16) u8 {
    return @intCast(value);
}

noinline fn maximum(left: usize, right: usize) usize {
    return @max(left, right);
}

noinline fn either(left: u8, right: u8) u8 {
    return left | right;
}

noinline fn invert(value: bool) bool {
    return !value;
}

noinline fn view(pointer: [*]u8, offset: usize, length: usize) []u8 {
    return (pointer + offset)[0..length];
}

noinline fn sumSlice(values: []const u8) usize {
    var total: usize = 0;
    for (values) |value| {
        total +%= value;
    }
    return total;
}

export fn operands(pointer: [*]u8, offset: usize, length: usize, left: u8, right: u8, value: u16, flag: bool) usize {
    const bytes = view(pointer, offset, length);
    return @as(usize, @intCast(widen(left))) +% narrow(value) +% maximum(offset, length) +% either(left, right) +% @intFromBool(invert(flag)) +% sumSlice(bytes);
}
