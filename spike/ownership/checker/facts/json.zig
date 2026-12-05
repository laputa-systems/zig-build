//! One JSON document, parsed with the acceptance rules of CPython's `json.loads`
//! for the values an export can validly hold. Floats, `NaN` and `Infinity` are
//! syntax errors here: CPython accepts them, but no export field admits a
//! float, so both readers reject the export either way.
//!
//! Strings decode to WTF-8: a lone surrogate escape (`"\ud800"`) becomes its
//! three-byte generalized UTF-8 form, as CPython keeps it as a lone code point.

const std = @import("std");
const Allocator = std.mem.Allocator;

pub const Value = union(enum) {
    null,
    bool: bool,
    integer: Integer,
    string: []const u8,
    array: []const Value,
    object: []const Member,
};

pub const Member = struct {
    key: []const u8,
    value: Value,
};

pub const Integer = struct {
    negative: bool,
    /// Canonical decimal text, `-` included; never `-0`.
    text: []const u8,

    pub fn digits(integer: Integer) []const u8 {
        return integer.text[@intFromBool(integer.negative)..];
    }

    /// The value as a `T`, or null when it is out of `T`'s range.
    pub fn to(integer: Integer, comptime T: type) ?T {
        return std.fmt.parseInt(T, integer.text, 10) catch |err| switch (err) {
            error.Overflow => null,
            error.InvalidCharacter => unreachable,
        };
    }

    pub fn order(a: Integer, b: Integer) std.math.Order {
        if (a.negative != b.negative) return if (a.negative) .lt else .gt;
        const a_digits = a.digits();
        const b_digits = b.digits();
        const magnitude = if (a_digits.len != b_digits.len)
            std.math.order(a_digits.len, b_digits.len)
        else
            std.mem.order(u8, a_digits, b_digits);
        return if (a.negative) magnitude.invert() else magnitude;
    }
};

/// CPython's default `sys.int_info.default_max_str_digits`: `int` parsing of a
/// longer literal raises `ValueError`. `PYTHONINTMAXSTRDIGITS` can change it
/// for the reference reader; this reader keeps the default.
pub const max_integer_digits = 4300;

/// Nesting deeper than any export the reference reader accepts.
pub const max_depth = 4096;

pub const Error = error{ OutOfMemory, Syntax, IntegerDigits, Nesting, DuplicateKey };

/// Parses `text`, which must be valid UTF-8. Strings without escapes borrow
/// `text`; everything else is allocated in `arena`.
pub fn parse(arena: Allocator, text: []const u8) Error!Value {
    var parser: Parser = .{ .arena = arena, .text = text, .position = 0 };
    parser.skipWhitespace();
    const value = try parser.value(0);
    parser.skipWhitespace();
    if (parser.position != text.len) return error.Syntax;
    return value;
}

const Parser = struct {
    arena: Allocator,
    text: []const u8,
    position: usize,

    fn peek(parser: *const Parser) u8 {
        return if (parser.position < parser.text.len) parser.text[parser.position] else 0;
    }

    fn skipWhitespace(parser: *Parser) void {
        while (parser.position < parser.text.len) : (parser.position += 1) {
            switch (parser.text[parser.position]) {
                ' ', '\t', '\n', '\r' => {},
                else => return,
            }
        }
    }

    fn value(parser: *Parser, depth: u32) Error!Value {
        return switch (parser.peek()) {
            '{' => parser.object(depth + 1),
            '[' => parser.array(depth + 1),
            '"' => .{ .string = try parser.string() },
            '-', '0'...'9' => .{ .integer = try parser.integer() },
            'n' => parser.literal("null", .null),
            't' => parser.literal("true", .{ .bool = true }),
            'f' => parser.literal("false", .{ .bool = false }),
            else => error.Syntax,
        };
    }

    fn literal(parser: *Parser, comptime word: []const u8, result: Value) Error!Value {
        if (!std.mem.startsWith(u8, parser.text[parser.position..], word)) return error.Syntax;
        parser.position += word.len;
        return result;
    }

    fn object(parser: *Parser, depth: u32) Error!Value {
        if (depth > max_depth) return error.Nesting;
        parser.position += 1;
        var members: std.ArrayList(Member) = .empty;
        var keys: std.StringHashMapUnmanaged(void) = .empty;
        parser.skipWhitespace();
        if (parser.peek() == '}') {
            parser.position += 1;
            return .{ .object = &.{} };
        }
        while (true) {
            parser.skipWhitespace();
            if (parser.peek() != '"') return error.Syntax;
            const key = try parser.string();
            parser.skipWhitespace();
            if (parser.peek() != ':') return error.Syntax;
            parser.position += 1;
            parser.skipWhitespace();
            const item = try parser.value(depth);
            try parser.rejectDuplicate(&members, &keys, key);
            try members.append(parser.arena, .{ .key = key, .value = item });
            parser.skipWhitespace();
            switch (parser.peek()) {
                ',' => parser.position += 1,
                '}' => {
                    parser.position += 1;
                    return .{ .object = members.items };
                },
                else => return error.Syntax,
            }
        }
    }

    const linear_key_search_limit = 16;

    fn rejectDuplicate(parser: *Parser, members: *const std.ArrayList(Member), keys: *std.StringHashMapUnmanaged(void), key: []const u8) Error!void {
        if (members.items.len < linear_key_search_limit) {
            for (members.items) |member| {
                if (std.mem.eql(u8, member.key, key)) return error.DuplicateKey;
            }
            return;
        }
        if (keys.count() == 0) {
            for (members.items) |member| try keys.put(parser.arena, member.key, {});
        }
        const entry = try keys.getOrPut(parser.arena, key);
        if (entry.found_existing) return error.DuplicateKey;
    }

    fn array(parser: *Parser, depth: u32) Error!Value {
        if (depth > max_depth) return error.Nesting;
        parser.position += 1;
        var items: std.ArrayList(Value) = .empty;
        parser.skipWhitespace();
        if (parser.peek() == ']') {
            parser.position += 1;
            return .{ .array = &.{} };
        }
        while (true) {
            parser.skipWhitespace();
            try items.append(parser.arena, try parser.value(depth));
            parser.skipWhitespace();
            switch (parser.peek()) {
                ',' => parser.position += 1,
                ']' => {
                    parser.position += 1;
                    return .{ .array = items.items };
                },
                else => return error.Syntax,
            }
        }
    }

    fn integer(parser: *Parser) Error!Integer {
        const start = parser.position;
        const negative = parser.peek() == '-';
        if (negative) parser.position += 1;
        const digits_start = parser.position;
        switch (parser.peek()) {
            '0' => parser.position += 1,
            '1'...'9' => while (std.ascii.isDigit(parser.peek())) {
                parser.position += 1;
            },
            else => return error.Syntax,
        }
        switch (parser.peek()) {
            '.', 'e', 'E' => return error.Syntax,
            else => {},
        }
        const digits = parser.text[digits_start..parser.position];
        if (digits.len > max_integer_digits) return error.IntegerDigits;
        if (std.mem.eql(u8, digits, "0")) return .{ .negative = false, .text = digits };
        return .{ .negative = negative, .text = parser.text[start..parser.position] };
    }

    fn string(parser: *Parser) Error![]const u8 {
        parser.position += 1;
        const start = parser.position;
        while (parser.position < parser.text.len) : (parser.position += 1) {
            switch (parser.text[parser.position]) {
                '"' => {
                    parser.position += 1;
                    return parser.text[start .. parser.position - 1];
                },
                '\\' => break,
                0...0x1f => return error.Syntax,
                else => {},
            }
        } else return error.Syntax;
        var out: std.ArrayList(u8) = .empty;
        try out.appendSlice(parser.arena, parser.text[start..parser.position]);
        while (parser.position < parser.text.len) {
            const byte = parser.text[parser.position];
            switch (byte) {
                '"' => {
                    parser.position += 1;
                    return out.items;
                },
                '\\' => try parser.escape(&out),
                0...0x1f => return error.Syntax,
                else => {
                    try out.append(parser.arena, byte);
                    parser.position += 1;
                },
            }
        }
        return error.Syntax;
    }

    fn escape(parser: *Parser, out: *std.ArrayList(u8)) Error!void {
        parser.position += 1;
        const byte = parser.peek();
        parser.position += 1;
        const decoded: u8 = switch (byte) {
            '"' => '"',
            '\\' => '\\',
            '/' => '/',
            'b' => 0x08,
            'f' => 0x0c,
            'n' => '\n',
            'r' => '\r',
            't' => '\t',
            'u' => {
                var point: u21 = try parser.hex4();
                if (isHighSurrogate(point) and std.mem.startsWith(u8, parser.text[parser.position..], "\\u")) {
                    const mark = parser.position;
                    parser.position += 2;
                    const low = try parser.hex4();
                    if (isLowSurrogate(low)) {
                        point = 0x10000 + ((point - 0xd800) << 10) + (low - 0xdc00);
                    } else {
                        parser.position = mark;
                    }
                }
                try appendWtf8(parser.arena, out, point);
                return;
            },
            else => return error.Syntax,
        };
        try out.append(parser.arena, decoded);
    }

    fn hex4(parser: *Parser) Error!u21 {
        if (parser.text.len - parser.position < 4) return error.Syntax;
        var point: u21 = 0;
        for (parser.text[parser.position..][0..4]) |byte| {
            const digit: u21 = switch (byte) {
                '0'...'9' => byte - '0',
                'a'...'f' => byte - 'a' + 10,
                'A'...'F' => byte - 'A' + 10,
                else => return error.Syntax,
            };
            point = point * 16 + digit;
        }
        parser.position += 4;
        return point;
    }
};

fn isHighSurrogate(point: u21) bool {
    return point >= 0xd800 and point <= 0xdbff;
}

fn isLowSurrogate(point: u21) bool {
    return point >= 0xdc00 and point <= 0xdfff;
}

fn appendWtf8(arena: Allocator, out: *std.ArrayList(u8), point: u21) Allocator.Error!void {
    if (point < 0x80) return out.append(arena, @intCast(point));
    if (point < 0x800) return out.appendSlice(arena, &.{ @intCast(0xc0 | (point >> 6)), @intCast(0x80 | (point & 0x3f)) });
    if (point < 0x10000) return out.appendSlice(arena, &.{
        @intCast(0xe0 | (point >> 12)),
        @intCast(0x80 | ((point >> 6) & 0x3f)),
        @intCast(0x80 | (point & 0x3f)),
    });
    return out.appendSlice(arena, &.{
        @intCast(0xf0 | (point >> 18)),
        @intCast(0x80 | ((point >> 12) & 0x3f)),
        @intCast(0x80 | ((point >> 6) & 0x3f)),
        @intCast(0x80 | (point & 0x3f)),
    });
}

const testing = std.testing;

fn parseTest(arena: *std.heap.ArenaAllocator, text: []const u8) Error!Value {
    return parse(arena.allocator(), text);
}

test "escapes decode to WTF-8 and pair only a high surrogate followed by a low one" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const value = try parseTest(&arena, "[\"a\\n\\u00e9\", \"\\ud83d\\ude00\", \"\\ud800\", \"\\udc00\\ud800\", \"\\ud800\\u0041\"]\n");
    const items = value.array;
    try testing.expectEqualStrings("a\n\xc3\xa9", items[0].string);
    try testing.expectEqualStrings("\xf0\x9f\x98\x80", items[1].string);
    try testing.expectEqualStrings("\xed\xa0\x80", items[2].string);
    try testing.expectEqualStrings("\xed\xb0\x80\xed\xa0\x80", items[3].string);
    try testing.expectEqualStrings("\xed\xa0\x80A", items[4].string);
}

test "integers keep canonical text, fold negative zero and reject floats" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const value = try parseTest(&arena, "[-0, 0, -12, 18446744073709551616]");
    try testing.expectEqualStrings("0", value.array[0].integer.text);
    try testing.expect(!value.array[0].integer.negative);
    try testing.expectEqual(@as(?i64, -12), value.array[2].integer.to(i64));
    try testing.expectEqual(@as(?u64, null), value.array[3].integer.to(u64));
    try testing.expectEqual(std.math.Order.lt, value.array[2].integer.order(value.array[1].integer));
    for ([_][]const u8{ "1.5", "1e3", "1E3", "1.", "01", "-", "NaN", "Infinity", "-Infinity", "+1" }) |text| {
        try testing.expectError(error.Syntax, parseTest(&arena, text));
    }
}

test "integer digit limit matches CPython's default" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const at_limit: [max_integer_digits]u8 = @splat('7');
    _ = try parseTest(&arena, &at_limit);
    _ = try parseTest(&arena, try std.mem.concat(arena.allocator(), u8, &.{ "-", &at_limit }));
    try testing.expectError(error.IntegerDigits, parseTest(&arena, try std.mem.concat(arena.allocator(), u8, &.{ &at_limit, "7" })));
}

test "objects reject duplicate keys after unescaping, at any size" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    try testing.expectError(error.DuplicateKey, parseTest(&arena, "{\"kind\": 1, \"\\u006bind\": 2}"));
    var text: std.ArrayList(u8) = .empty;
    try text.append(arena.allocator(), '{');
    for (0..40) |index| try text.print(arena.allocator(), "\"k{d}\": {d}, ", .{ index, index });
    try text.appendSlice(arena.allocator(), "\"k39\": 0}");
    try testing.expectError(error.DuplicateKey, parseTest(&arena, text.items));
}

test "syntax follows CPython's strict decoder" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    for ([_][]const u8{ "", "{", "[1,]", "{\"a\":1,}", "\"\t\"", "\"\\x\"", "\"\\u12\"", "\"\\ud800\\u12\"", "1 2", "\xef\xbb\xbf1", "nul", "{1:2}" }) |text| {
        try testing.expectError(error.Syntax, parseTest(&arena, text));
    }
    _ = try parseTest(&arena, " \t\r\n{ \"a\" : [ ] , \"b\":{}}\r\n");
}

test "nesting beyond the limit is rejected" {
    var arena: std.heap.ArenaAllocator = .init(testing.allocator);
    defer arena.deinit();
    const opening: [max_depth + 1]u8 = @splat('[');
    const closing: [max_depth + 1]u8 = @splat(']');
    const deep = try std.mem.concat(arena.allocator(), u8, &.{ &opening, &closing });
    try testing.expectError(error.Nesting, parseTest(&arena, deep));
    _ = try parseTest(&arena, deep[1 .. deep.len - 1]);
}
