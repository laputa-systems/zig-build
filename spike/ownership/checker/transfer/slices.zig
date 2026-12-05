//! The slices family: slice construction, ptr and len projections, element
//! pointers and values with their bounds reasons, and pointer arithmetic.

const std = @import("std");

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const Token = value_.Token;
const State = @import("../domain/state.zig").State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const Body = @import("Body.zig");
const types = @import("types.zig");
const operands_ = @import("operands.zig");
const Operands = operands_.Operands;
const memory = @import("memory.zig");
const fields = @import("fields.zig");

pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    return switch (tag) {
        .array_to_slice => arrayToSlice(c, state, try last(c, state, ops)),
        .slice_ptr => slicePointer(c, try last(c, state, ops), c.body.resultType(position) orelse ""),
        .slice_elem_ptr, .ptr_elem_ptr => fields.elementPointer(c, state, position, node, ops, tag),
        .slice => slice(c, state, position, ops),
        .ptr_add, .ptr_sub => pointerArithmetic(c, state, position, ops, tag),
        .ptr_slice_ptr_ptr, .ptr_slice_len_ptr => sliceFieldPointer(c, state, ops, tag),
        .slice_elem_val => sliceElement(c, state, position, ops),
        .array_elem_val => arrayElement(c, try operands_.get(c, state, ops, 0)),
        .slice_len => sliceLength(c, try last(c, state, ops)),
        else => unreachable,
    };
}

/// get(len(operands) - 1). Asserts an operand: the export reader rejects an
/// instruction without the operands OPERAND_ARITY gives its tag.
fn last(c: *Checker, state: *State, ops: Operands) Error!*const Value {
    std.debug.assert(ops.len() != 0);
    return operands_.get(c, state, ops, ops.len() - 1);
}

fn arrayToSlice(c: *Checker, state: *const State, base: *const Value) Error!*const Value {
    var supported = base.array != null and base.array.?.kind == .pointer and base.tokens.len == 1;
    for (base.tokens) |token| {
        const kind = state.kind.get(token.region);
        supported = supported and (c.tables.regionKey(token.region) == .stack or kind == .param) and token.path == .empty;
    }
    var out = base.*;
    out.poison = base.poison or !supported;
    if (supported) {
        const array = base.array.?;
        out.length = if (array.count == 0) .zero else .{ .count = array.count };
        out.array = .{ .count = array.count, .element = array.element, .kind = .slice };
    } else {
        out.length = .unknown;
        out.array = null;
    }
    return value_.make(c.arena, out);
}

/// A known zero integer: an int constant 0 with no tokens or fields.
fn isZero(v: *const Value) bool {
    if (v.poison or v.initialization != .definite or v.tokens.len != 0 or v.fields.len != 0) return false;
    return switch (v.constant) {
        .integer => |n| n.cast(u8) == @as(?u8, 0),
        else => false,
    };
}

fn slicePointer(c: *Checker, base: *const Value, result_type: []const u8) Error!*const Value {
    if (base.length == .zero and base.tokens.len == 0 and !base.poison and base.initialization == .definite and
        std.mem.startsWith(u8, result_type, "[*]")) return c.portMissing(.@"empty-slices");
    if (base.length == .zero and base.tokens.len == 0) {
        try c.unknown("unknown-provenance");
        return &Value.poisoned;
    }
    return base;
}

/// A non-negative integer constant as a slice length.
fn lengthOf(c: *Checker, v: *const Value) Error!?value_.Length {
    if (v.poison or v.initialization != .definite or v.constant != .integer) return null;
    const number = v.constant.integer;
    if (number.isNegative()) return null;
    if (number.eql(.zero)) return .zero;
    return .{ .count = number.cast(u64) orelse return c.portMissing(.integers) };
}

fn slice(c: *Checker, state: *State, position: u32, ops: Operands) Error!*const Value {
    const base = try operands_.get(c, state, ops, 1);
    const size = try operands_.get(c, state, ops, 2);
    const length = try lengthOf(c, size) orelse .unknown;
    var constant: value_.Constant = .none;
    switch (base.constant) {
        .word_range => |view| {
            const result_type = c.body.resultType(position) orelse "";
            if (size.constant == .integer and !size.poison and size.initialization == .definite and
                !size.constant.integer.isNegative() and
                size.constant.integer.order(try value_.Int.fromUnsigned(c.arena, view.length)) != .gt and
                (std.mem.eql(u8, result_type, "[]u16") or std.mem.eql(u8, result_type, "[]const u16")))
            {
                var narrowed = view;
                narrowed.length = size.constant.integer.cast(u64).?;
                constant = .{ .word_range = narrowed };
            }
        },
        else => {},
    }
    const out = try value_.make(c.arena, .{ .tokens = base.tokens, .poison = base.poison, .length = length, .constant = constant });
    if (types.isBytes(operands_.typeName(c.tables.f, ops.at(0)))) {
        for (out.tokens) |token| try state.byte_regions.put(c.arena, token.region, {});
    }
    return out;
}

/// The reference's element(token): the last element step, or a new one,
/// becomes an unknown element.
pub fn element(c: *Checker, token: Token) Error!Token {
    const steps = c.tables.steps(token.path);
    const parent = if (steps.len != 0 and steps[steps.len - 1].kind == .elem) try c.tables.prefix(token.path, steps.len - 1) else token.path;
    var copy = token;
    copy.path = try c.tables.append(parent, .{ .kind = .elem, .index = .unknown });
    return copy;
}

fn elements(c: *Checker, base: *const Value) Error![]const Token {
    const tokens = try c.arena.alloc(Token, base.tokens.len);
    for (tokens, base.tokens) |*slot, token| slot.* = try element(c, token);
    return value_.tokenSet(tokens);
}

fn pointerArithmetic(c: *Checker, state: *State, position: u32, ops: Operands, tag: facts.AirTag) Error!*const Value {
    const base = try operands_.get(c, state, ops, 1);
    var out: Value = .{ .tokens = try elements(c, base), .poison = base.poison };
    const real = c.body.operands(position);
    if (real.len == 2) {
        const offset = try operands_.get(c, state, ops, 2);
        if (base.tokens.len != 0 and !base.poison and base.initialization == .definite and isZero(offset)) {
            out = base.*;
            out.length = .unknown;
            out.array = null;
        }
    }
    if (tag != .ptr_add) return value_.make(c.arena, out);
    const result_type = c.body.resultType(position) orelse "";
    switch (base.constant) {
        .word_range => |view| if (std.mem.eql(u8, result_type, "[*]u16") or std.mem.eql(u8, result_type, "[*]const u16")) {
            const index = try operands_.get(c, state, ops, 2);
            if (index.constant == .integer and !index.poison and index.initialization == .definite and !index.constant.integer.isNegative() and
                index.constant.integer.order(try value_.Int.fromUnsigned(c.arena, view.length)) != .gt)
            {
                const step = index.constant.integer.cast(u64).?;
                var moved = view;
                moved.start = view.start + step;
                moved.length = view.length - step;
                out.constant = .{ .word_range = moved };
            }
        },
        else => {},
    }
    if ((std.mem.eql(u8, result_type, "[*]u8") or std.mem.eql(u8, result_type, "[*]const u8")) and base.tokens.len == 1) {
        const index = try operands_.get(c, state, ops, 2);
        const token = base.tokens[0];
        if (memory.byteOffset(c, token)) |start| {
            if (!index.poison and index.initialization == .definite and index.constant == .integer and !index.constant.integer.isNegative()) {
                const offset = try value_.Int.fromUnsigned(c.arena, start);
                const sum = try @import("../domain/integer.zig").apply(c.arena, .add, offset, index.constant.integer);
                const at = sum.cast(i64) orelse return c.portMissing(.integers);
                var moved = token;
                moved.path = if (at == 0) .empty else try c.tables.path(&.{.{ .kind = .elem, .index = .{ .number = at } }});
                const tokens = try c.arena.alloc(Token, 1);
                tokens[0] = moved;
                var replaced = base.*;
                replaced.tokens = tokens;
                replaced.length = .unknown;
                replaced.array = null;
                return value_.make(c.arena, replaced);
            }
        }
    }
    return value_.make(c.arena, out);
}

fn sliceFieldPointer(c: *Checker, state: *State, ops: Operands, tag: facts.AirTag) Error!*const Value {
    const base = try operands_.get(c, state, ops, 1);
    const step: value_.Step = .{ .kind = .slice, .index = if (tag == .ptr_slice_ptr_ptr) .ptr else .len };
    const tokens = try c.arena.alloc(Token, base.tokens.len);
    for (tokens, base.tokens) |*slot, token| {
        slot.* = token;
        slot.path = try c.tables.append(token.path, step);
    }
    return value_.make(c.arena, .{ .tokens = value_.tokenSet(tokens), .poison = base.poison });
}

fn sliceElement(c: *Checker, state: *State, position: u32, ops: Operands) Error!*const Value {
    const base = try operands_.get(c, state, ops, 0);
    const result_type = c.body.resultType(position) orelse "";
    if (std.mem.eql(u8, result_type, "intern.Pool.Chunk")) {
        if (ops.len() > 1) _ = try operands_.get(c, state, ops, 1);
        try c.unknown("slice-element-bounds");
        return &Value.poisoned;
    }
    if (base.length == .zero and base.tokens.len == 0) {
        try c.unknown("unknown-provenance");
        return &Value.poisoned;
    }
    if (base.length == .zero) return &Value.empty;
    const pointer = try value_.make(c.arena, .{ .tokens = try elements(c, base), .poison = base.poison });
    return memory.memoryLoad(c, state, pointer);
}

fn arrayElement(c: *Checker, base: *const Value) Error!*const Value {
    if (base.fields.len != 0) return value_.join(c.arena, base.fields);
    return value_.make(c.arena, .{ .tokens = base.tokens, .poison = base.poison });
}

fn sliceLength(c: *Checker, v: *const Value) Error!*const Value {
    if (v.poison) try c.unknown("unknown-provenance");
    if (v.poison or v.initialization != .definite) return &Value.empty;
    return switch (v.length) {
        .zero => value_.make(c.arena, .{ .constant = .{ .integer = .zero } }),
        .count => |n| value_.make(c.arena, .{ .constant = .{ .integer = try .fromUnsigned(c.arena, n) } }),
        .unknown => &Value.empty,
    };
}
