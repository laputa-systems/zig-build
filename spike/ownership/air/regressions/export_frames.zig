inline fn read(p: *u8) u8 {
    return p.*;
}

inline fn relay(p: *u8) u8 {
    return read(p);
}

export fn inspect(p: *u8) u8 {
    return relay(p);
}
