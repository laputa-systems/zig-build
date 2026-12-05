//! One function body of the facts IR, addressed by instruction position, with
//! instruction numbers narrowed to Inst.

const std = @import("std");
const Allocator = std.mem.Allocator;

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Inst = value_.Inst;

const Body = @This();

f: *const facts.Facts,
function: value_.FunctionIndex,
top: facts.Range,
/// Instruction position of every instruction number in the body.
positions: std.AutoHashMapUnmanaged(Inst, u32),

pub const Node = struct {
    number: Inst,
    tag: facts.Tag,
    operands: facts.Range,
    arms: facts.Range,
    source: ?facts.SourceId,
    result_type: ?facts.StringId,
    origin: ?facts.Origin,
    detail: facts.Detail,
};

/// NumberRange: an instruction number or reference does not fit Inst.
pub fn init(arena: Allocator, f: *const facts.Facts, function: value_.FunctionIndex) (Allocator.Error || error{NumberRange})!Body {
    var body: Body = .{ .f = f, .function = function, .top = f.functions[function].body, .positions = .empty };
    try body.index(arena, body.top);
    return body;
}

fn index(body: *Body, arena: Allocator, range: facts.Range) (Allocator.Error || error{NumberRange})!void {
    const numbers = body.f.instructions.items(.number);
    const all_arms = body.f.instructions.items(.arms);
    const all_operands = body.f.instructions.items(.operands);
    for (range.start..range.end()) |position| {
        const number = narrow(numbers[position]) orelse return error.NumberRange;
        try body.positions.put(arena, number, @intCast(position));
        for (body.f.operands[all_operands[position].start..all_operands[position].end()]) |operand| {
            if (operand.value == .ref and narrow(operand.value.ref) == null) return error.NumberRange;
        }
        const arms = all_arms[position];
        for (body.f.bodies[arms.start..arms.end()]) |nested| try body.index(arena, nested);
    }
}

pub fn narrow(integer: facts.Integer) ?Inst {
    return switch (integer) {
        .small => |n| std.math.cast(Inst, n),
        .big => null,
    };
}

pub fn at(body: *const Body, position: u32) Node {
    const i = body.f.instructions.get(position);
    return .{
        .number = narrow(i.number).?,
        .tag = i.tag,
        .operands = i.operands,
        .arms = i.arms,
        .source = i.source,
        .result_type = i.result_type,
        .origin = i.origin,
        .detail = i.detail,
    };
}

pub fn tagName(body: *const Body, position: u32) []const u8 {
    return body.f.tagName(body.f.instructions.items(.tag)[position]);
}

pub fn arm(body: *const Body, position: u32, which: usize) facts.Range {
    const arms = body.f.instructions.items(.arms)[position];
    return body.f.bodies[arms.start + which];
}

pub fn operands(body: *const Body, position: u32) []const facts.Operand {
    const range = body.f.instructions.items(.operands)[position];
    return body.f.operands[range.start..range.end()];
}

pub fn ref(operand: facts.Operand) ?Inst {
    return switch (operand.value) {
        .ref => |n| narrow(n).?,
        else => null,
    };
}

/// The reference's structured_uses: top-level references, after the target
/// of br and repeat.
pub fn structuredUses(body: *const Body, arena: Allocator, position: u32) Allocator.Error![]const Inst {
    const all = body.operands(position);
    const tag = body.tagName(position);
    const inputs = if ((std.mem.eql(u8, tag, "br") or std.mem.eql(u8, tag, "repeat")) and all.len != 0) all[1..] else all;
    var uses: std.ArrayList(Inst) = .empty;
    for (inputs) |operand| if (ref(operand)) |r| try uses.append(arena, r);
    return uses.items;
}

/// The reference's branch_target.
pub fn branchTarget(body: *const Body, position: u32) ?Inst {
    const all = body.operands(position);
    if (all.len == 0) return null;
    return ref(all[0]);
}

pub fn definition(body: *const Body, number: Inst) ?u32 {
    return body.positions.get(number);
}

pub fn resultType(body: *const Body, position: u32) ?[]const u8 {
    const id = body.f.instructions.items(.result_type)[position] orelse return null;
    return body.f.string(id);
}
