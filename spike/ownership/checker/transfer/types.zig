//! The reference's regular expressions over type names, as matchers. Python
//! str patterns are Unicode-aware: \s is str.isspace and \d is any Unicode
//! decimal digit; . matches anything but a newline.

const std = @import("std");
const unicode_tables = @import("../facts/unicode_tables.zig");

/// pointer_type: re.search(r'(^|[,( <])(?:\*|\[\*|\[\]|\?\*|\?\[)', name)
pub fn isPointer(name: []const u8) bool {
    for (0..name.len) |i| {
        if (i != 0 and std.mem.indexOfScalar(u8, ",( <", name[i - 1]) == null) continue;
        const rest = name[i..];
        for ([_][]const u8{ "*", "[*", "[]", "?*", "?[" }) |opening| {
            if (std.mem.startsWith(u8, rest, opening)) return true;
        }
    }
    return false;
}

/// byte_type: re.search(r'\[\]\s*(?:const\s+)?u8|\[\*\]\s*(?:const\s+)?u8|\[\d+\]\s*(?:const\s+)?u8', name)
pub fn isBytes(name: []const u8) bool {
    var i: usize = 0;
    while (i < name.len) : (i += 1) {
        if (name[i] != '[') continue;
        var j = i + 1;
        if (j < name.len and name[j] == ']') {
            j += 1;
        } else if (j + 1 < name.len and name[j] == '*' and name[j + 1] == ']') {
            j += 2;
        } else {
            const digits_end = skip(name, j, isDigit);
            if (digits_end == j or digits_end >= name.len or name[digits_end] != ']') continue;
            j = digits_end + 1;
        }
        j = skip(name, j, isSpace);
        if (std.mem.startsWith(u8, name[j..], "const")) {
            const after = skip(name, j + 5, isSpace);
            if (after != j + 5 and std.mem.startsWith(u8, name[after..], "u8")) return true;
        }
        if (std.mem.startsWith(u8, name[j..], "u8")) return true;
    }
    return false;
}

pub const ArrayPointer = struct {
    count: u64,
    element: []const u8,
};

/// array_pointer_type: re.fullmatch(r'\*(?:const )?\[([0-9]+)\](.+)', name).
/// IntegerRange: the count does not fit u64.
pub fn arrayPointer(name: []const u8) error{IntegerRange}!?ArrayPointer {
    if (!std.mem.startsWith(u8, name, "*")) return null;
    var i: usize = 1;
    if (std.mem.startsWith(u8, name[i..], "const [")) i += "const ".len;
    if (i >= name.len or name[i] != '[') return null;
    i += 1;
    const start = i;
    while (i < name.len and name[i] >= '0' and name[i] <= '9') i += 1;
    if (i == start or i >= name.len or name[i] != ']') return null;
    const digits = name[start..i];
    const element = name[i + 1 ..];
    if (element.len == 0 or std.mem.indexOfScalar(u8, element, '\n') != null) return null;
    const count = std.fmt.parseInt(u64, digits, 10) catch |err| switch (err) {
        error.Overflow => return error.IntegerRange,
        error.InvalidCharacter => unreachable,
    };
    return .{ .count = count, .element = element };
}

fn skip(name: []const u8, start: usize, comptime member: fn (u21) bool) usize {
    var i = start;
    while (i < name.len) {
        const len = std.unicode.utf8ByteSequenceLength(name[i]) catch return i;
        if (i + len > name.len) return i;
        const point = decode(name[i..][0..len]) orelse return i;
        if (!member(point)) return i;
        i += len;
    }
    return i;
}

fn decode(bytes: []const u8) ?u21 {
    return switch (bytes.len) {
        1 => bytes[0],
        2 => std.unicode.utf8Decode2(bytes[0..2].*) catch null,
        3 => std.unicode.utf8Decode3AllowSurrogateHalf(bytes[0..3].*) catch null,
        4 => std.unicode.utf8Decode4(bytes[0..4].*) catch null,
        else => null,
    };
}

fn inRanges(table: []const [2]u21, point: u21) bool {
    var low: usize = 0;
    var high: usize = table.len;
    while (low < high) {
        const mid = (low + high) / 2;
        if (point < table[mid][0]) {
            high = mid;
        } else if (point > table[mid][1]) {
            low = mid + 1;
        } else return true;
    }
    return false;
}

pub fn isSpace(point: u21) bool {
    return inRanges(&unicode_tables.space, point);
}

fn isDigit(point: u21) bool {
    return inRanges(&unicode_tables.digit, point);
}

test "type name predicates follow the reference patterns" {
    try std.testing.expect(isPointer("*u8"));
    try std.testing.expect(isPointer("?[*]const u8"));
    try std.testing.expect(isPointer("struct { a: *u8 }"));
    try std.testing.expect(isPointer("fn (*u8) void"));
    try std.testing.expect(!isPointer("u8"));
    try std.testing.expect(isBytes("[]const u8"));
    try std.testing.expect(isBytes("*const [3]u8"));
    try std.testing.expect(isBytes("[*]  const\tu8"));
    try std.testing.expect(isBytes("[\u{0663}]u8"));
    try std.testing.expect(!isBytes("[]constu8x"));
    try std.testing.expect(!isBytes("[]u16"));
    const array = (try arrayPointer("*const [4]u16")).?;
    try std.testing.expectEqual(@as(u64, 4), array.count);
    try std.testing.expectEqualStrings("u16", array.element);
    try std.testing.expectEqual(@as(?ArrayPointer, null), try arrayPointer("*[4]"));
    try std.testing.expectError(error.IntegerRange, arrayPointer("*[99999999999999999999]u8"));
}
