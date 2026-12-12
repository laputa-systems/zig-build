//! The loops family: loop, loop_switch_br and repeat. A loop whose body
//! counts a stack slot up to a known bound runs once per counted iteration,
//! carrying the selected back-edge states of each iteration into the next;
//! any other loop runs its body until the widened, normalized and selected
//! head states and the joined exits repeat, at most max_iterations times.

const std = @import("std");

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const state_ = @import("../domain/state.zig");
const State = state_.State;
const Join = @import("../domain/join.zig").Join;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const Body = @import("Body.zig");

/// The reference's iteration bound of a loop that is not counted.
pub const max_iterations = 32;

/// The reference's loop transfer without the teardown shape, which only a
/// loop that calls a function a free contract binds has.
pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node) Error![]*State {
    if (node.arms.len == 0) return c.single(state);
    const body = c.body.arm(position, 0);
    const limit = try countedIterations(c, position, node, state);
    if (limit == null and try callsFreeContract(c, body)) return c.portMissing(.allocators);
    const join_model: Join = .{ .tables = c.tables, .arena = c.arena };
    const rounds: u64 = if (limit) |counted| @min(counted, c.options.visit_budget + 1) else max_iterations;

    var head: []*State = try c.single(try state.clone(c.arena));
    var previous: ?[]const [32]u8 = null;
    var exits: []*State = &.{};
    var exhausted = true;
    var iteration: u64 = 0;
    while (iteration < rounds) : (iteration += 1) {
        var produced: std.ArrayList(*State) = .empty;
        c.iterations += 1;
        for (head) |head_state| {
            const body_state = try head_state.clone(c.arena);
            body_state.flow = .next;
            try produced.appendSlice(c.arena, try c.walk(try c.single(body_state), body));
        }
        var backedges: std.ArrayList(*State) = .empty;
        var leaving: std.ArrayList(*State) = .empty;
        try leaving.appendSlice(c.arena, exits);
        for (produced.items) |output| {
            if (output.flow == .repeat) {
                output.flow = .next;
                try backedges.append(c.arena, output);
                continue;
            }
            if (output.flow == .br and output.flow.br == node.number) output.flow = .next;
            if (limit == null) try join_model.normalize(output);
            try leaving.append(c.arena, output);
        }
        exits = try c.join(leaving.items, .loop_exit, node.number);
        if (backedges.items.len == 0) {
            exhausted = false;
            break;
        }
        if (limit != null) {
            if (c.exits.items.len > @max(32, 4 * c.options.alternatives)) try c.boundReturns();
            head = try c.select(backedges.items, .{ .join = .{ .kind = .loop, .inst = node.number, .flow = .next } });
            continue;
        }
        if (iteration == 0 and produced.items.len == 1 and backedges.items.len == 1) {
            head = backedges.items;
            continue;
        }
        const widened = try c.arena.alloc(*State, head.len + backedges.items.len);
        @memcpy(widened[0..head.len], head);
        @memcpy(widened[head.len..], backedges.items);
        try join_model.widenLoop(widened);
        for (backedges.items) |backedge| try join_model.normalize(backedge);
        head = try c.select(backedges.items, .{ .join = .{ .kind = .loop, .inst = node.number, .flow = .next } });
        const signature = try fixpointSignature(c, head, exits);
        if (previous) |earlier| {
            if (std.mem.eql([32]u8, earlier, signature)) {
                exhausted = false;
                break;
            }
        }
        previous = signature;
    }
    if (exhausted) try c.unknown("budget:loop");
    return exits;
}

/// The pair of state_signature sets the reference compares between
/// iterations: the head states', then a separator, then the exits'.
fn fixpointSignature(c: *Checker, head: []const *State, exits: []const *State) Error![]const [32]u8 {
    const separator: [32]u8 = @splat(0xff);
    const part_head = try signatureSet(c, head);
    const part_exits = try signatureSet(c, exits);
    const all = try c.arena.alloc([32]u8, part_head.len + 1 + part_exits.len);
    @memcpy(all[0..part_head.len], part_head);
    all[part_head.len] = separator;
    @memcpy(all[part_head.len + 1 ..], part_exits);
    return all;
}

fn signatureSet(c: *Checker, states: []const *State) Error![]const [32]u8 {
    const keys = try c.arena.alloc([32]u8, states.len);
    for (keys, states) |*slot, state| {
        defer _ = c.scratch_arena.reset(.retain_capacity);
        slot.* = try state_.signature(c.tables, c.scratch_arena.allocator(), state, .soft_signature);
    }
    std.mem.sort([32]u8, keys, {}, struct {
        fn lessThan(_: void, a: [32]u8, b: [32]u8) bool {
            return std.mem.order(u8, &a, &b) == .lt;
        }
    }.lessThan);
    var kept: usize = 0;
    for (keys) |key| {
        if (kept != 0 and std.mem.eql(u8, &keys[kept - 1], &key)) continue;
        keys[kept] = key;
        kept += 1;
    }
    return keys[0..kept];
}

fn callsFreeContract(c: *Checker, range: facts.Range) Error!bool {
    for (range.start..range.end()) |p| {
        const position: u32 = @intCast(p);
        const node = c.body.at(position);
        if (node.tag == .air) switch (node.tag.air) {
            .call, .call_always_tail, .call_never_inline, .call_never_tail => {
                const real = c.body.operands(position);
                if (real.len != 0 and real[0].value == .function) {
                    if (c.instances.get(real[0].value.function)) |found| {
                        if (found.count == 1) {
                            if (try c.bindContract(found.first, c.body.resultType(position), null, null)) |contract| switch (contract.effect) {
                                .@"free-one", .@"free-many", .@"free-slice" => return true,
                                else => {},
                            };
                        }
                    }
                }
            },
            else => {},
        };
        for (0..node.arms.len) |index| {
            if (try callsFreeContract(c, c.body.arm(position, index))) return true;
        }
    }
    return false;
}

fn definedIn(c: *Checker, range: facts.Range, number: value_.Inst) bool {
    for (range.start..range.end()) |p| {
        const position: u32 = @intCast(p);
        const node = c.body.at(position);
        if (node.number == number) return true;
        for (0..node.arms.len) |index| {
            if (definedIn(c, c.body.arm(position, index), number)) return true;
        }
    }
    return false;
}

fn isTag(node: Body.Node, tag: facts.AirTag) bool {
    return node.tag == .air and node.tag.air == tag;
}

fn hasResultType(c: *Checker, position: u32, name: []const u8) bool {
    const result_type = c.body.resultType(position) orelse return false;
    return std.mem.eql(u8, result_type, name);
}

/// Operand equality with the reference's Operand('ref', NUMBER), which has no
/// type.
fn isRef(operand: facts.Operand, number: value_.Inst) bool {
    const ref = Body.ref(operand) orelse return false;
    return ref == number and operand.type_name == null;
}

fn typeIs(c: *Checker, operand: facts.Operand, name: []const u8) bool {
    const type_name = operand.type_name orelse return false;
    return std.mem.eql(u8, c.tables.f.string(type_name), name);
}

/// The reference's counted_iterations: the bound minus the slot's initial
/// count, plus one, for the loop shape
///   load slot; block { bit_cast; [bit_cast bound;] cmp_lt; cond_br {..} { br } };
///   add 1; store slot; repeat
/// or null for any other loop.
fn countedIterations(c: *Checker, position: u32, node: Body.Node, state: *const State) Error!?u64 {
    if (!isTag(node, .loop) or c.body.operands(position).len != 0 or node.arms.len != 1) return null;
    const body = c.body.arm(position, 0);
    if (body.len != 5) return null;
    const load_at = body.start;
    const block_at = body.start + 1;
    const add_at = body.start + 2;
    const store_at = body.start + 3;
    const repeat_at = body.start + 4;
    const load = c.body.at(load_at);
    const block = c.body.at(block_at);
    const add = c.body.at(add_at);
    const store = c.body.at(store_at);
    const repeat = c.body.at(repeat_at);
    if (!isTag(load, .load) or !isTag(block, .block) or !isTag(add, .add) or !isTag(repeat, .repeat)) return null;
    if (!isTag(store, .store) and !isTag(store, .store_safe)) return null;
    if (!hasResultType(c, load_at, "usize")) return null;
    const load_operands = c.body.operands(load_at);
    if (load_operands.len != 1 or load_operands[0].value != .ref) return null;
    if (c.body.operands(block_at).len != 0 or block.arms.len != 1) return null;
    const guarded = c.body.arm(block_at, 0);
    if (guarded.len != 3 and guarded.len != 4) return null;
    if (!hasResultType(c, add_at, "usize")) return null;
    const add_operands = c.body.operands(add_at);
    if (add_operands.len != 2 or !isRef(add_operands[0], load.number) or !isOne(c, add_operands[1])) return null;
    const store_operands = c.body.operands(store_at);
    if (store_operands.len != 2 or !sameRef(load_operands[0], store_operands[0]) or !isRef(store_operands[1], add.number)) return null;
    const repeat_operands = c.body.operands(repeat_at);
    if (repeat_operands.len != 1 or !isRef(repeat_operands[0], node.number)) return null;

    const cast_at = guarded.start;
    const compare_at = guarded.end() - 2;
    const branch_at = guarded.end() - 1;
    const cast = c.body.at(cast_at);
    const compare = c.body.at(compare_at);
    const branch = c.body.at(branch_at);
    const cast_operands = c.body.operands(cast_at);
    if (!isTag(cast, .bit_cast) or !hasResultType(c, cast_at, "u64") or cast_operands.len != 1 or !isRef(cast_operands[0], load.number)) return null;
    const compare_operands = c.body.operands(compare_at);
    if (!isTag(compare, .cmp_lt) or compare_operands.len != 2 or !isRef(compare_operands[0], cast.number)) return null;
    const branch_operands = c.body.operands(branch_at);
    if (!isTag(branch, .cond_br) or branch_operands.len != 1 or !isRef(branch_operands[0], compare.number) or branch.arms.len != 2) return null;
    const exit_arm = c.body.arm(branch_at, 1);
    if (exit_arm.len != 1 or !isTag(c.body.at(exit_arm.start), .br)) return null;
    const exit_target = c.body.branchTarget(exit_arm.start) orelse return null;
    if (exit_target == block.number or exit_target == node.number) return null;

    var bound: ?value_.Int = null;
    const bound_operand = compare_operands[1];
    if (guarded.len == 4) {
        const bound_cast_at = guarded.start + 1;
        const bound_cast = c.body.at(bound_cast_at);
        const bound_cast_operands = c.body.operands(bound_cast_at);
        if (!isTag(bound_cast, .bit_cast) or !hasResultType(c, bound_cast_at, "u64") or bound_cast_operands.len != 1 or
            !isRef(bound_operand, bound_cast.number)) return null;
        const bound_ref = Body.ref(bound_cast_operands[0]) orelse return null;
        if (definedIn(c, body, bound_ref)) return null;
        const bound_value = state.env.get(bound_ref) orelse return null;
        if (bound_value.poison or bound_value.initialization != .definite or bound_value.tokens.len != 0 or bound_value.fields.len != 0) return null;
        if (bound_value.constant != .integer) return null;
        bound = bound_value.constant.integer;
    } else {
        if (bound_operand.value != .constant or !typeIs(c, bound_operand, "u64")) return null;
        if (bound_operand.value.constant != .integer) return null;
        bound = .fromFacts(c.tables.f, bound_operand.value.constant.integer);
    }
    const bound_number = toU64(bound.?) orelse return null;

    const slot_ref = Body.ref(load_operands[0]) orelse return null;
    const slot = state.env.get(slot_ref) orelse return null;
    if (slot.poison or slot.initialization != .definite or slot.tokens.len != 1) return null;
    const token = slot.tokens[0];
    const initial = state.memory.get(.{ .region = token.region, .path = .empty }) orelse return null;
    if (token.path != .empty or state.kind.get(token.region) != .stack or state.status.contains(token.region) or
        state.uncertain.contains(token.region)) return null;
    if (initial.poison or initial.initialization != .definite or initial.constant != .integer) return null;
    const initial_number = toU64(initial.constant.integer) orelse return null;
    return (if (bound_number > initial_number) bound_number - initial_number else 0) +| 1;
}

fn sameRef(a: facts.Operand, b: facts.Operand) bool {
    const x = Body.ref(a) orelse return false;
    const y = Body.ref(b) orelse return false;
    return x == y and a.type_name == null and b.type_name == null;
}

/// Operand('constant', 1, 'usize'), which Python also finds equal to a true
/// constant of that type.
fn isOne(c: *Checker, operand: facts.Operand) bool {
    if (operand.value != .constant or !typeIs(c, operand, "usize")) return false;
    return switch (operand.value.constant) {
        .integer => |n| n == .small and n.small == 1,
        .bool => |b| b,
        else => false,
    };
}

/// An integer in [0, 2**64), null outside; an integer held as text is
/// parsed.
fn toU64(n: value_.Int) ?u64 {
    return switch (n) {
        .small => |small| if (small >= 0) @intCast(small) else null,
        .big => |text| std.fmt.parseInt(u64, text, 10) catch null,
    };
}
