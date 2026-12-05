//! Integer constants of any size with Python's int semantics, as the
//! reference holds them in Value.constant.

const std = @import("std");
const Allocator = std.mem.Allocator;
const Writer = std.Io.Writer;
const Managed = std.math.big.int.Managed;
const Const = std.math.big.int.Const;

const facts = @import("../facts.zig");

/// `small` holds every value that fits in an i64; `big` holds the canonical
/// decimal text (optional `-`, no leading zeros) of every other value, so
/// equal integers have equal representations.
pub const Int = union(enum) {
    small: i64,
    big: []const u8,

    pub const zero: Int = .{ .small = 0 };

    /// Borrows the facts' strings.
    pub fn fromFacts(f: *const facts.Facts, integer: facts.Integer) Int {
        return switch (integer) {
            .small => |n| .{ .small = n },
            .big => |text| .{ .big = f.string(text) },
        };
    }

    pub fn fromUnsigned(arena: Allocator, n: u64) Allocator.Error!Int {
        return fromWide(arena, n);
    }

    pub fn eql(a: Int, b: Int) bool {
        return switch (a) {
            .small => |x| b == .small and b.small == x,
            .big => |x| b == .big and std.mem.eql(u8, x, b.big),
        };
    }

    pub fn order(a: Int, b: Int) std.math.Order {
        switch (a) {
            .small => |x| switch (b) {
                .small => |y| return std.math.order(x, y),
                .big => |y| return if (y[0] == '-') .gt else .lt,
            },
            .big => |x| switch (b) {
                .small => return if (x[0] == '-') .lt else .gt,
                .big => |y| {
                    const x_negative = x[0] == '-';
                    const y_negative = y[0] == '-';
                    if (x_negative != y_negative) return if (x_negative) .lt else .gt;
                    const magnitude = if (x.len != y.len) std.math.order(x.len, y.len) else std.mem.order(u8, x, y);
                    return if (x_negative) magnitude.invert() else magnitude;
                },
            },
        }
    }

    pub fn isNegative(a: Int) bool {
        return switch (a) {
            .small => |x| x < 0,
            .big => |x| x[0] == '-',
        };
    }

    pub fn write(a: Int, w: *Writer) Writer.Error!void {
        switch (a) {
            .small => |x| try w.print("{d}", .{x}),
            .big => |x| try w.writeAll(x),
        }
    }

    /// The value as T, or null when it does not fit.
    pub fn cast(a: Int, comptime T: type) ?T {
        return switch (a) {
            .small => |x| std.math.cast(T, x),
            .big => null,
        };
    }
};

fn fromWide(arena: Allocator, n: anytype) Allocator.Error!Int {
    if (std.math.cast(i64, n)) |small| return .{ .small = small };
    return .{ .big = try std.fmt.allocPrint(arena, "{d}", .{n}) };
}

/// The bounds of integer_bounds(name): the reference's [ui]N or [ui]size
/// with N at most 65535.
pub const Bounds = struct {
    signed: bool,
    bits: u16,

    pub fn ofType(name: []const u8) ?Bounds {
        if (name.len < 2 or (name[0] != 'u' and name[0] != 'i')) return null;
        const digits = name[1..];
        if (std.mem.eql(u8, digits, "size")) return .{ .signed = name[0] == 'i', .bits = 64 };
        if (digits.len > 5) return null;
        for (digits) |d| if (d < '0' or d > '9') return null;
        const bits = std.fmt.parseInt(u32, digits, 10) catch unreachable;
        if (bits > 65535) return null;
        return .{ .signed = name[0] == 'i', .bits = @intCast(bits) };
    }

    pub fn low(b: Bounds, arena: Allocator) Allocator.Error!Int {
        if (!b.signed or b.bits == 0) return .zero;
        if (b.bits <= 64) return fromWide(arena, -(@as(i128, 1) << @intCast(b.bits - 1)));
        var m = try Managed.initSet(arena, 1);
        try m.shiftLeft(&m, b.bits - 1);
        m.negate();
        return fromManaged(arena, m);
    }

    pub fn high(b: Bounds, arena: Allocator) Allocator.Error!Int {
        if (b.bits == 0) return .zero;
        const magnitude: u16 = if (b.signed) b.bits - 1 else b.bits;
        if (magnitude < 127) return fromWide(arena, (@as(i128, 1) << @intCast(magnitude)) - 1);
        var m = try Managed.initSet(arena, 1);
        try m.shiftLeft(&m, magnitude);
        try m.addScalar(&m, -1);
        return fromManaged(arena, m);
    }

    pub fn contains(b: Bounds, arena: Allocator, n: Int) Allocator.Error!bool {
        return (try b.low(arena)).order(n) != .gt and n.order(try b.high(arena)) != .gt;
    }
};

/// unsigned_width(name): usize is 64, uN is N for N of 1 to 4 digits up to
/// 4096, anything else 0.
pub fn unsignedWidth(name: []const u8) u16 {
    if (std.mem.eql(u8, name, "usize")) return 64;
    if (name.len < 2 or name.len > 5 or name[0] != 'u') return 0;
    for (name[1..]) |d| if (d < '0' or d > '9') return 0;
    const bits = std.fmt.parseInt(u16, name[1..], 10) catch unreachable;
    return if (bits <= 4096) bits else 0;
}

fn toManaged(arena: Allocator, a: Int) Allocator.Error!Managed {
    var m = try Managed.init(arena);
    switch (a) {
        .small => |x| try m.set(x),
        .big => |text| m.setString(10, text) catch |err| switch (err) {
            error.OutOfMemory => return error.OutOfMemory,
            error.InvalidBase, error.InvalidCharacter => unreachable,
        },
    }
    return m;
}

fn fromManaged(arena: Allocator, m: Managed) Allocator.Error!Int {
    const value = m.toConst();
    if (value.toInt(i64)) |small| return .{ .small = small } else |_| {}
    return .{ .big = try value.toStringAlloc(arena, 10, .lower) };
}

pub const Operation = enum { add, sub, mul, bit_and, bit_or, bit_xor };

/// a OP b on Python ints; bitwise operations use infinite two's complement.
pub fn apply(arena: Allocator, operation: Operation, a: Int, b: Int) Allocator.Error!Int {
    if (a == .small and b == .small) {
        const x: i128 = a.small;
        const y: i128 = b.small;
        return fromWide(arena, switch (operation) {
            .add => x + y,
            .sub => x - y,
            .mul => x * y,
            .bit_and => x & y,
            .bit_or => x | y,
            .bit_xor => x ^ y,
        });
    }
    var x = try toManaged(arena, a);
    var y = try toManaged(arena, b);
    var r = try Managed.init(arena);
    switch (operation) {
        .add => try r.add(&x, &y),
        .sub => try r.sub(&x, &y),
        .mul => try r.mul(&x, &y),
        .bit_and, .bit_or, .bit_xor => {
            const width = @max(x.toConst().bitCountTwosComp(), y.toConst().bitCountTwosComp()) + 2;
            try x.truncate(&x, .unsigned, width);
            try y.truncate(&y, .unsigned, width);
            switch (operation) {
                .bit_and => try r.bitAnd(&x, &y),
                .bit_or => try r.bitOr(&x, &y),
                .bit_xor => try r.bitXor(&x, &y),
                else => unreachable,
            }
            try r.truncate(&r, .signed, width);
        },
    }
    return fromManaged(arena, r);
}

pub fn min(a: Int, b: Int) Int {
    return if (b.order(a) == .lt) b else a;
}

pub fn max(a: Int, b: Int) Int {
    return if (b.order(a) == .gt) b else a;
}

/// Truncating division: the quotient rounds toward zero and the remainder
/// takes the sign of the numerator. Asserts the denominator is not zero.
pub fn divTrunc(arena: Allocator, n: Int, d: Int) Allocator.Error!struct { quotient: Int, remainder: Int } {
    std.debug.assert(!d.eql(.zero));
    if (n == .small and d == .small) {
        const x: i128 = n.small;
        const y: i128 = d.small;
        const q = @divTrunc(x, y);
        return .{ .quotient = try fromWide(arena, q), .remainder = try fromWide(arena, x - q * y) };
    }
    var x = try toManaged(arena, n);
    var y = try toManaged(arena, d);
    var q = try Managed.init(arena);
    var r = try Managed.init(arena);
    try q.divTrunc(&r, &x, &y);
    return .{ .quotient = try fromManaged(arena, q), .remainder = try fromManaged(arena, r) };
}

/// wrap_integer: (n - low) % (high - low + 1) + low with a floor modulus.
pub fn wrap(arena: Allocator, n: Int, low: Int, high: Int) Allocator.Error!Int {
    var x = try toManaged(arena, n);
    var lo = try toManaged(arena, low);
    var hi = try toManaged(arena, high);
    var span = try Managed.init(arena);
    try span.sub(&hi, &lo);
    try span.addScalar(&span, 1);
    try x.sub(&x, &lo);
    var q = try Managed.init(arena);
    var r = try Managed.init(arena);
    try q.divFloor(&r, &x, &span);
    try r.add(&r, &lo);
    return fromManaged(arena, r);
}

/// (a << shift) % 2**width for a non-negative a.
pub fn shiftLeftModulo(arena: Allocator, a: Int, shift: u16, width: u16) Allocator.Error!Int {
    var x = try toManaged(arena, a);
    try x.shiftLeft(&x, shift);
    try x.truncate(&x, .unsigned, width);
    return fromManaged(arena, x);
}

/// a >> shift for a non-negative a.
pub fn shiftRight(arena: Allocator, a: Int, shift: u16) Allocator.Error!Int {
    var x = try toManaged(arena, a);
    try x.shiftRight(&x, shift);
    return fromManaged(arena, x);
}

/// int.bit_length() of a non-negative a.
pub fn bitLength(arena: Allocator, a: Int) Allocator.Error!u64 {
    switch (a) {
        .small => |x| return 64 - @clz(@as(u64, @intCast(x))),
        .big => {
            const x = try toManaged(arena, a);
            return x.toConst().bitCountAbs();
        },
    }
}

test "integer arithmetic follows Python int" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    const arena = arena_state.allocator();
    const max_u64: Int = .{ .big = "18446744073709551615" };
    try std.testing.expect((try apply(arena, .add, .{ .small = std.math.maxInt(i64) }, .{ .small = 1 })).eql(.{ .big = "9223372036854775808" }));
    try std.testing.expect((try apply(arena, .mul, max_u64, max_u64)).eql(.{ .big = "340282366920938463426481119284349108225" }));
    try std.testing.expect((try apply(arena, .bit_and, .{ .small = -1 }, max_u64)).eql(max_u64));
    try std.testing.expect((try apply(arena, .bit_and, .{ .big = "-18446744073709551616" }, .{ .small = -1 })).eql(.{ .big = "-18446744073709551616" }));
    try std.testing.expect((try apply(arena, .bit_xor, .{ .big = "-18446744073709551617" }, .{ .small = 5 })).eql(.{ .big = "-18446744073709551622" }));
    try std.testing.expect((try apply(arena, .bit_or, .{ .big = "-36893488147419103232" }, .{ .small = 3 })).eql(.{ .big = "-36893488147419103229" }));
    const unsigned: Bounds = Bounds.ofType("u64").?;
    try std.testing.expect((try unsigned.high(arena)).eql(max_u64));
    try std.testing.expect((try wrap(arena, .{ .small = -1 }, try unsigned.low(arena), try unsigned.high(arena))).eql(max_u64));
    const signed = Bounds.ofType("i8").?;
    try std.testing.expect((try wrap(arena, .{ .small = 200 }, try signed.low(arena), try signed.high(arena))).eql(.{ .small = -56 }));
    try std.testing.expect((try Bounds.ofType("i0").?.high(arena)).eql(.zero));
    try std.testing.expectEqual(@as(?Bounds, null), Bounds.ofType("u65536"));
    try std.testing.expect((try Bounds.ofType("i65535").?.contains(arena, max_u64)));
    const division = try divTrunc(arena, .{ .small = -7 }, .{ .small = 2 });
    try std.testing.expect(division.quotient.eql(.{ .small = -3 }));
    try std.testing.expect(division.remainder.eql(.{ .small = -1 }));
    const wide = try divTrunc(arena, .{ .big = "-36893488147419103233" }, .{ .small = 2 });
    try std.testing.expect(wide.quotient.eql(.{ .big = "-18446744073709551616" }));
    try std.testing.expect(wide.remainder.eql(.{ .small = -1 }));
    try std.testing.expect((try shiftLeftModulo(arena, .{ .small = 3 }, 63, 64)).eql(.{ .big = "9223372036854775808" }));
    try std.testing.expectEqual(@as(u64, 64), try bitLength(arena, max_u64));
    try std.testing.expectEqual(@as(u64, 0), try bitLength(arena, .zero));
    try std.testing.expectEqual(std.math.Order.lt, (Int{ .big = "-99999999999999999999" }).order(.{ .big = "-10000000000000000000" }));
}
