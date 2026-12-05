const Tag = enum(u8) { empty = 3, first = 17, second = 91 };
const Choice = union(Tag) {
    empty: void,
    first: []const u8,
    second: []const u8,
};

noinline fn assign(out: *Choice, bytes: []const u8, second: bool) void {
    if (second) {
        out.* = .{ .second = bytes };
    } else {
        out.* = .{ .first = bytes };
    }
}

export fn inspect(second: bool) u32 {
    var choice: Choice = .empty;
    assign(&choice, "abc", second);
    const tag: Tag = choice;
    const size: u32 = switch (choice) {
        .first, .second => |bytes| @intCast(bytes.len),
        .empty => 0,
    };
    return @as(u32, @intFromEnum(tag)) * 100 + size;
}

export fn clearLength() usize {
    var choice: Choice = .empty;
    assign(&choice, "abc", false);
    const length = &choice.first.len;
    const words: *[2]usize = @ptrCast(&choice.first);
    @memset(@import("std").mem.asBytes(&words[1]), 0);
    return length.*;
}
