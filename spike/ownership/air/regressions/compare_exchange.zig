export fn strong(initial: u32) u32 {
    var cell = initial;
    const previous = @cmpxchgStrong(u32, &cell, 7, 11, .acq_rel, .acquire);
    return previous orelse cell;
}

export fn weak(initial: u32) u32 {
    var cell = initial;
    const previous = @cmpxchgWeak(u32, &cell, 7, 11, .acquire, .monotonic);
    return previous orelse cell;
}

export fn shared(cell: *u32) u32 {
    return @cmpxchgStrong(u32, cell, 7, 11, .seq_cst, .seq_cst) orelse 11;
}
