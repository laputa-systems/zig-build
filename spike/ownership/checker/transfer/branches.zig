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
            if (grouped(f, labels)) try captureUnion(c, seed, position, index, labels, source.?, union_value.?, known);
        }
        for (try c.walk(try c.single(seed), c.body.arm(position, index))) |output| {
            if (output.flow == .next) try output.env.put(c.arena, node.number, &Value.empty);
            try branches.append(c.arena, output);
        }
    }
    return c.join(branches.items, .branch, node.number);
}

fn labelsContain(f: *const facts.Facts, labels: facts.Range, number: value_.Int) bool {
    for (f.switch_intervals[labels.start..labels.end()]) |interval| {
        if (value_.Int.fromFacts(f, interval.low).order(number) != .gt and number.order(.fromFacts(f, interval.high)) != .gt) return true;
    }
    return false;
}

/// A grouped case keeps an active union field when the arm starts with the
/// projection of a member among its labels, which agg_field_val then
/// accepts as the payload; any other union value becomes poison.
fn captureUnion(c: *Checker, seed: *State, position: u32, index: usize, labels: facts.Range, source: value_.Inst, union_value: *const Value, known: *const Value) Error!void {
    const f = c.tables.f;
    const active = switch (union_value.constant) {
        .active_union_field => |active| active,
        else => return seed.env.put(c.arena, source, &Value.poisoned),
    };
    const same_number = switch (known.constant) {
        .integer => |number| active.number.eql(number),
        .boolean => |b| active.number.eql(.{ .small = @intFromBool(b) }),
        else => false,
    };
    if (union_value.poison or !same_number) return seed.env.put(c.arena, source, &Value.poisoned);
    const arm = c.body.arm(position, index);
    if (arm.len == 0) return;
    const first: u32 = arm.start;
    const capture = c.body.at(first);
    if (capture.tag != .air or capture.tag.air != .agg_field_val) return;
    const capture_operands = c.body.operands(first);
    if (capture_operands.len == 0 or Body.ref(capture_operands[0]) != source) return;
    const member = switch (capture.detail) {
        .union_member => |n| n,
        else => return,
    };
    const member_number: value_.Int = if (std.math.cast(i64, member)) |small| .{ .small = small } else try .fromUnsigned(c.arena, @intCast(member));
    var covered = false;
    for (f.switch_intervals[labels.start..labels.end()]) |interval| {
        const low: value_.Int = .fromFacts(f, interval.low);
        const high: value_.Int = .fromFacts(f, interval.high);
        covered = covered or (low.order(member_number) != .gt and member_number.order(high) != .gt);
    }
    if (!covered) return;
    var selected = active;
    selected.capture = .{ .frame = c.frame, .source = source, .projection = capture.number };
    var copy = union_value.*;
    copy.constant = .{ .active_union_field = selected };
    try seed.env.put(c.arena, source, try value_.make(c.arena, copy));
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
