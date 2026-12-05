const Actions = struct {
    first: *const fn (u32) u32,
    second: *const fn (u32) u32,
};

const Provider = extern struct {
    table: *const Actions,
};

fn keep(value: u32) u32 {
    return value;
}

fn toggle(value: u32) u32 {
    return value ^ 3;
}

const fixed: Actions = .{ .first = toggle, .second = keep };
var replaceable: Actions = .{ .first = keep, .second = toggle };

export fn fixedProvider() Provider {
    return .{ .table = &fixed };
}

export fn mutableProvider() Provider {
    return .{ .table = &replaceable };
}

export fn observeFixed(value: u32) u32 {
    return fixedProvider().table.first(value);
}

export fn observeMutable(value: u32, replace: bool) u32 {
    const provider = mutableProvider();
    replaceable = if (replace) fixed else .{ .first = keep, .second = toggle };
    return provider.table.first(value);
}
