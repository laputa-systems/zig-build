fn Enum(comptime variant: bool) type {
    return @Enum(u8, .exhaustive, if (variant) &.{"left", "right"} else &.{"left", "other"}, if (variant) &.{ 1, 2 } else &.{ 1, 3 });
}

noinline fn useType(comptime T: type, value: u8) u8 {
    return value +% @intFromEnum(@field(T, "left"));
}

export fn reifiedEnums(value: u8) u8 {
    return useType(Enum(false), value) +% useType(Enum(true), value);
}

fn Struct(comptime variant: bool) type {
    return @Struct(.auto, null, &.{"item"}, if (variant) &.{u16} else &.{u8}, &.{.{}});
}

fn Union(comptime variant: bool) type {
    return @Union(.auto, null, &.{"item"}, if (variant) &.{u16} else &.{u8}, &.{.{}});
}

noinline fn useContainer(comptime T: type, value: u8) u8 {
    return value +% @as(u8, @intCast(@sizeOf(T)));
}

export fn reifiedContainers(value: u8) u8 {
    return useContainer(Struct(false), value) +% useContainer(Struct(true), value) +% useContainer(Union(false), value) +% useContainer(Union(true), value);
}
