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
const integer_ = @import("../domain/integer.zig");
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
            if (integer.constant != .integer) return &Value.empty;
            const bounds: integer_.Bounds = .{ .signed = cast.signed, .bits = cast.bits };
            return if (try bounds.contains(c.arena, integer.constant.integer)) value_.make(c.arena, .{ .constant = integer.constant }) else &Value.empty;
        },
        else => {},
    }
    const result_type = c.body.resultType(position) orelse "";
    switch (tag) {
        .ptr_cast => return castArray(c, try attachArray(c, state, ops, try last(c, state, ops), result_type), tag, result_type),
        .bit_cast => {
            var out = try last(c, state, ops);
            if (!types.isPointer(operands_.typeName(c.tables.f, ops.at(0)))) {
                const integer = out;
                out = &Value.empty;
                if ((std.mem.eql(u8, result_type, "u64") or std.mem.eql(u8, result_type, "usize")) and
                    !integer.poison and integer.initialization == .definite and integer.tokens.len == 0 and integer.fields.len == 0)
                {
                    const word: integer_.Bounds = .{ .signed = false, .bits = 64 };
                    if (integer.constant == .integer and try word.contains(c.arena, integer.constant.integer)) {
                        const source = sourceType(c, ops.at(ops.len() - 1)) orelse "";
                        if (std.mem.eql(u8, source, "usize") or std.mem.eql(u8, source, "u64")) {
                            out = try value_.make(c.arena, .{ .constant = integer.constant });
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

/// A single-token many-pointer at the start of a stack or parameter region
/// (heap regions, which the reference also accepts, only calls create), cast to a pointer to an array of its element type, points to
/// that array.
fn attachArray(c: *Checker, state: *State, ops: Operands, v: *const Value, result_type: []const u8) Error!*const Value {
    const shape = (types.arrayPointer(result_type) catch return v) orelse return v;
    if (v.array != null or v.poison or v.initialization != .definite or v.tokens.len != 1) return v;
    const source = sourceType(c, ops.at(ops.len() - 1)) orelse return v;
    const many = if (std.mem.startsWith(u8, source, "[*]const ")) source["[*]const ".len..] else if (std.mem.startsWith(u8, source, "[*]")) source["[*]".len..] else return v;
    if (!std.mem.eql(u8, many, shape.element)) return v;
    const token = v.tokens[0];
    const kind = state.kind.get(token.region);
    if (token.path != .empty or !(kind == .stack or kind == .param)) return v;
    var out = v.*;
    out.array = .{ .count = shape.count, .element = try c.tables.intern(shape.element), .kind = .pointer };
    return value_.make(c.arena, out);
}

/// get(len(operands) - 1). Asserts an operand: the export reader rejects a
/// cast without one (OPERAND_ARITY), and a type-prefix tag has its prefix.
fn last(c: *Checker, state: *State, ops: Operands) Error!*const Value {
    std.debug.assert(ops.len() != 0);
    return operands_.get(c, state, ops, ops.len() - 1);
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
    const bounds: integer_.Bounds = .{ .signed = signed, .bits = width };
    const low = try bounds.low(c.arena);
    const high = try bounds.high(c.arena);
    var number = integer.constant.integer;
    if (truncate) number = try integer_.wrap(c.arena, number, low, high);
    if (low.order(number) == .gt or number.order(high) == .gt) return &Value.empty;
    return value_.make(c.arena, .{ .constant = .{ .integer = number } });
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
