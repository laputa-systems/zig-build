//! The casts family: the reference's int_cast, int_cast_safe and trunc
//! folding, typed bit casts, pointer casts and int_from_ptr.

const std = @import("std");

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const State = @import("../domain/state.zig").State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const Body = @import("Body.zig");
const types = @import("types.zig");
const operands_ = @import("operands.zig");
const Operand = operands_.Operand;
const Operands = operands_.Operands;

pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    switch (tag) {
        .int_cast, .int_cast_safe, .trunc => return intCast(c, state, ops, tag == .trunc),
        else => {},
    }
    switch (node.detail) {
        .integer_cast => |cast| {
            const integer = try last(c, state, ops);
            if (integer.initialization != .definite or integer.poison or integer.tokens.len != 0 or integer.fields.len != 0) return &Value.empty;
            const number = try small(c, integer) orelse return &Value.empty;
            return if (contains(cast, number)) value_.make(c.arena, .{ .constant = .{ .integer = .{ .small = number } } }) else &Value.empty;
        },
        else => {},
    }
    const result_type = c.body.resultType(position) orelse "";
    switch (tag) {
        .ptr_cast => return castArray(c, try last(c, state, ops), tag, result_type),
        .bit_cast => {
            var out = try last(c, state, ops);
            if (!types.isPointer(operands_.typeName(c.tables.f, ops.at(0)))) {
                const integer = out;
                out = &Value.empty;
                if ((std.mem.eql(u8, result_type, "u64") or std.mem.eql(u8, result_type, "usize")) and
                    !integer.poison and integer.initialization == .definite and integer.tokens.len == 0 and integer.fields.len == 0)
                {
                    if (try small(c, integer)) |number| {
                        const source = sourceType(c, ops.at(ops.len() - 1)) orelse "";
                        if (number >= 0 and (std.mem.eql(u8, source, "usize") or std.mem.eql(u8, source, "u64"))) {
                            out = try value_.make(c.arena, .{ .constant = .{ .integer = .{ .small = number } } });
                        }
                    }
                }
            }
            return castArray(c, out, tag, result_type);
        },
        .int_from_ptr => {
            const pointer = try operands_.get(c, state, ops, 0);
            if (pointer.constant != .alignment or pointer.tokens.len == 0 or pointer.poison or pointer.initialization != .definite) return &Value.empty;
            for (pointer.tokens) |token| if (token.path != .empty) return &Value.empty;
            return value_.make(c.arena, .{ .constant = pointer.constant });
        },
        .bit_cast_safe => {
            try c.unknown("unsupported:bit_cast_safe");
            return &Value.poisoned;
        },
        else => unreachable,
    }
}

/// get(len(operands) - 1), which raises IndexError in the reference when
/// there is no operand.
fn last(c: *Checker, state: *State, ops: Operands) Error!*const Value {
    if (ops.len() == 0) return c.portMissing(.@"reference-raises");
    return operands_.get(c, state, ops, ops.len() - 1);
}

/// The integer constant of a value, null when it holds none; a constant
/// outside i64 ends the root.
fn small(c: *Checker, v: *const Value) Error!?i64 {
    return switch (v.constant) {
        .integer => |integer| switch (integer) {
            .small => |number| number,
            .big => c.portMissing(.integers),
        },
        else => null,
    };
}

/// IntegerCast.contains.
fn contains(cast: facts.IntegerCast, number: i64) bool {
    if (cast.bits == 0) return number == 0;
    if (cast.signed) {
        if (cast.bits - 1 >= 63) return true;
        const half = @as(i64, 1) << @intCast(cast.bits - 1);
        return -half <= number and number < half;
    }
    if (cast.bits >= 63) return number >= 0;
    return number >= 0 and number < @as(i64, 1) << @intCast(cast.bits);
}

fn intCast(c: *Checker, state: *State, ops: Operands, truncate: bool) Error!*const Value {
    const integer = try last(c, state, ops);
    const target = operands_.typeName(c.tables.f, ops.at(0));
    if (target.len < 2 or (target[0] != 'u' and target[0] != 'i')) return &Value.empty;
    const signed = target[0] == 'i';
    const digits = target[1..];
    const width: u16 = if (std.mem.eql(u8, digits, "size")) 64 else blk: {
        if (digits.len > 4) return &Value.empty;
        for (digits) |d| if (d < '0' or d > '9') return &Value.empty;
        break :blk std.fmt.parseInt(u16, digits, 10) catch unreachable;
    };
    if (integer.constant != .integer or integer.initialization != .definite or integer.poison) return &Value.empty;
    if (width == 0 or width > 4096) return &Value.empty;
    const number = (try small(c, integer)).?;
    const folded: ?i64 = if (width >= 64) wide: {
        if (signed or number >= 0) break :wide number;
        if (truncate) return c.portMissing(.integers);
        break :wide null;
    } else narrow: {
        const sign_bit = @as(i128, 1) << @intCast(width - 1);
        const span = @as(i128, 1) << @intCast(width);
        var n: i128 = number;
        if (truncate) {
            n &= span - 1;
            if (signed and n >= sign_bit) n -= span;
        }
        const minimum: i128 = if (signed) -sign_bit else 0;
        const maximum: i128 = if (signed) sign_bit - 1 else span - 1;
        break :narrow if (minimum <= n and n <= maximum) @intCast(n) else null;
    };
    const kept = folded orelse return &Value.empty;
    return value_.make(c.arena, .{ .constant = .{ .integer = .{ .small = kept } } });
}

/// Checker.source_type: the result type of a referenced instruction, or
/// the operand's own type.
pub fn sourceType(c: *Checker, operand: Operand) ?[]const u8 {
    switch (operand) {
        .real => |real| if (Body.ref(real)) |number| {
            const position = c.body.definition(number) orelse return null;
            return c.body.resultType(position);
        },
        .type_prefix => {},
    }
    return operands_.typeName(c.tables.f, operand);
}

/// The reference's cast_array.
fn castArray(c: *Checker, v: *const Value, tag: facts.AirTag, result_type: []const u8) Error!*const Value {
    const shape = types.arrayPointer(result_type) catch |err| switch (err) {
        error.IntegerRange => null,
    };
    var out = v.*;
    if (v.array) |current| {
        const same = if (shape) |s| current.count == s.count and current.kind == .pointer and
            std.mem.eql(u8, c.tables.string(current.element), s.element) else false;
        if (!same) out.array = null;
    }
    const view = switch (out.constant) {
        .word_range => |view| view,
        else => return if (std.meta.eql(out.array, v.array)) v else value_.make(c.arena, out),
    };
    if (tag == .ptr_cast) {
        if (shape) |s| {
            if (std.mem.eql(u8, s.element, "u16") and s.count <= view.length) {
                var narrowed = view;
                narrowed.length = s.count;
                out.constant = .{ .word_range = narrowed };
                return value_.make(c.arena, out);
            }
        }
        if (std.mem.eql(u8, result_type, "[*]u16") or std.mem.eql(u8, result_type, "[*]const u16")) return value_.make(c.arena, out);
    }
    out.constant = .none;
    return value_.make(c.arena, out);
}
