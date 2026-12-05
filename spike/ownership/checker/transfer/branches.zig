//! The branches family: cond_br and switch_br. Each arm the predicate leaves
//! possible runs on its own copy of the state, cond_br records the
//! predicate's truth as an assumption, and the arms' outputs are joined.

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

/// The reference's cond_br and switch_br transfer with branch_states.
pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error![]*State {
    const f = c.tables.f;
    if (node.arms.len == 0) {
        try c.unknown(if (tag == .cond_br) "unsupported:cond_br" else "unsupported:switch_br");
        return c.single(state);
    }
    const predicate: ?operands_.Operand = if (ops.len() != 0) ops.at(0) else null;
    const ref: ?value_.Inst = if (predicate) |p| switch (p) {
        .real => |real| Body.ref(real),
        .type_prefix => null,
    } else null;
    const known = if (predicate) |p| try operands_.evaluate(c, state, p) else &Value.empty;
    var truth: ?bool = if (ref) |r| state.assumptions.get(r) else null;
    if (known.constant == .boolean) truth = known.constant.boolean;
    const conditional = tag == .cond_br and node.arms.len == 2;
    const cases: ?facts.Range = switch (node.detail) {
        .switch_cases => |range| range,
        else => null,
    };

    var indices: std.ArrayList(usize) = .empty;
    for (0..node.arms.len) |index| try indices.append(c.arena, index);
    if (cases) |all| {
        if (known.constant == .integer and known.initialization == .definite and !known.poison and
            known.tokens.len == 0 and known.fields.len == 0)
        {
            const number = known.constant.integer;
            var matches: std.ArrayList(usize) = .empty;
            for (0..all.len) |index| {
                if (labelsContain(f, f.switch_cases[all.start + index], number)) try matches.append(c.arena, index);
            }
            if (matches.items.len != 0) {
                indices = matches;
            } else if (all.len < node.arms.len) {
                indices.clearRetainingCapacity();
                try indices.append(c.arena, all.len);
            }
        }
    }

    var source: ?value_.Inst = null;
    if (cases != null) {
        if (c.body.source(position, 0)) |selector_position| {
            const selector = c.body.at(selector_position);
            const selector_operands = c.body.operands(selector_position);
            if (selector.tag == .air and selector.tag.air == .get_union_tag and selector_operands.len != 0) {
                source = Body.ref(selector_operands[0]);
            }
        }
    }
    const union_value: ?*const Value = if (source) |s| state.env.get(s) else null;

    var branches: std.ArrayList(*State) = .empty;
    for (indices.items) |index| {
        if (conditional) {
            if (truth) |known_truth| if ((index == 0) != known_truth) continue;
        }
        const seed = try state.clone(c.arena);
        seed.flow = .next;
        seed.result = &Value.empty;
        if (conditional and truth == null) {
            if (ref) |r| try seed.assumptions.put(c.arena, r, index == 0);
        }
        if (source != null and union_value != null and cases != null) {
            const all = cases.?;
            const labels: facts.Range = if (index < all.len) f.switch_cases[all.start + index] else .empty;
            if (grouped(f, labels)) try seed.env.put(c.arena, source.?, &Value.poisoned);
        }
        for (try c.walk(try c.single(seed), c.body.arm(position, index))) |output| {
            if (output.flow == .next) try output.env.put(c.arena, node.number, &Value.empty);
            try branches.append(c.arena, output);
        }
    }
    return c.join(branches.items, .branch, node.number);
}

fn labelsContain(f: *const facts.Facts, labels: facts.Range, number: facts.Integer) bool {
    for (f.switch_intervals[labels.start..labels.end()]) |interval| {
        if (value_.integerOrder(f, interval.low, number) != .gt and value_.integerOrder(f, number, interval.high) != .gt) return true;
    }
    return false;
}

/// Whether a case has several labels or a range, so that a union capture
/// cannot name one field.
fn grouped(f: *const facts.Facts, labels: facts.Range) bool {
    if (labels.len > 1) return true;
    for (f.switch_intervals[labels.start..labels.end()]) |interval| {
        if (value_.integerOrder(f, interval.low, interval.high) != .eq) return true;
    }
    return false;
}
