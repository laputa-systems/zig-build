//! The fields family: struct field pointers with their projected-field
//! witness and u16 word views, aggregate construction and projection, and
//! field_parent_ptr.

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

pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    return switch (tag) {
        .struct_field_ptr_index_0 => fieldAddress(c, state, position, node, try operands_.get(c, state, ops, 1), 0),
        .struct_field_ptr_index_1 => fieldAddress(c, state, position, node, try operands_.get(c, state, ops, 1), 1),
        .struct_field_ptr_index_2 => fieldAddress(c, state, position, node, try operands_.get(c, state, ops, 1), 2),
        .struct_field_ptr_index_3 => fieldAddress(c, state, position, node, try operands_.get(c, state, ops, 1), 3),
        .struct_field_ptr => switch (node.detail) {
            .field_origin => |origin| fieldAddress(c, state, position, node, try operands_.get(c, state, ops, 1), origin.index),
            else => elementPointer(c, state, position, node, ops, tag),
        },
        .aggregate_init => aggregateInit(c, state, ops),
        .agg_field_val => aggregateField(c, state, position, node, ops),
        .field_parent_ptr => fieldParent(c, state, node, ops),
        else => unreachable,
    };
}

fn fieldOrigin(node: Body.Node) ?facts.FieldOrigin {
    return switch (node.detail) {
        .field_origin => |origin| origin,
        else => null,
    };
}

/// The reference's field_address without function tables, which only the
/// function-tables family creates.
fn fieldAddress(c: *Checker, state: *State, position: u32, node: Body.Node, base: *const Value, field: u32) Error!*const Value {
    if (c.options.strict and state.env.contains(node.number)) try c.unknown("loop-borrow-reuse");
    var projected = try projectField(c, base, field, state.loc, .{ .frame = c.root, .inst = node.number }, fieldOrigin(node));
    const result_type = c.body.resultType(position) orelse "";
    const array = types.arrayPointer(result_type) catch |err| switch (err) {
        error.IntegerRange => null,
    };
    if (array) |shape| {
        if (std.mem.eql(u8, shape.element, "u16") and shape.count <= 64 and !base.poison and
            base.initialization == .definite and base.tokens.len == 1)
        {
            const parent = base.tokens[0];
            const flow = try c.dataflow();
            const source = flow.source(&c.body, position, 0);
            if (source != null and isTag(c.body.at(source.?), .alloc) and parent.path == .empty and
                state.kind.get(parent.region) == .stack and projected.constant == .none)
            {
                projected.constant = .{ .word_range = .{ .field = projected.tokens[0].path, .capacity = shape.count, .start = 0, .length = shape.count } };
            }
        }
    }
    return value_.make(c.arena, projected);
}

pub fn isTag(node: Body.Node, tag: facts.AirTag) bool {
    return node.tag == .air and node.tag.air == tag;
}

/// The reference's project_field.
fn projectField(c: *Checker, base: *const Value, field: u32, location: value_.LocationId, identity: value_.Identity, origin: ?facts.FieldOrigin) Error!Value {
    var witness: value_.Constant = .none;
    if (origin) |known| {
        if (known.index == field and base.tokens.len == 1 and !base.poison and base.initialization == .definite) {
            const parent = base.tokens[0];
            var exact = true;
            for (c.tables.steps(parent.path)) |step| exact = exact and step.index != .unknown;
            if (!c.tables.isSummary(parent.region) and exact) {
                witness = .{ .projected_field = .{ .container = known.container, .index = known.index, .parent_borrow = parent.borrow, .parent_identity = parent.identity } };
            }
        }
    }
    const tokens = try c.arena.alloc(Token, base.tokens.len);
    for (tokens, base.tokens) |*slot, token| {
        slot.* = .{
            .region = token.region,
            .path = try c.tables.append(token.path, .{ .kind = .field, .index = .{ .number = field } }),
            .borrow = location,
            .identity = identity,
        };
    }
    return .{ .tokens = value_.tokenSet(tokens), .poison = base.poison, .initialization = base.initialization, .constant = witness };
}

/// The reference's shared rule for struct_field_ptr without a field origin,
/// ptr_elem_ptr and slice_elem_ptr.
pub fn elementPointer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    if (c.options.strict and state.env.contains(node.number)) try c.unknown("loop-borrow-reuse");
    var base = try operands_.get(c, state, ops, 1);
    var index: value_.StepIndex = .unknown;
    if (ops.len() > 2) {
        const known = try operands_.evaluate(c, state, ops.at(2));
        if (!known.poison and known.initialization == .definite) {
            if (try c.integerConstant(known)) |number| index = .{ .number = number };
        }
    }
    var kind: value_.StepKind = if (tag == .struct_field_ptr) .field else .elem;
    const array_slice = tag == .slice_elem_ptr and base.array != null and base.array.?.kind == .slice;
    const array_pointer = tag == .ptr_elem_ptr and base.array != null and base.array.?.kind == .pointer;
    if (array_slice or array_pointer) {
        const length = base.array.?.count;
        var valid = index == .number and index.number >= 0 and @as(u64, @intCast(index.number)) < length and base.tokens.len == 1;
        for (base.tokens) |token| {
            valid = valid and c.tables.regionKey(token.region) == .stack and token.path == .empty;
        }
        if (!valid) try c.unknown("array-slice-bounds");
        kind = .field;
        var copy = base.*;
        copy.poison = base.poison or !valid;
        base = try value_.make(c.arena, copy);
    }
    const tokens = try c.arena.alloc(Token, base.tokens.len);
    for (tokens, base.tokens) |*slot, token| {
        slot.* = .{
            .region = token.region,
            .path = try c.tables.append(token.path, .{ .kind = kind, .index = index }),
            .borrow = state.loc,
            .identity = .{ .frame = c.root, .inst = node.number },
        };
    }
    var out: Value = .{ .tokens = value_.tokenSet(tokens), .poison = base.poison };
    switch (base.constant) {
        .word_range => |view| {
            const result_type = c.body.resultType(position) orelse "";
            if (index == .number and index.number >= 0 and @as(u64, @intCast(index.number)) < view.length and
                (std.mem.eql(u8, result_type, "*u16") or std.mem.eql(u8, result_type, "*const u16")))
            {
                var narrowed = view;
                narrowed.start = view.start + @as(u64, @intCast(index.number));
                narrowed.length = 1;
                out.constant = .{ .word_range = narrowed };
            }
        },
        else => {},
    }
    if (tag == .slice_elem_ptr and base.length == .zero and base.tokens.len == 0) {
        try c.unknown("unknown-provenance");
        out.poison = true;
    }
    return value_.make(c.arena, out);
}

fn aggregateInit(c: *Checker, state: *State, ops: Operands) Error!*const Value {
    const count = if (ops.len() == 0) 0 else ops.len() - 1;
    const fields = try c.arena.alloc(*const Value, count);
    for (fields, 1..) |*slot, index| slot.* = try operands_.evaluate(c, state, ops.at(index));
    return value_.aggregate(c.arena, fields);
}

fn aggregateField(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands) Error!*const Value {
    const base = try operands_.get(c, state, ops, 0);
    if (ops.len() == 0) return c.portMissing(.@"reference-raises");
    const index: ?usize = switch (ops.at(ops.len() - 1)) {
        .real => |field| switch (field.value) {
            .constant => |constant| switch (constant) {
                .integer => |integer| switch (integer) {
                    .small => |n| std.math.cast(usize, n),
                    .big => null,
                },
                else => null,
            },
            else => null,
        },
        .type_prefix => null,
    };
    var out: *const Value = switch (base.constant) {
        .active_union_field => |active| try unionPayload(c, position, node, ops, base, active, index),
        else => if (index != null and index.? < base.fields.len)
            base.fields[index.?]
        else
            try value_.make(c.arena, .{ .poison = base.poison }),
    };
    if (base.initialization == .partial) {
        var copy = out.*;
        copy.initialization = .partial;
        copy.poison = true;
        copy.constant = .none;
        out = try value_.make(c.arena, copy);
    }
    if (base.fields.len == 0) try c.unknown("aggregate-field");
    return out;
}

/// The payload of the active union field, when the projection names that
/// field as the union's own type.
fn unionPayload(c: *Checker, position: u32, node: Body.Node, ops: Operands, base: *const Value, active: value_.ActiveUnionField, index: ?usize) Error!*const Value {
    const member: ?value_.Int = switch (node.detail) {
        .union_member => |n| if (std.math.cast(i64, n)) |small| .{ .small = small } else try .fromUnsigned(c.arena, @intCast(n)),
        else => null,
    };
    const same_field = index != null and index.? == active.field.index and member != null and member.?.eql(active.number);
    const grouped = member != null and active.capture != null and active.capture.?.frame == c.root and
        active.capture.?.projection == node.number and switch (ops.at(0)) {
        .real => |real| Body.ref(real) == active.capture.?.source,
        .type_prefix => false,
    };
    const result_type = c.body.resultType(position) orelse "";
    const union_type = @import("casts.zig").sourceType(c, ops.at(0)) orelse "";
    if (!base.poison and (same_field or grouped) and std.mem.eql(u8, result_type, c.tables.f.string(active.field.payload_type)) and
        std.mem.eql(u8, union_type, c.tables.string(active.union_type)) and active.field.index < base.fields.len)
        return base.fields[active.field.index];
    try c.unknown("union-payload");
    return &Value.poisoned;
}

fn fieldParent(c: *Checker, state: *State, node: Body.Node, ops: Operands) Error!*const Value {
    const origin = fieldOrigin(node) orelse {
        try c.unknown("unsupported:field_parent_ptr");
        return &Value.poisoned;
    };
    const field = try operands_.get(c, state, ops, 0);
    switch (field.constant) {
        .projected_field => |witness| if (witness.container == origin.container and witness.index == origin.index and
            field.tokens.len == 1 and !field.poison and field.initialization == .definite)
        {
            const token = field.tokens[0];
            const steps = c.tables.steps(token.path);
            const last_matches = steps.len != 0 and steps[steps.len - 1].eql(.{ .kind = .field, .index = .{ .number = witness.index } });
            if (last_matches and !c.tables.isSummary(token.region) and !state.suspended.contains(token)) {
                const tokens = try c.arena.alloc(Token, 1);
                tokens[0] = .{
                    .region = token.region,
                    .path = try c.tables.prefix(token.path, steps.len - 1),
                    .borrow = witness.parent_borrow,
                    .identity = witness.parent_identity,
                };
                return value_.make(c.arena, .{ .tokens = tokens });
            }
        },
        else => {},
    }
    try c.unknown("field-parent-provenance");
    return &Value.poisoned;
}
