const Actions = struct {
    first: *const fn (u32) u32,
    second: *const fn (u32) u32,
};

fn keep(value: u32) u32 {
    return value;
}

fn increment(value: u32) u32 {
    return value +% 1;
}

fn wide(value: u64) u64 {
    return value;
}

export fn original() *const Actions {
    return &.{ .first = keep, .second = increment };
}

export fn swapped() *const Actions {
    return &.{ .first = increment, .second = keep };
}

export fn mismatched() *const Actions {
    return &.{ .first = keep, .second = @ptrCast(&wide) };
}
