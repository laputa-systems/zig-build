//! The memops family: memset, memset_safe, memcpy and memmove. A copy
//! writes the source's content into each destination place; memset only
//! clears byte regions. Neither tracks byte contents, which only heap
//! regions of the library effect interpreters carry.

const std = @import("std");

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const Token = value_.Token;
const state_ = @import("../domain/state.zig");
const State = state_.State;
const Memory = state_.Memory;
const Cells = @import("../domain/memory.zig").Cells;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const memory = @import("memory.zig");
const operands_ = @import("operands.zig");
const Operands = operands_.Operands;
const casts = @import("casts.zig");

/// The reference's POINTER_BYTES.
const pointer_bytes = 8;

pub fn transfer(c: *Checker, state: *State, ops: Operands, tag: facts.AirTag) Error!void {
    const copy = tag == .memcpy or tag == .memmove;
    const destination = try operands_.get(c, state, ops, 0);
    const empty_destination = ops.len() == 2 and destination.length == .zero and !destination.poison and destination.initialization == .definite;
    const zero_length = (ops.len() >= 3 and isZero(ops.at(2))) or empty_destination;
    if (!zero_length and copy and try liveByteSpan(c, state, destination)) _ = try operands_.get(c, state, ops, 1);
    if (zero_length) return;
    if (destination.tokens.len == 0) try c.unknown("unknown-provenance");
    if (!copy and ops.len() > 1 and std.mem.eql(u8, casts.sourceType(c, ops.at(1)) orelse "", "u16")) {
        _ = try operands_.get(c, state, ops, 1);
    }
    try invalidateUnionStorage(c, state, destination);
    try memory.use(c, state, destination, true);
    if (!copy) {
        for (destination.tokens) |token| {
            if (!state.byte_regions.contains(token.region)) continue;
            try c.writeCell(&state.memory, token.region, token.path, &Value.empty);
            try c.writeCell(&state.memory, token.region, try c.tables.append(token.path, .{ .kind = .elem, .index = .unknown }), &Value.empty);
        }
        return;
    }
    const source = try operands_.get(c, state, ops, 1);
    if (source.tokens.len == 0) try c.unknown("unknown-provenance");
    try memory.use(c, state, source, false);
    var content = try copiedContent(c, state, source);
    var pending: std.ArrayList(*const Value) = .empty;
    try pending.append(c.arena, content);
    while (pending.pop()) |part| {
        if (part.constant == .active_union_field) {
            try c.unknown("union-storage-copy");
            content = try value_.make(c.arena, .{ .tokens = content.tokens, .poison = true });
            break;
        }
        try pending.appendSlice(c.arena, part.fields);
    }
    if (content.poison or content.initialization == .partial) {
        for (destination.tokens) |token| {
            if (!state.byte_regions.contains(token.region)) {
                try c.unknown("memory-copy");
                break;
            }
        }
    }
    const covered: ?u64 = switch (destination.length) {
        .count => |count| count / pointer_bytes + @intFromBool(count % pointer_bytes != 0),
        else => null,
    };
    for (destination.tokens) |token| try copyInto(c, &state.memory, token, content, covered);
}

/// The reference's invalidate_raw_storage: raw writes into a region poison
/// the places that hold an active union field.
fn invalidateUnionStorage(c: *Checker, state: *State, destination: *const Value) Error!void {
    var slots: std.ArrayList(value_.Place) = .empty;
    for (state.memory.keys(), state.memory.values()) |place, stored| {
        if (stored.constant != .active_union_field) continue;
        for (destination.tokens) |token| {
            if (token.region == place.region) {
                try slots.append(c.arena, place);
                break;
            }
        }
    }
    for (slots.items) |place| {
        try c.unknown("union-storage-write");
        try c.writeCell(&state.memory, place.region, place.path, &Value.poisoned);
    }
}

/// Python equality of the length operand with 0, which a false boolean
/// constant also satisfies.
fn isZero(operand: operands_.Operand) bool {
    const real = switch (operand) {
        .real => |real| real,
        .type_prefix => return false,
    };
    if (real.value != .constant) return false;
    return switch (real.value.constant) {
        .integer => |n| n == .small and n.small == 0,
        .bool => |b| !b,
        else => false,
    };
}

/// Whether the reference's live_byte_span finds a span: one definite token
/// at a known byte offset of a live u8 stack array or the literal bytes,
/// with its length inside the array.
fn liveByteSpan(c: *Checker, state: *const State, v: *const Value) Error!bool {
    if (v.poison or v.initialization != .definite or v.tokens.len != 1) return false;
    const token = v.tokens[0];
    if (state.status.contains(token.region) or state.uncertain.contains(token.region)) return false;
    const kind = state.kind.get(token.region);
    const bytes = if (v.array) |array| std.mem.eql(u8, c.tables.string(array.element), "u8") else false;
    const literal = c.tables.regionKey(token.region) == .literal_bytes and kind == .@"const" and bytes and v.array.?.kind == .literal;
    if (c.tables.isSummary(token.region) and !literal) return false;
    const steps = c.tables.steps(token.path);
    const start: u64 = switch (steps.len) {
        0 => 0,
        1 => if (steps[0].kind == .elem and steps[0].index == .number and steps[0].index.number >= 0) @intCast(steps[0].index.number) else return false,
        else => return false,
    };
    const length: u64 = switch (v.length) {
        .zero => 0,
        .count => |count| count,
        .unknown => return false,
    };
    if (!(literal or (kind == .stack and bytes))) return false;
    const extent = v.array.?.count;
    return start <= extent and length <= extent - start;
}

/// The reference's copied_content.
fn copiedContent(c: *Checker, state: *const State, source: *const Value) Error!*const Value {
    if (source.poison or source.tokens.len == 0) return &Value.poisoned;
    const values = try c.arena.alloc(*const Value, source.tokens.len);
    for (values, source.tokens) |*slot, token| {
        if (state.byte_regions.contains(token.region)) {
            slot.* = &Value.empty;
            continue;
        }
        slot.* = try contentAt(c, &state.memory, token) orelse return &Value.poisoned;
    }
    return value_.join(c.arena, values);
}

/// The reference's content_at: the stored value, else the loaded element,
/// else the union of the cells below the place.
fn contentAt(c: *Checker, cells: *const Memory, token: Token) Error!?*const Value {
    if (cells.get(.{ .region = token.region, .path = token.path })) |direct| return direct;
    const steps = c.tables.steps(token.path);
    if (steps.len != 0 and steps[steps.len - 1].kind == .elem) {
        const found = try c.loadCell(cells, token.region, token.path);
        if (!found.isEmpty()) return found;
    }
    var below: std.ArrayList(*const Value) = .empty;
    for (cells.keys(), cells.values()) |place, stored| {
        if (place.region == token.region and c.tables.strictlyExtends(place.path, token.path)) try below.append(c.arena, stored);
    }
    if (below.items.len == 0) return null;
    return try value_.join(c.arena, below.items);
}

/// The reference's with_content.
fn withContent(c: *Checker, v: *const Value, content: *const Value) Error!*const Value {
    const fields = try c.arena.alloc(*const Value, v.fields.len);
    for (fields, v.fields) |*slot, field| slot.* = try withContent(c, field, content);
    const partial = v.initialization == .partial or content.initialization == .partial;
    return value_.make(c.arena, .{
        .tokens = content.tokens,
        .fields = fields,
        .origin = v.origin,
        .poison = v.poison or content.poison,
        .exit_kind = v.exit_kind,
        .length = content.length,
        .initialization = if (partial) .partial else .definite,
    });
}

/// The reference's copy_into: covered pointer-sized fields, the whole
/// tree, or the single place, then the element summary of the place.
fn copyInto(c: *Checker, cells: *Memory, token: Token, content: *const Value, covered: ?u64) Error!void {
    if (covered == 0) return;
    const place: value_.Place = .{ .region = token.region, .path = token.path };
    if (content.fields.len != 0 and covered != null and covered.? < content.fields.len) {
        for (content.fields[0..@intCast(covered.?)], 0..) |field, index| {
            const path = try c.tables.append(token.path, .{ .kind = .field, .index = .{ .number = @intCast(index) } });
            try c.writeCell(cells, token.region, path, field);
        }
    } else if (content.fields.len != 0) {
        var index: usize = 0;
        while (index < cells.count()) {
            const key = cells.keys()[index];
            if (key.region == token.region and c.tables.strictlyExtends(key.path, token.path)) {
                cells.orderedRemoveAt(index);
            } else index += 1;
        }
        const model: Cells = .{ .tables = c.tables, .arena = c.arena };
        model.storeTree(cells, token.region, token.path, content) catch |err| switch (err) {
            error.IntegerRange => return c.portMissing(.integers),
            error.OutOfMemory => return error.OutOfMemory,
        };
    } else if (cells.get(place)) |existing| {
        if (existing.fields.len != 0) {
            var poisoned = existing.*;
            poisoned.poison = true;
            try cells.put(c.arena, place, try value_.make(c.arena, poisoned));
        } else try cells.put(c.arena, place, content);
    } else try cells.put(c.arena, place, content);
    const steps = c.tables.steps(token.path);
    const target = if (steps.len != 0 and steps[steps.len - 1].kind == .elem) try c.tables.prefix(token.path, steps.len - 1) else token.path;
    const key: value_.Place = .{ .region = token.region, .path = try c.tables.append(target, .{ .kind = .elem, .index = .unknown }) };
    try cells.put(c.arena, key, try withContent(c, cells.get(key) orelse &Value.empty, content));
}
