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

noinline fn apply(table: *const Actions, value: u32) u32 {
    return table.first(value);
}

export fn known(value: u32) u32 {
    return apply(original(), value);
}

export fn reordered(value: u32) u32 {
    return apply(swapped(), value);
}

export fn unknown(table: *const Actions, value: u32) u32 {
    return apply(table, value);
}

export fn incompatible(value: u32) u32 {
    return apply(mismatched(), value);
}

const Reversed = struct {
    second: *const fn (u32) u32,
    first: *const fn (u32) u32,
};

noinline fn reversed() *const Reversed {
    return &.{ .second = increment, .first = keep };
}

export fn reinterpreted(value: u32) u32 {
    return apply(@ptrCast(reversed()), value);
}

export fn selected(condition: bool, value: u32) u32 {
    var table = original();
    if (condition) table = swapped();
    return apply(table, value);
}
