//! The reference's live_after: for each instruction of a function body, the
//! SSA references still read on some path after it, so that states drop
//! every other binding.

const std = @import("std");
const Allocator = std.mem.Allocator;

const facts = @import("../facts.zig");
const Inst = @import("../domain/value.zig").Inst;
const Body = @import("Body.zig");

/// The body uses control the reference's liveness rejects; the reference
/// then keeps every binding and reports unsupported-structured-cfg.
pub const Error = Allocator.Error || error{UnsupportedControl};

/// Live references after each instruction, sorted. Owned by the arena given
/// to compute.
pub const Liveness = struct {
    after: std.AutoHashMapUnmanaged(Inst, []const Inst) = .empty,

    pub fn isLive(liveness: *const Liveness, at: Inst, ref: Inst) bool {
        const live = liveness.after.get(at) orelse return false;
        return std.sort.binarySearch(Inst, live, ref, struct {
            fn compare(key: Inst, item: Inst) std.math.Order {
                return std.math.order(key, item);
            }
        }.compare) != null;
    }
};

const NodeKey = struct {
    kind: enum { instruction, end, success },
    inst: Inst,
};

const Node = struct {
    used: []const Inst,
    defined: ?Inst,
    successors: []const u32,
};

const Builder = struct {
    arena: Allocator,
    body: *const Body,
    keys: std.AutoArrayHashMapUnmanaged(NodeKey, void) = .empty,
    nodes: std.ArrayList(Node) = .empty,
    after: std.AutoArrayHashMapUnmanaged(Inst, ?u32) = .empty,
    structured: std.AutoHashMapUnmanaged(Inst, void) = .empty,

    const Target = struct { inst: Inst, node: u32 };
    const Loop = struct { inst: Inst, node: u32 };

    fn slot(b: *Builder, key: NodeKey) Allocator.Error!u32 {
        const entry = try b.keys.getOrPut(b.arena, key);
        if (!entry.found_existing) try b.nodes.append(b.arena, .{ .used = &.{}, .defined = null, .successors = &.{} });
        return @intCast(entry.index);
    }

    fn add(b: *Builder, key: NodeKey, used: []const Inst, defined: ?Inst, successors: []const u32) Allocator.Error!u32 {
        const index = try b.slot(key);
        b.nodes.items[index] = .{ .used = used, .defined = defined, .successors = try b.arena.dupe(u32, successors) };
        return index;
    }

    fn build(b: *Builder, sequence: facts.Range, continuation: ?u32, targets: []const Target, loop: ?Loop) Error!?u32 {
        var entry = continuation;
        var position = sequence.end();
        while (position > sequence.start) {
            position -= 1;
            const node = b.body.at(position);
            const number = node.number;
            const key: NodeKey = .{ .kind = .instruction, .inst = number };
            const used = try b.body.structuredUses(b.arena, position);
            const successors: []const u32 = if (entry) |e| &.{e} else &.{};
            try b.after.put(b.arena, number, entry);
            const tag = b.body.tagName(position);
            if (isOneOf(tag, &.{ "block", "dbg_inline_block", "loop", "cond_br", "switch_br", "switch_dispatch", "try", "try_cold", "try_ptr" }))
                try b.structured.put(b.arena, number, {});
            const arms = node.arms;
            if (isOneOf(tag, &.{ "block", "dbg_inline_block", "loop" })) {
                if (arms.len != 1) return error.UnsupportedControl;
                const end = try b.add(.{ .kind = .end, .inst = number }, &.{}, number, successors);
                const nested = try b.arena.alloc(Target, targets.len + 1);
                @memcpy(nested[0..targets.len], targets);
                nested[targets.len] = .{ .inst = number, .node = end };
                var nested_loop = loop;
                if (std.mem.eql(u8, tag, "loop")) nested_loop = .{ .inst = number, .node = try b.slot(key) };
                const arm = try b.build(b.body.arm(position, 0), end, nested, nested_loop);
                _ = try b.add(key, used, null, if (arm) |a| &.{a} else &.{});
            } else if (isOneOf(tag, &.{ "cond_br", "switch_br", "switch_dispatch" })) {
                if (arms.len == 0 or (std.mem.eql(u8, tag, "cond_br") and arms.len != 2)) return error.UnsupportedControl;
                var arm_entries: std.ArrayList(u32) = .empty;
                for (0..arms.len) |index| {
                    if (try b.build(b.body.arm(position, index), entry, targets, loop)) |a| try arm_entries.append(b.arena, a);
                }
                _ = try b.add(key, used, number, arm_entries.items);
            } else if (isOneOf(tag, &.{ "try", "try_cold", "try_ptr" })) {
                if (arms.len != 1) return error.UnsupportedControl;
                const success = try b.add(.{ .kind = .success, .inst = number }, &.{}, number, successors);
                const failure = try b.build(b.body.arm(position, 0), entry, targets, loop);
                _ = try b.add(key, used, null, if (failure) |f| &.{ success, f } else &.{success});
            } else if (isOneOf(tag, &.{ "br", "repeat" })) {
                const target = b.body.branchTarget(position);
                var destination: u32 = undefined;
                if (std.mem.eql(u8, tag, "repeat")) {
                    const enclosing = loop orelse return error.UnsupportedControl;
                    if (target) |t| if (t != enclosing.inst) return error.UnsupportedControl;
                    destination = enclosing.node;
                } else {
                    const t = target orelse return error.UnsupportedControl;
                    var found: ?u32 = null;
                    for (targets) |candidate| {
                        if (candidate.inst == t) found = candidate.node;
                    }
                    destination = found orelse return error.UnsupportedControl;
                }
                _ = try b.add(key, used, number, &.{destination});
                try b.after.put(b.arena, number, destination);
            } else if (std.mem.eql(u8, tag, "arg")) {
                _ = try b.add(key, used, null, successors);
            } else if (isOneOf(tag, &.{ "ret", "ret_safe", "ret_load", "unreach", "trap" })) {
                if (arms.len != 0) return error.UnsupportedControl;
                _ = try b.add(key, used, number, &.{});
                try b.after.put(b.arena, number, null);
            } else {
                if (arms.len != 0 or std.mem.eql(u8, tag, "loop_switch_br")) return error.UnsupportedControl;
                _ = try b.add(key, used, number, successors);
            }
            entry = try b.slot(key);
        }
        return entry;
    }
};

fn isOneOf(tag: []const u8, comptime names: []const []const u8) bool {
    inline for (names) |name| if (std.mem.eql(u8, tag, name)) return true;
    return false;
}

pub fn compute(arena: Allocator, body: *const Body) Error!Liveness {
    var b: Builder = .{ .arena = arena, .body = body };
    _ = try b.build(body.top, null, &.{}, null);

    var dense: std.AutoArrayHashMapUnmanaged(Inst, void) = .empty;
    for (b.nodes.items) |node| {
        for (node.used) |ref| try dense.put(arena, ref, {});
        if (node.defined) |d| try dense.put(arena, d, {});
    }
    const width = dense.count();
    const before = try arena.alloc(std.DynamicBitSetUnmanaged, b.nodes.items.len);
    for (before) |*set| set.* = try .initEmpty(arena, width);
    var scratch = try std.DynamicBitSetUnmanaged.initEmpty(arena, width);
    var changed = true;
    while (changed) {
        changed = false;
        for (b.nodes.items, 0..) |node, index| {
            scratch.unsetAll();
            for (node.successors) |successor| scratch.setUnion(before[successor]);
            if (node.defined) |d| scratch.unset(dense.getIndex(d).?);
            for (node.used) |ref| scratch.set(dense.getIndex(ref).?);
            if (!scratch.eql(before[index])) {
                before[index].unsetAll();
                before[index].setUnion(scratch);
                changed = true;
            }
        }
    }

    var liveness: Liveness = .{};
    for (b.after.keys(), b.after.values()) |number, continuation| {
        scratch.unsetAll();
        if (b.structured.contains(number)) {
            if (continuation) |c| scratch.setUnion(before[c]);
        } else {
            const own = b.keys.getIndex(.{ .kind = .instruction, .inst = number }).?;
            for (b.nodes.items[own].successors) |successor| scratch.setUnion(before[successor]);
        }
        var live: std.ArrayList(Inst) = .empty;
        var it = scratch.iterator(.{});
        while (it.next()) |bit| try live.append(arena, dense.keys()[bit]);
        std.mem.sort(Inst, live.items, {}, std.sort.asc(Inst));
        try liveness.after.put(arena, number, live.items);
    }
    return liveness;
}
