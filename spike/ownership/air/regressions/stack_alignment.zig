noinline fn lowBits(context: *anyopaque, mask: usize) usize {
    return @intFromPtr(context) & mask;
}

export fn natural(mask: usize) usize {
    var word: u64 = 0;
    return lowBits(&word, mask);
}

export fn overAligned(mask: usize) usize {
    var byte: u8 align(32) = 0;
    return lowBits(&byte, mask);
}

export fn interior(mask: usize) usize {
    var bytes: [2]u8 align(32) = .{ 0, 0 };
    return lowBits(&bytes[1], mask);
}
