//! The errors family: error unions wrapped and unwrapped by exit kind, try
//! with its error arm, error-union refinement through pointers, the payload
//! slot of a returned error union, and the error builtins that fold in
//! scalar().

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
const operands_ = @import("operands.zig");
const Operands = operands_.Operands;
const memory = @import("memory.zig");
const scalars = @import("scalars.zig");
const fields = @import("fields.zig");

pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    switch (tag) {
        .wrap_errunion_err => {
            if (ops.len() == 0) return value_.make(c.arena, .{ .exit_kind = .@"error" });
            return withExitKind(c, try operands_.get(c, state, ops, ops.len() - 1), .@"error");
        },
        .unwrap_errunion_err => {
            const wrapped = if (ops.len() == 0) &Value.empty else try operands_.get(c, state, ops, ops.len() - 1);
            return if (wrapped.exit_kind == .@"error") withExitKind(c, wrapped, .normal) else &Value.empty;
        },
        .is_non_err => {
            const source = try operands_.get(c, state, ops, 0);
            return switch (source.exit_kind) {
                .success, .@"error" => value_.make(c.arena, .{ .constant = .{ .boolean = source.exit_kind != .@"error" } }),
                else => &Value.empty,
            };
        },
        .wrap_errunion_payload => return withExitKind(c, try last(c, state, ops), .success),
        .unwrap_errunion_payload, .unwrap_errunion_payload_ptr => return withExitKind(c, try last(c, state, ops), .normal),
        .errunion_payload_ptr_set => return payloadSlot(c, state, position, node, ops),
        .error_cast => return last(c, state, ops),
        .is_non_err_ptr => {
            const pointer = try operands_.get(c, state, ops, 0);
            const wrapped = try memory.memoryLoad(c, state, pointer);
            if (!pointer.poison and pointer.initialization == .definite and !wrapped.poison and wrapped.initialization == .definite and
                (wrapped.exit_kind == .success or wrapped.exit_kind == .@"error"))
                return value_.make(c.arena, .{ .constant = .{ .boolean = wrapped.exit_kind != .@"error" } });
            return &Value.empty;
        },
        .unwrap_errunion_err_ptr => {
            try memory.use(c, state, try operands_.get(c, state, ops, 0), false);
            return &Value.empty;
        },
        .int_from_error, .error_from_int, .error_name, .error_set_has_value, .cmp_lte_errors_len => return scalars.scalar(c, state, ops, tag, c.body.resultType(position)),
        else => unreachable,
    }
}

/// get(len(operands) - 1). Asserts an operand: the export reader rejects an
/// instruction without the operands OPERAND_ARITY gives its tag.
fn last(c: *Checker, state: *State, ops: Operands) Error!*const Value {
    std.debug.assert(ops.len() != 0);
    return operands_.get(c, state, ops, ops.len() - 1);
}

fn withExitKind(c: *Checker, v: *const Value, kind: value_.ExitKind) Error!*const Value {
    var copy = v.*;
    copy.exit_kind = kind;
    return value_.make(c.arena, copy);
}

/// try, try_cold and try_ptr: the error arm runs on a copy of the state
/// unless the operand is a known success, and the state continues with the
/// unwrapped payload unless it is a known error.
pub fn try_(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands) Error![]*State {
    const v = try operands_.get(c, state, ops, 0);
    var outputs: std.ArrayList(*State) = .empty;
    if (v.exit_kind != .success) {
        if (v.exit_kind == .normal or v.exit_kind == .unknown) try c.unknown("error-refinement");
        if (node.arms.len != 0) {
            const copy = try state.clone(c.arena);
            const seed = try c.arena.alloc(*State, 1);
            seed[0] = copy;
            try outputs.appendSlice(c.arena, try c.walk(seed, c.body.arm(position, 0)));
        }
    }
    if (v.exit_kind != .@"error") {
        try state.env.put(c.arena, node.number, try withExitKind(c, v, .normal));
        try outputs.append(c.arena, state);
    }
    return outputs.items;
}

/// The reference's errunion_payload_ptr_set: a payload pointer into the
/// returned error union's stack slot when every other use of the slot reads
/// or tests it.
fn payloadSlot(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands) Error!*const Value {
    const base = try operands_.get(c, state, ops, 0);
    const flow = try c.dataflow();
    const field_count: ?u32 = switch (node.detail) {
        .payload_fields => |count| count,
        else => null,
    };
    if (flow.source(&c.body, position, 0)) |slot| {
        if (fields.isTag(c.body.at(slot), .ret_ptr) and field_count != null and field_count.? <= control.region_limit and
            !base.poison and base.initialization == .definite and base.tokens.len == 1 and slotReadOnly(c, flow, slot, position))
        {
            const token = base.tokens[0];
            if (token.path == .empty and !c.tables.isSummary(token.region) and state.kind.get(token.region) == .stack) {
                const tokens = try c.arena.alloc(Token, 1);
                tokens[0] = token;
                tokens[0].path = try c.tables.path(&.{.{ .kind = .payload, .index = .{ .number = 0 } }});
                const out = try value_.make(c.arena, .{ .tokens = tokens });
                try memory.memoryStore(c, state, base, try value_.make(c.arena, .{ .exit_kind = .success, .poison = true }), false);
                const undefined_fields = try c.arena.alloc(*const Value, field_count.?);
                for (undefined_fields) |*slot_field| slot_field.* = &Value.undefined_value;
                try memory.memoryStore(c, state, out, try value_.aggregate(c.arena, undefined_fields), false);
                return out;
            }
        }
    }
    try c.unknown("error-union-payload-slot");
    return &Value.poisoned;
}

fn slotReadOnly(c: *Checker, flow: *const @import("dataflow.zig"), slot: u32, position: u32) bool {
    for (flow.usesOf(c.body.at(slot).number)) |use| {
        if (use.position == position) continue;
        const user = c.body.tagName(use.position);
        const reads = std.mem.eql(u8, user, "ret_load") or std.mem.eql(u8, user, "is_err_ptr") or std.mem.eql(u8, user, "is_non_err_ptr");
        if (!reads or use.operand != 0) return false;
    }
    return true;
}
