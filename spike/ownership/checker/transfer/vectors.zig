//! The vectors family: splat, array_to_vector, select, reduce and
//! cmp_vector over vectors of known unsigned lanes. Any other shape, and
//! shuffle_one, poisons the result.

const std = @import("std");
const big = std.math.big.int;

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const State = @import("../domain/state.zig").State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const Body = @import("Body.zig");
const operands_ = @import("operands.zig");
const Operands = operands_.Operands;
const casts = @import("casts.zig");

/// The reference's REGION_LIMIT, the largest lane count it folds.
const lane_limit = 4096;

/// The reference's Checker.vector: the folded vector or lane, else poison.
pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    if (tag == .shuffle_one) {
        try c.unknown("unsupported:shuffle_one");
        return &Value.poisoned;
    }
    const out = try fold(c, state, position, node, ops, tag);
    if (out.poison) try c.unknown("vector-operands");
    return out;
}

const Shape = struct {
    count: usize,
    bits: u16,
    element: []const u8,
    vector: []const u8,
};

fn fold(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    const arena = c.arena;
    const types = try arena.alloc(?[]const u8, ops.len());
    for (types, 0..) |*slot, index| slot.* = casts.sourceType(c, ops.at(index));
    const values = try arena.alloc(*const Value, ops.len());
    for (values, 0..) |*slot, index| slot.* = try operands_.evaluate(c, state, ops.at(index));
    const result_type = c.body.resultType(position);
    const vector_type = if ((tag == .reduce or tag == .cmp_vector) and types.len != 0) types[0] else result_type;
    const shape = parseShape(vector_type orelse "") orelse return &Value.poisoned;
    const mask_type = try std.fmt.allocPrint(arena, "@Vector({d}, bool)", .{shape.count});
    const operation: ?facts.VectorOperation = switch (node.detail) {
        .vector_operation => |op| op,
        else => null,
    };
    switch (tag) {
        .splat => if (typesAre(types, &.{shape.element}) and try scalarLane(c, values[0], shape.bits, false)) {
            const lanes = try arena.alloc(*const Value, shape.count);
            @memset(lanes, values[0]);
            return value_.aggregate(arena, lanes);
        },
        .array_to_vector => {
            const array_type = try std.fmt.allocPrint(arena, "[{d}]{s}", .{ shape.count, shape.element });
            if (typesAre(types, &.{array_type}) and try vectorLanes(c, values[0], shape, false)) return value_.aggregate(arena, values[0].fields);
        },
        .select => if (typesAre(types, &.{ mask_type, shape.vector, shape.vector }) and try vectorLanes(c, values[0], shape, true) and
            try vectorLanes(c, values[1], shape, false) and try vectorLanes(c, values[2], shape, false))
        {
            const lanes = try arena.alloc(*const Value, shape.count);
            for (lanes, values[0].fields, values[1].fields, values[2].fields) |*slot, bit, a, b| slot.* = if (bit.constant.boolean) a else b;
            return value_.aggregate(arena, lanes);
        },
        .reduce => if (typesAre(types, &.{shape.vector}) and std.mem.eql(u8, result_type orelse "", shape.element) and
            try vectorLanes(c, values[0], shape, false) and operation == .Add)
        {
            return value_.make(arena, .{ .constant = .{ .integer = try laneSum(c, values[0].fields, shape.bits) } });
        },
        else => {},
    }
    if (tag == .cmp_vector and typesAre(types, &.{ shape.vector, shape.vector }) and
        try vectorLanes(c, values[0], shape, false) and try vectorLanes(c, values[1], shape, false) and
        std.mem.eql(u8, result_type orelse "", mask_type))
    {
        const op = operation orelse return &Value.poisoned;
        const lanes = try arena.alloc(*const Value, shape.count);
        for (lanes, values[0].fields, values[1].fields) |*slot, a, b| {
            const order = value_.integerOrder(c.tables.f, a.constant.integer, b.constant.integer);
            const holds = switch (op) {
                .lt => order == .lt,
                .lte => order != .gt,
                .eq => order == .eq,
                .neq => order != .eq,
                .gt => order == .gt,
                .gte => order != .lt,
                else => return &Value.poisoned,
            };
            slot.* = try value_.make(arena, .{ .constant = .{ .boolean = holds } });
        }
        return value_.aggregate(arena, lanes);
    }
    return &Value.poisoned;
}

fn typesAre(types: []const ?[]const u8, expected: []const []const u8) bool {
    if (types.len != expected.len) return false;
    for (types, expected) |actual, name| {
        if (!std.mem.eql(u8, actual orelse return false, name)) return false;
    }
    return true;
}

/// @Vector(COUNT, uBITS) with 1 <= COUNT <= 4096 and 1 <= BITS <= 4096, as
/// the reference's pattern, unsigned_width and lane bound accept.
fn parseShape(name: []const u8) ?Shape {
    const prefix = "@Vector(";
    if (!std.mem.startsWith(u8, name, prefix) or !std.mem.endsWith(u8, name, ")")) return null;
    const inner = name[prefix.len .. name.len - 1];
    const comma = std.mem.indexOf(u8, inner, ", ") orelse return null;
    const count_text = inner[0..comma];
    const element = inner[comma + 2 ..];
    if (count_text.len == 0 or count_text.len > 4 or count_text[0] == '0' or !allDigits(count_text)) return null;
    if (element.len < 2 or element.len > 5 or element[0] != 'u' or !allDigits(element[1..])) return null;
    const count = std.fmt.parseInt(usize, count_text, 10) catch return null;
    const bits = std.fmt.parseInt(u16, element[1..], 10) catch return null;
    if (bits == 0 or bits > 4096 or count > lane_limit) return null;
    return .{ .count = count, .bits = bits, .element = element, .vector = name };
}

fn allDigits(text: []const u8) bool {
    for (text) |ch| if (!std.ascii.isDigit(ch)) return false;
    return true;
}

fn scalarLane(c: *Checker, v: *const Value, bits: u16, boolean: bool) Error!bool {
    if (v.exit_kind != .normal or v.initialization != .definite or v.poison or v.tokens.len != 0 or v.fields.len != 0) return false;
    if (boolean) return v.constant == .boolean;
    if (v.constant != .integer) return false;
    return switch (v.constant.integer) {
        .small => |n| n >= 0 and (bits >= 63 or n < (@as(i64, 1) << @intCast(bits))),
        .big => |text| {
            var n = try parseBig(c, text);
            return n.isPositive() and n.bitCountAbs() <= bits;
        },
    };
}

fn vectorLanes(c: *Checker, v: *const Value, shape: Shape, boolean: bool) Error!bool {
    if (v.exit_kind != .normal or v.initialization != .definite or v.poison or v.tokens.len != 0 or v.fields.len != shape.count) return false;
    for (v.fields) |field| if (!try scalarLane(c, field, shape.bits, boolean)) return false;
    return true;
}

fn parseBig(c: *Checker, text: facts.StringId) Error!big.Managed {
    var n = try big.Managed.init(c.arena);
    n.setString(10, c.tables.f.string(text)) catch |err| switch (err) {
        error.OutOfMemory => return error.OutOfMemory,
        else => return c.portMissing(.integers),
    };
    return n;
}

/// The lanes' sum modulo 2**bits; a sum outside i64 is an integer the
/// facts form cannot hold.
fn laneSum(c: *Checker, lanes: []const *const Value, bits: u16) Error!facts.Integer {
    var sum = try big.Managed.initSet(c.arena, 0);
    for (lanes) |lane| {
        switch (lane.constant.integer) {
            .small => |n| {
                var term = try big.Managed.initSet(c.arena, n);
                try sum.add(&sum, &term);
            },
            .big => |text| {
                var term = try parseBig(c, text);
                try sum.add(&sum, &term);
            },
        }
    }
    try sum.truncate(&sum, .unsigned, bits);
    const folded = sum.toInt(i64) catch return c.portMissing(.integers);
    return .{ .small = folded };
}
