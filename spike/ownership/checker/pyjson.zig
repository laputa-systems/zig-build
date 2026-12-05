//! JSON text exactly as CPython's json.dumps(..., ensure_ascii=True,
//! separators=(',', ':')) writes it: every byte outside printable ASCII is a
//! \uXXXX escape with lowercase hex, astral code points are surrogate pairs,
//! and the input is WTF-8, so a lone surrogate is escaped as itself.

const std = @import("std");
const Writer = std.Io.Writer;

const facts = @import("facts.zig");

pub fn writeString(w: *Writer, bytes: []const u8) Writer.Error!void {
    try w.writeByte('"');
    var position: usize = 0;
    while (position < bytes.len) {
        const byte = bytes[position];
        if (byte < 0x80) {
            switch (byte) {
                '"' => try w.writeAll("\\\""),
                '\\' => try w.writeAll("\\\\"),
                '\n' => try w.writeAll("\\n"),
                '\r' => try w.writeAll("\\r"),
                '\t' => try w.writeAll("\\t"),
                0x08 => try w.writeAll("\\b"),
                0x0c => try w.writeAll("\\f"),
                0x20...0x21, 0x23...0x5b, 0x5d...0x7e => try w.writeByte(byte),
                else => try w.print("\\u{x:0>4}", .{byte}),
            }
            position += 1;
            continue;
        }
        const len = std.unicode.utf8ByteSequenceLength(byte) catch unreachable;
        const point: u21 = switch (len) {
            2 => std.unicode.utf8Decode2(bytes[position..][0..2].*) catch unreachable,
            3 => std.unicode.utf8Decode3AllowSurrogateHalf(bytes[position..][0..3].*) catch unreachable,
            4 => std.unicode.utf8Decode4(bytes[position..][0..4].*) catch unreachable,
            else => unreachable,
        };
        if (point > 0xffff) {
            const n = point - 0x10000;
            try w.print("\\u{x:0>4}\\u{x:0>4}", .{ 0xd800 | (n >> 10), 0xdc00 | (n & 0x3ff) });
        } else {
            try w.print("\\u{x:0>4}", .{point});
        }
        position += len;
    }
    try w.writeByte('"');
}

pub fn writeInteger(w: *Writer, f: *const facts.Facts, integer: facts.Integer) Writer.Error!void {
    switch (integer) {
        .small => |n| try w.print("{d}", .{n}),
        .big => |text| try w.writeAll(f.string(text)),
    }
}

test "strings escape like CPython ensure_ascii" {
    var buffer: [256]u8 = undefined;
    var w: Writer = .fixed(&buffer);
    try writeString(&w, "a\"\\\n\x01\x7f\xc3\xa9\xf0\x9f\x98\x80\xed\xa0\x80");
    try std.testing.expectEqualStrings("\"a\\\"\\\\\\n\\u0001\\u007f\\u00e9\\ud83d\\ude00\\ud800\"", w.buffered());
}
