const Lane = @Vector(8, u16);

noinline fn count(array: [8]u16, target: u16, comptime equal: bool) u16 {
    const lanes: Lane = array;
    const needle: Lane = @splat(target);
    const zeros: Lane = @splat(0);
    const ones: Lane = @splat(65535);
    const mask = if (equal) lanes == needle else lanes < needle;
    return @reduce(.Add, zeros -% @select(u16, mask, ones, zeros));
}

const keys: [8]u16 = .{ 0, 1, 2, 3, 3, 4, 5, 65535 };

export fn below(target: u16) u16 {
    return count(keys, target, false);
}

export fn matches(target: u16) u16 {
    return count(keys, target, true);
}

export fn sumCopies(value: u16) u16 {
    const copies: Lane = @splat(value);
    return @reduce(.Add, copies);
}
