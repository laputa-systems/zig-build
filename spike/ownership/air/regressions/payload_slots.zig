const Pair = struct { first: *u32, second: *u32, selected: bool };

noinline fn choose(first: *u32, second: *u32, fail: bool) error{Skipped}!Pair {
    if (fail) return error.Skipped;
    return .{ .first = first, .second = second, .selected = true };
}

export fn storeThroughPair(fail: bool) u32 {
    var first: u32 = 3;
    var second: u32 = 5;
    const pair = choose(&first, &second, fail) catch return 11;
    if (pair.selected) pair.second.* = 7 else pair.first.* = 9;
    return second;
}
