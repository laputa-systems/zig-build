const std = @import("std");
const facts = @import("../facts.zig");
const Body = @import("Body.zig");
const Inst = @import("../domain/value.zig").Inst;

fn air(body: *const Body, position: u32) ?facts.AirTag {
    return switch (body.at(position).tag) {
        .air => |tag| tag,
        .other => null,
    };
}

pub fn fieldIndexTag(tag: facts.AirTag) bool {
    return switch (tag) {
        .struct_field_ptr_index_0, .struct_field_ptr_index_1, .struct_field_ptr_index_2, .struct_field_ptr_index_3 => true,
        else => false,
    };
}

fn isReturn(tag: ?facts.AirTag) bool {
    const known = tag orelse return false;
    return known == .ret or known == .ret_safe;
}

fn returnsOneOperand(body: *const Body, position: u32) bool {
    const node = body.at(position);
    return isReturn(air(body, position)) and node.arms.len == 0 and node.operands.len == 1;
}

pub const Linear = struct {
    body: Body,
    parameters: facts.Range,
};

pub fn linear(body: Body) ?Linear {
    const top = body.top;
    if (top.len == 0) return null;
    const last = top.end() - 1;
    var next = top.start;
    while (next < last and air(&body, next) == .arg) : (next += 1) {
        const arg = body.at(next);
        if (arg.operands.len != 0 or arg.arms.len != 0) return null;
    }
    const parameters: facts.Range = .{ .start = top.start, .len = next - top.start };
    var slot: ?u32 = null;
    var fields: u32 = 0;
    var stores: u32 = 0;
    for (next..top.end()) |p| {
        const pos: u32 = @intCast(p);
        const node = body.at(pos);
        if (node.source == null or node.arms.len != 0) return null;
        const tag = air(&body, pos) orelse return null;
        const ops = body.operands(pos);
        for (ops, 0..) |op, i| {
            if (op.value == .ref) {
                const def = body.source(pos, i) orelse return null;
                if (def == slot and !fieldIndexTag(tag) and tag != .ret_load) return null;
                if (fieldIndexTag(air(&body, def) orelse return null) and
                    (i != 0 or (tag != .store and tag != .store_safe))) return null;
            } else if (op.value != .function_table and op.value != .constant) return null;
        }
        if (pos == last) {
            if (ops.len != 1) return null;
            if (slot != null) {
                if (tag != .ret_load or body.source(pos, 0) != slot or fields == 0 or fields != stores) return null;
            } else if (!isReturn(tag)) return null;
            break;
        }
        switch (tag) {
            .ret_ptr => {
                if (pos != next or ops.len != 0) return null;
                slot = pos;
            },
            .struct_field_ptr_index_0, .struct_field_ptr_index_1, .struct_field_ptr_index_2, .struct_field_ptr_index_3 => {
                if (slot == null or ops.len != 1 or body.source(pos, 0) != slot) return null;
                if (fieldIndex(tag) != fields) return null;
                fields += 1;
            },
            .store, .store_safe => {
                if (ops.len != 2) return null;
                const addr = body.source(pos, 0) orelse return null;
                if (slot != null) {
                    const projection = air(&body, addr) orelse return null;
                    if (!fieldIndexTag(projection) or fieldIndex(projection) != stores) return null;
                    stores += 1;
                }
            },
            .load, .ptr_cast, .borrow => {
                if (ops.len != 1 or ops[0].value != .ref or node.result_type == null) return null;
            },
            else => return null,
        }
    }
    return .{ .body = body, .parameters = parameters };
}

pub fn fieldIndex(tag: facts.AirTag) u32 {
    return switch (tag) {
        .struct_field_ptr_index_0 => 0,
        .struct_field_ptr_index_1 => 1,
        .struct_field_ptr_index_2 => 2,
        .struct_field_ptr_index_3 => 3,
        else => unreachable,
    };
}

pub fn parameterReturn(body: *const Body) bool {
    const top = body.top;
    if (top.len == 0) return false;
    const terminator: u32 = top.end() - 1;
    if (!returnsOneOperand(body, terminator)) return false;
    var current = Body.ref(body.operands(terminator)[0]) orelse return false;
    var end = terminator;
    while (end > top.start and air(body, end - 1) != .arg) {
        end -= 1;
        const node = body.at(end);
        if (node.number != current or node.arms.len != 0 or node.source == null or node.result_type == null or node.operands.len != 1)
            return false;
        const address = Body.ref(body.operands(end)[0]) orelse return false;
        const tag = air(body, end) orelse return false;
        if (tag != .load and !fieldIndexTag(tag)) return false;
        current = address;
    }
    var found = false;
    for (top.start..end) |p| {
        const position: u32 = @intCast(p);
        const node = body.at(position);
        if (air(body, position) != .arg or node.operands.len != 0 or node.arms.len != 0) return false;
        found = found or node.number == current;
    }
    return found;
}

/// Root shortcuts still outside straight-line call replay.
pub fn orderedEffects(body: *const Body, arena: std.mem.Allocator) std.mem.Allocator.Error!bool {
    const f = body.f;
    const top = body.top;
    if (top.len == 0) return false;
    const terminator: u32 = top.end() - 1;
    if (!returnsOneOperand(body, terminator)) return false;
    var effects: usize = 0;
    var types: std.AutoHashMapUnmanaged(Inst, ?facts.StringId) = .empty;
    for (top.start..terminator) |p| {
        const position: u32 = @intCast(p);
        const node = body.at(position);
        try types.put(arena, node.number, node.result_type);
        if (node.arms.len != 0) {
            if (!guardedExit(body, position)) return false;
            effects += 1;
            continue;
        }
        const tag = air(body, position);
        const ops = body.operands(position);
        if (effects == 0 and tag == .arg and ops.len == 0) continue;
        if (node.source == null) return false;
        for (ops) |operand| if (operand.uninterpreted()) return false;
        const known = tag orelse return false;
        switch (known) {
            .store, .store_safe => if (ops.len != 2) return false,
            .alloc => if (ops.len != 0 or node.result_type == null) return false,
            .load => if (ops.len != 1 or ops[0].value == .type or node.result_type == null) return false,
            .ptr_cast => {
                if (ops.len != 1 or node.result_type == null) return false;
                const prior_id = if (Body.ref(ops[0])) |r| (types.get(r) orelse null) else null;
                const prior = f.string(prior_id orelse return false);
                const result = f.string(node.result_type.?);
                if (!std.mem.startsWith(u8, prior, "*")) return false;
                const matches_const = result.len == "*const ".len + prior.len - 1 and std.mem.startsWith(u8, result, "*const ") and
                    std.mem.eql(u8, result["*const ".len..], prior[1..]);
                if (!std.mem.eql(u8, result, prior) and !matches_const) return false;
            },
            else => {
                if (!(fieldIndexTag(known) and ops.len == 1 and ops[0].value != .type and node.result_type != null)) return false;
            },
        }
        effects += 1;
    }
    return effects != 0;
}

fn guardedExit(body: *const Body, position: u32) bool {
    const block = body.at(position);
    if (air(body, position) != .block or block.operands.len != 0 or block.arms.len != 1) return false;
    const arm = body.arm(position, 0);
    if (arm.len != 1) return false;
    const branch: u32 = arm.start;
    const branch_node = body.at(branch);
    const ops = body.operands(branch);
    if (air(body, branch) != .cond_br or ops.len != 1 or ops[0].uninterpreted() or branch_node.arms.len != 2) return false;
    const first = body.arm(branch, 0);
    const second = body.arm(branch, 1);
    if (first.len != 1 or second.len != 1) return false;
    return exitPair(body, first.start, second.start, block.number) or exitPair(body, second.start, first.start, block.number);
}

fn exitPair(body: *const Body, returned: u32, continued: u32, block: Inst) bool {
    if (!returnsOneOperand(body, returned)) return false;
    const next = body.at(continued);
    if (air(body, continued) != .br or next.arms.len != 0 or next.operands.len != 2) return false;
    const target = body.operands(continued)[0];
    return target.value == .ref and Body.ref(target).? == block and target.type_name == null;
}
