noinline fn sliceLen(slice: *const []u8) usize {
    return slice.len;
}

noinline fn slicePointer(slice: *const []u8) [*]u8 {
    return slice.ptr;
}

export fn probe() usize {
    var bytes = [_]u8{0};
    bytes[0] = 1;
    const slice: []u8 = &bytes;
    return sliceLen(&slice) + @intFromPtr(slicePointer(&slice));
}
