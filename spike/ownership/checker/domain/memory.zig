//! The memory cell model: one value per (region, path) place, with the
//! reference's read, load and write rules for nested places.

const std = @import("std");
const Allocator = std.mem.Allocator;

const value_ = @import("value.zig");
const Value = value_.Value;
const Place = value_.Place;
const PathId = value_.PathId;
const RegionId = value_.RegionId;
const Step = value_.Step;
const Tables = value_.Tables;
const Memory = @import("state.zig").Memory;

/// IntegerRange: a field index that the reference holds as an int is beyond
/// what the port enumerates.
pub const Error = Allocator.Error || error{IntegerRange};

pub const Cells = struct {
    tables: *Tables,
    arena: Allocator,

    /// The reference's read_cell: the stored value, else an aggregate of the
    /// stored integer fields directly below path, else what the nearest stored
    /// ancestor says about the place (covering).
    pub fn read(c: Cells, memory: *const Memory, region: RegionId, path: PathId) Error!*const Value {
        if (memory.get(.{ .region = region, .path = path })) |stored| return stored;
        const depth = c.tables.steps(path).len;
        var present: std.AutoArrayHashMapUnmanaged(i64, void) = .empty;
        var highest: ?i64 = null;
        for (memory.keys()) |place| {
            if (place.region != region or !c.tables.strictlyExtends(place.path, path)) continue;
            const step = c.tables.steps(place.path)[depth];
            if (step.kind != .field or step.index != .number) continue;
            const index = step.index.number;
            try present.put(c.arena, index, {});
            if (highest == null or index > highest.?) highest = index;
        }
        const top = highest orelse return c.covering(memory, region, path);
        if (top < 0) return value_.aggregate(c.arena, &.{});
        if (top >= 1 << 20) return error.IntegerRange;
        const count: usize = @intCast(top + 1);
        const fields = try c.arena.alloc(*const Value, count);
        for (fields, 0..) |*slot, index| {
            if (present.contains(@intCast(index))) {
                const child = try c.tables.append(path, .{ .kind = .field, .index = .{ .number = @intCast(index) } });
                slot.* = try c.read(memory, region, child);
            } else slot.* = &Value.poisoned;
        }
        return value_.aggregate(c.arena, fields);
    }

    /// The reference's covering_content: a place below a stored whole value
    /// that may be uninitialized (for example `undefined` followed by stores
    /// to some of its fields) may be uninitialized too.
    fn covering(c: Cells, memory: *const Memory, region: RegionId, path: PathId) Error!*const Value {
        var depth = c.tables.steps(path).len;
        while (depth > 0) {
            depth -= 1;
            const ancestor = memory.get(.{ .region = region, .path = try c.tables.prefix(path, depth) }) orelse continue;
            if (ancestor.initialization == .partial)
                return value_.make(c.arena, .{ .tokens = ancestor.tokens, .poison = true, .initialization = .partial });
            return &Value.empty;
        }
        return &Value.empty;
    }

    /// The reference's load_cell.
    pub fn load(c: Cells, memory: *const Memory, region: RegionId, path: PathId) Error!*const Value {
        const steps = c.tables.steps(path);
        if (c.tables.regionKey(region) == .global_decl and !memory.contains(.{ .region = region, .path = path }))
            return &Value.undefined_value;
        if (steps.len != 0 and steps[steps.len - 1].kind == .slice and steps[steps.len - 1].index == .ptr) {
            const parent = try c.read(memory, region, try c.tables.prefix(path, steps.len - 1));
            return value_.make(c.arena, .{ .tokens = parent.tokens, .poison = parent.poison, .initialization = parent.initialization });
        }
        if (steps.len != 0 and steps[steps.len - 1].kind == .slice and steps[steps.len - 1].index == .len) {
            if (memory.contains(.{ .region = region, .path = path })) return &Value.poisoned;
            const parent = try c.load(memory, region, try c.tables.prefix(path, steps.len - 1));
            const constant: value_.Constant = if (parent.poison or parent.initialization != .definite) .none else switch (parent.length) {
                .zero => .{ .integer = .zero },
                .count => |n| .{ .integer = try .fromUnsigned(c.arena, n) },
                .unknown => .none,
            };
            return value_.make(c.arena, .{ .poison = parent.poison, .initialization = parent.initialization, .constant = constant });
        }
        var has_elem = false;
        for (steps) |step| has_elem = has_elem or step.kind == .elem;
        if (has_elem) {
            var cells: std.ArrayList(*const Value) = .empty;
            var any_partial = false;
            for (memory.keys(), memory.values()) |place, stored| {
                if (place.region != region) continue;
                const other = c.tables.steps(place.path);
                if (other.len != steps.len) continue;
                var matches = true;
                for (steps, other) |left, right| {
                    if (left.eql(right)) continue;
                    if (left.kind == .elem and right.kind == .elem and (left.index == .unknown or right.index == .unknown)) continue;
                    matches = false;
                    break;
                }
                if (!matches) continue;
                try cells.append(c.arena, stored);
                any_partial = any_partial or stored.initialization == .partial;
            }
            if (cells.items.len != 0) {
                const found = try value_.join(c.arena, cells.items);
                const exact = memory.get(.{ .region = region, .path = path });
                var concrete = true;
                for (steps) |step| concrete = concrete and step.index != .unknown;
                if (concrete and exact != null and exact.?.initialization == .definite) {
                    var copy = found.*;
                    copy.initialization = .definite;
                    return value_.make(c.arena, copy);
                }
                if (any_partial) {
                    var copy = found.*;
                    copy.poison = true;
                    return value_.make(c.arena, copy);
                }
                return found;
            }
        }
        return c.read(memory, region, path);
    }

    /// The reference's store_tree: the value at path and each of its fields
    /// at the field places below it.
    pub fn storeTree(c: Cells, memory: *Memory, region: RegionId, path: PathId, v: *const Value) Error!void {
        try memory.put(c.arena, .{ .region = region, .path = path }, v);
        for (v.fields, 0..) |field, index| {
            const child = try c.tables.append(path, .{ .kind = .field, .index = .{ .number = @intCast(index) } });
            try c.storeTree(memory, region, child, field);
        }
    }

    /// The reference's write_cell without a store type: replaces the place
    /// and everything below it, then rebuilds each stored ancestor.
    pub fn write(c: Cells, memory: *Memory, region: RegionId, path: PathId, v: *const Value) Error!void {
        return c.writeAs(memory, region, path, v, null);
    }

    /// The reference's write_cell. An ancestor holding an active union
    /// field keeps it only for a store of the payload type into that field.
    pub fn writeAs(c: Cells, memory: *Memory, region: RegionId, path: PathId, v: *const Value, store_type: ?[]const u8) Error!void {
        try c.removeBelow(memory, region, path);
        try c.storeTree(memory, region, path, v);
        const steps = c.tables.steps(path);
        var depth = steps.len;
        while (depth > 0) {
            depth -= 1;
            const ancestor = try c.tables.prefix(path, depth);
            const key: Place = .{ .region = region, .path = ancestor };
            const old = memory.get(key) orelse continue;
            const step = steps[depth];
            if (old.constant == .active_union_field) {
                const active = old.constant.active_union_field;
                const payload_store = if (store_type) |name| std.mem.eql(u8, name, c.tables.f.string(active.field.payload_type)) else false;
                if (depth == steps.len - 1 and step.kind == .field and step.index == .number and step.index.number == active.field.index and payload_store) {
                    const fields = try c.arena.alloc(*const Value, if (old.fields.len == 0) 1 else old.fields.len);
                    @memcpy(fields[0 .. fields.len - 1], old.fields[0 .. fields.len - 1]);
                    fields[fields.len - 1] = v;
                    try memory.put(c.arena, key, try value_.make(c.arena, .{
                        .tokens = v.tokens,
                        .fields = fields,
                        .constant = old.constant,
                        .poison = v.poison,
                        .initialization = v.initialization,
                    }));
                } else {
                    const fields = try c.arena.alloc(*const Value, old.fields.len);
                    @memset(fields, &Value.poisoned);
                    try c.removeBelow(memory, region, ancestor);
                    try c.storeTree(memory, region, ancestor, try value_.make(c.arena, .{
                        .tokens = try value_.tokenUnion(c.arena, &.{ old, v }),
                        .fields = fields,
                        .poison = true,
                    }));
                }
            } else if (step.kind == .slice and step.index == .len) {
                var copy = old.*;
                copy.length = .unknown;
                try memory.put(c.arena, key, try value_.make(c.arena, copy));
            } else if (step.kind == .payload and step.index == .number and step.index.number == 0 and old.exit_kind == .success) {
                const payload = try c.read(memory, region, try c.tables.append(ancestor, step));
                var copy = payload.*;
                copy.exit_kind = .success;
                try memory.put(c.arena, key, try value_.make(c.arena, copy));
            } else if (step.kind == .field and step.index == .number and step.index.number < @as(i64, @intCast(old.fields.len))) {
                const fields = try c.arena.alloc(*const Value, old.fields.len);
                for (fields, 0..) |*slot, index| {
                    slot.* = try c.read(memory, region, try c.tables.append(ancestor, .{ .kind = .field, .index = .{ .number = @intCast(index) } }));
                }
                var rebuilt = (try value_.aggregate(c.arena, fields)).*;
                rebuilt.initialization = old.initialization;
                try memory.put(c.arena, key, try value_.make(c.arena, rebuilt));
            } else {
                const carried = try value_.make(c.arena, .{ .tokens = v.tokens, .poison = v.poison });
                try memory.put(c.arena, key, try value_.join(c.arena, &.{ old, carried }));
            }
        }
    }

    fn removeBelow(c: Cells, memory: *Memory, region: RegionId, path: PathId) Error!void {
        var index: usize = 0;
        while (index < memory.count()) {
            const place = memory.keys()[index];
            if (place.region == region and c.tables.strictlyExtends(place.path, path)) {
                memory.orderedRemoveAt(index);
            } else index += 1;
        }
    }
};
