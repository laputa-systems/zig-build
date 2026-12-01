noinline fn tagged(comptime n: u8, value: u8) u8 {
    return n +% value;
}

export fn live(value: u8) u8 {
    return tagged(1, value) +% tagged(2, value);
}

noinline fn identity(p: *u8) *u8 {
    return p;
}

export fn escape(value: u8) *u8 {
    var local = value;
    return identity(&local);
}

noinline fn fromSized(comptime n: usize, value: usize) usize {
    return n +% value;
}

export fn wide(value: usize) usize {
    return fromSized(0, value) +% fromSized(@as(usize, 1) << 63, value);
}

fn Factory(comptime n: u8) type {
    return struct {
        noinline fn value() u8 {
            return n;
        }
    };
}

export fn scoped() u8 {
    return Factory(1).value() +% Factory(2).value();
}

noinline fn fromSignature(comptime T: type, value: u8) u8 {
    return if (T == fn () callconv(.naked) void) value else value +% 1;
}

export fn nested(value: u8) u8 {
    return fromSignature(fn () callconv(.naked) void, value) +% fromSignature(fn () void, value);
}

fn first(value: u8) u8 {
    return value;
}

fn second(value: u8) u8 {
    return value +% 1;
}

noinline fn fromCallback(comptime callback: fn (u8) u8, value: u8) u8 {
    return callback(value);
}

export fn callbacks(value: u8) u8 {
    return fromCallback(first, value) +% fromCallback(second, value);
}

noinline fn fromSentinel(comptime T: type, value: u8) u8 {
    return if (T == [:0]const u8) value else value +% 1;
}

export fn sentinels(value: u8) u8 {
    return fromSentinel([:0]const u8, value) +% fromSentinel([:1]const u8, value);
}

noinline fn pick(comptime text: []const u8, value: u8) u8 {
    return value +% text[0];
}

export fn strings(value: u8) u8 {
    return pick("ab", value) +% pick("ac", value);
}

noinline fn label(comptime tag: @EnumLiteral(), value: u8) u8 {
    return if (tag == .first) value else value +% 1;
}

export fn labels(value: u8) u8 {
    return label(.first, value) +% label(.second, value);
}

noinline fn fromAbi(comptime T: type, value: u8) u8 {
    return if (T == c_ulong) value else value +% 1;
}

export fn abi(value: u8) u8 {
    return fromAbi(c_ulong, value) +% fromAbi(c_uint, value);
}

fn Family(comptime n: usize) type {
    return struct {
        const width = n;
        const Nested = struct {
            payload: [width]u8,
        };
    };
}

noinline fn fieldCount(comptime T: type, value: u8) u8 {
    return value +% @as(u8, @intCast(@sizeOf(T)));
}

export fn members(value: u8) u8 {
    return fieldCount(Family(1).Nested, value) +% fieldCount(Family(2).Nested, value);
}

const First = union(enum) { zero: void, one: u8 };
const Second = union(enum) { zero: void, one: u8 };

noinline fn tagOf(comptime T: type, value: u8) u8 {
    return if (T == @typeInfo(First).@"union".tag_type.?) value else value +% 1;
}

export fn tags(value: u8) u8 {
    return tagOf(@typeInfo(First).@"union".tag_type.?, value) +% tagOf(@typeInfo(Second).@"union".tag_type.?, value);
}

noinline fn fallible(x: u8) !u8 {
    if (x == 0) return error.Zero;
    return x;
}

noinline fn explicit(x: u8) error{Zero}!u8 {
    return x;
}

noinline fn handle(comptime f: fn (u8) error{Zero}!u8, x: u8) u8 {
    return f(x) catch 1;
}

export fn coerced(x: u8) u8 {
    return handle(fallible, x) +% handle(explicit, x);
}

noinline fn withEmpty(comptime context: anytype, x: u8) u8 {
    return if (@TypeOf(context) == void) x else x +% 1;
}

export fn emptyContext(x: u8) u8 {
    return withEmpty({}, x) +% withEmpty(true, x);
}
