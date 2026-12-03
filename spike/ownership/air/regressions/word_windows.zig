const Words = struct {
    tag: u16,
    words: [32]u16,
};

noinline fn tail(words: *[32]u16, start: usize, fill: u16) void {
    @memset(words[start..], fill);
}

noinline fn sum(words: *const [32]u16, start: usize) u16 {
    const chunk: *const [8]u16 = words[start..][0..8];
    const lanes: @Vector(8, u16) = chunk.*;
    return @reduce(.Add, lanes);
}

export fn windowSum(start: usize, fill: u16) u16 {
    var table: Words = undefined;
    @memset(&table.words, 1);
    tail(&table.words, 2, fill);
    table.words[0] = 5;
    table.words[16] = 9;
    return sum(&table.words, start);
}
