//! The reference's table_dispatch.FunctionBody for one root: where every
//! instruction sits in the nested bodies, who uses each result, and
//! source(), the earlier definition of an operand.

const std = @import("std");
const Allocator = std.mem.Allocator;

const facts = @import("../facts.zig");
const Inst = @import("../domain/value.zig").Inst;
const Body = @import("Body.zig");

const Dataflow = @This();

/// Where an instruction sits: its index in its body and, for a nested body,
/// the instruction and arm that hold it.
const Nest = struct {
    parent: ?u32,
    arm: u32,
    index: u32,
};

pub const Use = struct {
    position: u32,
    operand: u32,
};

nests: std.AutoHashMapUnmanaged(u32, Nest),
uses: std.AutoHashMapUnmanaged(Inst, std.ArrayList(Use)),

/// Owned by arena.
pub fn init(arena: Allocator, body: *const Body) Allocator.Error!Dataflow {
    var flow: Dataflow = .{ .nests = .empty, .uses = .empty };
    try flow.visit(arena, body, body.top, null, 0);
    return flow;
}

fn visit(flow: *Dataflow, arena: Allocator, body: *const Body, range: facts.Range, parent: ?u32, arm: u32) Allocator.Error!void {
    for (range.start..range.end(), 0..) |p, index| {
        const position: u32 = @intCast(p);
        try flow.nests.put(arena, position, .{ .parent = parent, .arm = arm, .index = @intCast(index) });
        for (body.operands(position), 0..) |operand, i| {
            const ref = Body.ref(operand) orelse continue;
            const entry = try flow.uses.getOrPut(arena, ref);
            if (!entry.found_existing) entry.value_ptr.* = .empty;
            try entry.value_ptr.append(arena, .{ .position = position, .operand = @intCast(i) });
        }
        const node = body.at(position);
        for (0..node.arms.len) |which| try flow.visit(arena, body, body.arm(position, which), position, @intCast(which));
    }
}

pub fn usesOf(flow: *const Dataflow, number: Inst) []const Use {
    const list = flow.uses.getPtr(number) orelse return &.{};
    return list.items;
}

const max_depth = 2 * 1000 + 1;

/// The position tuple (index, arm, index, arm, ..., index), outermost first.
fn tuple(flow: *const Dataflow, position: u32, buffer: *[max_depth]u32) ?[]const u32 {
    var reversed: [max_depth]u32 = undefined;
    var len: usize = 0;
    var current: ?u32 = position;
    while (current) |at| {
        const nest = flow.nests.get(at) orelse return null;
        if (len + 2 > max_depth) return null;
        reversed[len] = nest.index;
        len += 1;
        if (nest.parent != null) {
            reversed[len] = nest.arm;
            len += 1;
        }
        current = nest.parent;
    }
    for (0..len) |i| buffer[i] = reversed[len - 1 - i];
    return buffer[0..len];
}

/// FunctionBody.before: earlier is in an enclosing or the same body, ahead
/// of the instruction that holds later at that level.
pub fn before(flow: *const Dataflow, earlier: u32, later: u32) bool {
    var a_buffer: [max_depth]u32 = undefined;
    var b_buffer: [max_depth]u32 = undefined;
    const a = flow.tuple(earlier, &a_buffer) orelse return false;
    const b = flow.tuple(later, &b_buffer) orelse return false;
    if (a.len > b.len) return false;
    if (!std.mem.eql(u32, a[0 .. a.len - 1], b[0 .. a.len - 1])) return false;
    return a[a.len - 1] < b[a.len - 1];
}

/// FunctionBody.source(use, index): the position of the instruction that
/// defines operand index of use, when it comes before use.
pub fn source(flow: *const Dataflow, body: *const Body, use: u32, index: usize) ?u32 {
    const ops = body.operands(use);
    if (index >= ops.len) return null;
    const ref = Body.ref(ops[index]) orelse return null;
    const definition = body.definition(ref) orelse return null;
    return if (flow.before(definition, use)) definition else null;
}
