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

fn fieldIndexTag(tag: facts.AirTag) bool {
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

pub const ParameterReturn = struct {
    parameter: u32,
    parameters: facts.Range,
    projected: bool,
};

pub fn parameterReturn(body: *const Body) ?ParameterReturn {
    const top = body.top;
    if (top.len == 0) return null;
    const terminator: u32 = top.end() - 1;
    if (!returnsOneOperand(body, terminator)) return null;
    var current = Body.ref(body.operands(terminator)[0]) orelse return null;
    var end = terminator;
    while (end > top.start and air(body, end - 1) != .arg) {
        end -= 1;
        const node = body.at(end);
        if (node.number != current or node.arms.len != 0 or node.source == null or node.result_type == null or node.operands.len != 1)
            return null;
        const address = Body.ref(body.operands(end)[0]) orelse return null;
        const tag = air(body, end) orelse return null;
        if (tag != .load and !fieldIndexTag(tag)) return null;
        current = address;
    }
    var selected: ?u32 = null;
    for (top.start..end) |p| {
        const position: u32 = @intCast(p);
        const node = body.at(position);
        if (air(body, position) != .arg or node.operands.len != 0 or node.arms.len != 0) return null;
        if (node.number == current) {
            if (selected != null) return null;
            selected = position - top.start;
        }
    }
    return .{
        .parameter = selected orelse return null,
        .parameters = .{ .start = top.start, .len = end - top.start },
        .projected = end != terminator,
    };
}

/// infer_ordered_effects(fn) is not None.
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
            .call, .call_never_tail, .call_always_tail, .call_never_inline => {
                if (ops.len == 0) return false;
                if (ops[0].value != .function or node.result_type == null) return false;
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
