//! Stack slots, loads and stores: the reference's stack_address, use,
//! memory_load, typed_load and memory_store, without the library-specific
//! state those touch only when it is populated.

const std = @import("std");
const Allocator = std.mem.Allocator;

const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const Token = value_.Token;
const state_ = @import("../domain/state.zig");
const State = state_.State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const types = @import("types.zig");
const casts = @import("casts.zig");
const facts = @import("../facts.zig");

pub fn stackAddress(c: *Checker, state: *State, inst: value_.Inst, array: ?value_.Array, alignment: ?u64) Error!*const Value {
    const site: value_.SiteKey = .{ .frame = c.frame, .inst = inst };
    const entry = try state.generation.getOrPut(c.arena, site);
    const generation = if (entry.found_existing) entry.value_ptr.* + 1 else 1;
    entry.value_ptr.* = generation;
    const region = try c.tables.region(.{ .stack = .{ .frame = c.frame, .inst = inst, .generation = generation } });
    try state.kind.put(c.arena, region, .stack);
    const tokens = try c.arena.alloc(Token, 1);
    tokens[0] = .{ .region = region, .path = .empty, .borrow = state.loc, .identity = null };
    return value_.make(c.arena, .{
        .tokens = tokens,
        .array = array,
        .constant = if (alignment) |bytes| .{ .alignment = bytes } else .none,
    });
}

const ByteSpan = struct {
    region: value_.RegionId,
    start: u64,
    length: u64,
};

pub fn byteOffset(c: *Checker, token: Token) ?u64 {
    const steps = c.tables.steps(token.path);
    if (steps.len == 0) return 0;
    if (steps.len == 1 and steps[0].kind == .elem and steps[0].index == .number and steps[0].index.number >= 0)
        return @intCast(steps[0].index.number);
    return null;
}

/// The reference's live_byte_span without heap allocations, which only the
/// call path creates.
fn liveByteSpan(c: *Checker, state: *const State, v: *const Value) ?ByteSpan {
    if (v.poison or v.initialization != .definite or v.tokens.len != 1) return null;
    const token = v.tokens[0];
    if (state.status.contains(token.region) or state.uncertain.contains(token.region)) return null;
    const kind = state.kind.get(token.region);
    const array = v.array;
    const literal = c.tables.regionKey(token.region) == .literal_bytes and kind == .@"const" and array != null and
        std.mem.eql(u8, c.tables.string(array.?.element), "u8") and array.?.kind == .literal;
    if (c.tables.isSummary(token.region) and !literal) return null;
    const start = byteOffset(c, token) orelse return null;
    const length: u64 = switch (v.length) {
        .zero => 0,
        .count => |n| n,
        .unknown => return null,
    };
    const known = array orelse return null;
    if (!(literal or (kind == .stack and std.mem.eql(u8, c.tables.string(known.element), "u8")))) return null;
    const end = std.math.add(u64, start, length) catch return null;
    if (end > known.count) return null;
    return .{ .region = token.region, .start = start, .length = length };
}

/// The reference's overlap(a, b): "definite", "possible" or no overlap.
fn overlap(c: *Checker, a: value_.PathId, b: value_.PathId) ?state_.Certainty {
    const x = c.tables.steps(a);
    const y = c.tables.steps(b);
    for (x[0..@min(x.len, y.len)], y[0..@min(x.len, y.len)]) |p, q| {
        if (p.kind == q.kind and p.index != .unknown and q.index != .unknown and !std.meta.eql(p.index, q.index)) return null;
        if (p.index == .unknown or q.index == .unknown) return .possible;
    }
    return .definite;
}

pub fn use(c: *Checker, state: *State, v: *const Value, write: bool) Error!void {
    if (v.poison or v.initialization == .partial) try c.unknown("unknown-provenance");
    for (v.tokens) |token| {
        const kind = state.kind.get(token.region);
        if (write and kind == .@"const") try c.unknown("immutable-storage-write");
        if (kind == .param) try c.require(.live, token.region, token.path);
        if (state.status.get(token.region)) |dead| {
            if (state.uncertain.contains(token.region)) {
                try c.unknown("maybe-dead");
            } else {
                try c.addViolation(.{ .rule = .R1, .borrow = token.borrow, .invalidated = dead, .use = state.loc });
            }
        }
        if (c.options.strict) {
            if (state.suspended.get(token)) |suspension| {
                if (suspension.certainty == .definite) {
                    try c.violation(state, .R4, token.borrow, suspension.at, state.loc);
                } else {
                    try c.unknown("possible-overlap");
                }
            }
        }
        if (write and c.options.strict) try suspendOverlapping(c, state, v, token);
    }
}

fn suspendOverlapping(c: *Checker, state: *State, v: *const Value, token: Token) Error!void {
    var values: std.ArrayList(*const Value) = .empty;
    try values.appendSlice(c.arena, state.env.values());
    try values.appendSlice(c.arena, state.memory.values());
    const write_span = liveByteSpan(c, state, v);
    var lengths: std.AutoArrayHashMapUnmanaged(Token, u64) = .empty;
    if (write_span != null) {
        for (values.items) |other| {
            if (other.tokens.len != 1 or other.tokens[0].region != token.region) continue;
            const span = liveByteSpan(c, state, other) orelse continue;
            const entry = try lengths.getOrPut(c.arena, other.tokens[0]);
            entry.value_ptr.* = if (entry.found_existing) @max(entry.value_ptr.*, span.length) else span.length;
        }
    }
    const candidates = try value_.tokenUnion(c.arena, values.items);
    const token_steps = c.tables.steps(token.path);
    for (candidates) |candidate| {
        if (candidate.eql(token) or candidate.region != token.region) continue;
        const candidate_steps = c.tables.steps(candidate.path);
        if (candidate_steps.len < token_steps.len and isPrefix(candidate_steps, token_steps)) continue;
        var certainty = overlap(c, candidate.path, token.path);
        if (write_span) |span| {
            if (lengths.get(candidate)) |length| {
                const start = byteOffset(c, candidate).?;
                certainty = if (span.length != 0 and length != 0 and start < span.start + span.length and span.start < start + length) .definite else null;
            }
        }
        if (certainty) |known| try state.suspended.put(c.arena, candidate, .{ .certainty = known, .at = state.loc });
    }
}

fn isPrefix(short: []const value_.Step, long: []const value_.Step) bool {
    for (short, long[0..short.len]) |a, b| if (!a.eql(b)) return false;
    return true;
}

pub fn memoryLoad(c: *Checker, state: *State, pointer: *const Value) Error!*const Value {
    if (pointer.tokens.len == 0) try c.unknown("unknown-provenance");
    try use(c, state, pointer, false);
    const cells = try c.arena.alloc(*const Value, pointer.tokens.len);
    for (cells, pointer.tokens) |*slot, token| slot.* = try c.loadCell(&state.memory, token.region, token.path);
    var loaded = (try value_.join(c.arena, cells)).*;
    if (loaded.initialization == .partial) {
        loaded.poison = true;
        loaded.constant = .none;
    }
    if (pointer.tokens.len == 1) loaded.origin = .{ .region = pointer.tokens[0].region, .path = pointer.tokens[0].path };
    return value_.make(c.arena, loaded);
}

pub fn typedLoad(c: *Checker, state: *State, address: *const Value, result_type: []const u8) Error!*const Value {
    var loaded = (try memoryLoad(c, state, address)).*;
    switch (loaded.constant) {
        .active_union_field => |active| if (!std.mem.eql(u8, c.tables.string(active.union_type), result_type)) {
            try c.unknown("union-storage-type");
            return value_.make(c.arena, .{ .tokens = loaded.tokens, .poison = true });
        },
        else => {},
    }
    switch (address.constant) {
        .word_range => |view| {
            var name: [32]u8 = undefined;
            const words = std.fmt.bufPrint(&name, "[{d}]u16", .{view.length}) catch unreachable;
            if (std.mem.eql(u8, result_type, words) and !address.poison and address.initialization == .definite and address.tokens.len == 1)
                return &Value.poisoned;
        },
        else => {},
    }
    switch (loaded.constant) {
        .function_table => |table| {
            if (std.mem.eql(u8, c.tables.f.string(table.pointer_type), result_type)) return value_.make(c.arena, loaded);
        },
        .null_pointer => |name| {
            if (std.mem.eql(u8, c.tables.f.string(name), result_type)) return value_.make(c.arena, loaded);
            loaded.poison = true;
            loaded.constant = .none;
            return value_.make(c.arena, loaded);
        },
        else => {},
    }
    if (types.isPointer(result_type) and loaded.tokens.len == 0 and loaded.length != .zero) loaded.poison = true;
    return value_.make(c.arena, loaded);
}

/// Whether store() records u16 words for the address, the reference's
/// word_write; the record lives in state the port does not model.
pub fn recordsWords(c: *Checker, state: *const State, real: []const facts.Operand, address: *const Value, stored: *const Value) bool {
    const view = switch (address.constant) {
        .word_range => |view| view,
        else => return false,
    };
    if (view.length != 1) return false;
    const pointer_type = casts.sourceType(c, .{ .real = real[0] }) orelse return false;
    if (!std.mem.eql(u8, pointer_type, "*u16")) return false;
    if (address.poison or address.initialization != .definite or address.tokens.len != 1) return false;
    const word = switch (stored.constant) {
        .integer => |integer| switch (integer) {
            .small => |n| n,
            .big => return false,
        },
        else => return false,
    };
    if (stored.poison or stored.initialization != .definite or stored.tokens.len != 0 or stored.fields.len != 0) return false;
    if (word < 0 or word > 65535) return false;
    const region = address.tokens[0].region;
    if (c.tables.isSummary(region) or state.kind.get(region) != .stack) return false;
    return !state.status.contains(region) and !state.uncertain.contains(region);
}

pub fn memoryStore(c: *Checker, state: *State, pointer: *const Value, v: *const Value, definite: bool) Error!void {
    return memoryStoreAs(c, state, pointer, v, definite, null);
}

/// memory_store with the store_type that store() passes: the type of the
/// stored operand when the address operand points to it.
pub fn memoryStoreAs(c: *Checker, state: *State, pointer: *const Value, v: *const Value, definite: bool, store_type: ?[]const u8) Error!void {
    try use(c, state, pointer, true);
    for (pointer.tokens) |token| {
        const steps = c.tables.steps(token.path);
        var unknown_index = false;
        for (steps) |step| unknown_index = unknown_index or step.index == .unknown;
        const summary = c.tables.isSummary(token.region);
        var strong = pointer.tokens.len == 1 and !summary and !unknown_index;
        if (!strong and !occupied(c, state, token)) strong = true;
        var stored = v;
        if ((unknown_index and !definite) or pointer.tokens.len != 1 or summary) {
            var partial = v.*;
            partial.initialization = .partial;
            stored = try value_.make(c.arena, partial);
        }
        if (strong) {
            try c.writeCellAs(&state.memory, token.region, token.path, stored, store_type);
        } else {
            const old = try c.readCell(&state.memory, token.region, token.path);
            try c.writeCell(&state.memory, token.region, token.path, try value_.join(c.arena, &.{ old, stored }));
        }
    }
    if (pointer.poison or pointer.tokens.len == 0) try c.unknown("unknown-provenance");
}

fn occupied(c: *Checker, state: *const State, token: Token) bool {
    if (state.memory.contains(.{ .region = token.region, .path = token.path })) return true;
    for (state.memory.keys()) |place| {
        if (place.region == token.region and c.tables.strictlyExtends(place.path, token.path)) return true;
    }
    return false;
}
