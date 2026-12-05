//! The unions family: set_union_tag stores the active field, get_union_tag
//! reads its tag, is_named_enum_value proves a tag read from an active
//! field, and union_init and tag_name follow the reference's generic rules.

const std = @import("std");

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
const memory = @import("memory.zig");
const scalars = @import("scalars.zig");
const casts = @import("casts.zig");
const fields = @import("fields.zig");

pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    switch (tag) {
        .set_union_tag => {
            try setTag(c, state, position, node, ops);
            return &Value.empty;
        },
        .get_union_tag => return getTag(c, state, position, ops),
        .is_named_enum_value => return namedEnumValue(c, state, position, ops),
        .tag_name => return scalars.scalar(c, state, ops, tag, c.body.resultType(position)),
        .union_init => {
            if (ops.len() == 0) return c.portMissing(.@"reference-raises");
            return operands_.get(c, state, ops, ops.len() - 1);
        },
        else => unreachable,
    }
}

fn setTag(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands) Error!void {
    const pointer = try operands_.get(c, state, ops, 0);
    const real = c.body.operands(position);
    var stored: *const Value = &Value.poisoned;
    const field: ?facts.UnionField = switch (node.detail) {
        .union_field => |union_field| union_field,
        else => null,
    };
    if (field) |union_field| if (union_field.index < control.region_limit and pointer.tokens.len == 1 and !pointer.poison and
        pointer.initialization == .definite and real.len != 0)
    {
        if (real.len < 2) return c.portMissing(.@"reference-raises");
        if (real[1].value == .constant) {
            const token = pointer.tokens[0];
            const literal = real[1];
            const pointer_type = casts.sourceType(c, .{ .real = real[0] }) orelse "";
            var plain_path = true;
            for (c.tables.steps(token.path)) |step| {
                plain_path = plain_path and (step.kind == .field or step.kind == .payload) and step.index == .number;
            }
            const literal_type = if (literal.type_name) |name| c.tables.f.string(name) else "";
            if (state.kind.get(token.region) == .stack and !state.status.contains(token.region) and
                !state.uncertain.contains(token.region) and !c.tables.isSummary(token.region) and plain_path and
                std.mem.startsWith(u8, pointer_type, "*") and literal.value.constant == .integer and literal_type.len != 0)
            {
                const variant_fields = try c.arena.alloc(*const Value, union_field.index + 1);
                @memset(variant_fields, &Value.poisoned);
                stored = try value_.make(c.arena, .{
                    .fields = variant_fields,
                    .constant = .{ .active_union_field = .{
                        .union_type = try c.tables.intern(pointer_type[1..]),
                        .number = .fromFacts(c.tables.f, literal.value.constant.integer),
                        .tag_type = literal.type_name.?,
                        .field = union_field,
                    } },
                    .poison = !std.mem.eql(u8, c.tables.f.string(union_field.payload_type), "void"),
                });
            }
        }
    };
    if (stored.constant == .none) try c.unknown("unsupported:set_union_tag");
    try memory.memoryStore(c, state, pointer, stored, false);
}

/// The tag of an active union field, else scalar() over the operands.
fn getTag(c: *Checker, state: *State, position: u32, ops: Operands) Error!*const Value {
    const base = try operands_.get(c, state, ops, 0);
    const result_type = c.body.resultType(position);
    switch (base.constant) {
        .active_union_field => |active| {
            const union_type = casts.sourceType(c, ops.at(0)) orelse "";
            if (result_type != null and std.mem.eql(u8, c.tables.f.string(active.tag_type), result_type.?) and
                std.mem.eql(u8, union_type, c.tables.string(active.union_type)) and
                base.initialization == .definite and !base.poison)
                return value_.make(c.arena, .{ .constant = .{ .named_union_tag = .{ .tag_type = active.tag_type, .number = active.number } } });
            try c.unknown("union-discriminant");
            return &Value.poisoned;
        },
        else => return scalars.scalar(c, state, ops, .get_union_tag, result_type),
    }
}

fn namedEnumValue(c: *Checker, state: *State, position: u32, ops: Operands) Error!*const Value {
    if (c.body.operands(position).len != 1) return scalars.scalar(c, state, ops, .is_named_enum_value, c.body.resultType(position));
    const flow = try c.dataflow();
    const source = flow.source(&c.body, position, 0) orelse return &Value.empty;
    const result_type = c.body.resultType(position) orelse "";
    if (!fields.isTag(c.body.at(source), .get_union_tag) or !std.mem.eql(u8, result_type, "bool")) return &Value.empty;
    const bound = state.env.get(c.body.at(source).number) orelse return &Value.empty;
    const source_type = c.body.resultType(source);
    switch (bound.constant) {
        .named_union_tag => |tag| if (source_type != null and std.mem.eql(u8, c.tables.f.string(tag.tag_type), source_type.?) and
            !bound.poison and bound.initialization == .definite and bound.tokens.len == 0 and bound.fields.len == 0)
            return value_.make(c.arena, .{ .constant = .{ .boolean = true } }),
        else => {},
    }
    return &Value.empty;
}
