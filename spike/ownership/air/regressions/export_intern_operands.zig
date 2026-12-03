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

noinline fn masked(address: usize, mask: usize) usize {
    return address & mask;
}

noinline fn invert(value: bool) bool {
    return !value;
}

const Code = enum(i16) { zero = 0, _ };

noinline fn roundTrip(value: i16) i16 {
    const code: Code = @fromBackingInt(value);
    return @backingInt(code);
}

noinline fn classify(value: i16) u8 {
    return switch (value) {
        -3, 3, 6...9 => 17,
        42 => 21,
        else => 33,
    };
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

const Phase = enum(u8) { idle = 3, ready = 9 };

noinline fn isReady(value: u8) bool {
    const phase: Phase = @bitCast(value);
    return phase == .ready;
}

export fn operands(pointer: [*]u8, offset: usize, length: usize, left: u8, right: u8, value: u16, flag: bool) usize {
    const bytes = view(pointer, offset, length);
    const phase: u8 = if (left == 9) 9 else 3;
    return @as(usize, @intCast(widen(left))) +% narrow(value) +% maximum(offset, length) +% masked(offset, length) +% either(left, right) +% @intFromBool(invert(flag)) +% sumSlice(bytes) +% @intFromBool(isReady(phase)) +% classify(roundTrip(@bitCast(value)));
}
