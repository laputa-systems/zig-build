fn Enum(comptime variant: bool) type {
    return @Enum(u8, .exhaustive, if (variant) &.{"left", "right"} else &.{"left", "other"}, if (variant) &.{ 1, 2 } else &.{ 1, 3 });
}

noinline fn useType(comptime T: type, value: u8) u8 {
    return value +% @intFromEnum(@field(T, "left"));
}

export fn reifiedEnums(value: u8) u8 {
    return useType(Enum(false), value) +% useType(Enum(true), value);
}
