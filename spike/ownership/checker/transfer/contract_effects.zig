//! The contract effects of a call whose callee a declared contract binds
//! and that need no library state: observe, reads, print, panic and
//! alignment-units, as checker.py's CONTRACT_EFFECTS apply them.

const std = @import("std");

const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const Token = value_.Token;
const State = @import("../domain/state.zig").State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const Family = @import("families.zig").Family;
const Effect = @import("../contracts/set.zig").Effect;
const memory = @import("memory.zig");

/// The family a bound effect needs, or null for the effects ported here.
pub fn family(effect: Effect) ?Family {
    return switch (effect) {
        .observe, .reads, .print, .panic, .@"alignment-units" => null,
        .@"key-table-get", .@"key-table-put", .@"key-table-deinit" => .@"key-tables",
        .@"sqlite-open", .@"sqlite-prepare", .@"sqlite-close", .@"sqlite-step", .@"sqlite-reset", .@"sqlite-finalize", .@"sqlite-parameter-name", .@"sqlite-column" => .sqlite,
        .@"list-grow", .@"list-append", .@"list-add", .@"list-push", .@"list-slot", .@"list-pop", .@"list-storage", .@"list-deinit", .@"list-byte-append", .@"intern-names-grow", .@"intern-names-push", .@"intern-names-pop", .@"intern-names-deinit", .@"intern-chunks-append", .@"intern-chunks-deinit" => .lists,
        .@"allocate-one", .@"allocate-many", .@"free-one", .@"free-many", .@"allocate-slice", .@"free-slice", .@"allocator-handle", .@"arena-handle", .@"allocator-deinit", .@"arena-init", .@"arena-reset", .@"arena-deinit" => .allocators,
    };
}

/// The value the call produces; asserts family(effect) is null.
pub fn apply(c: *Checker, state: *State, effect: Effect, args: []const *const Value) Error!*const Value {
    switch (effect) {
        .observe => {},
        .reads => for (args) |arg| try memory.use(c, state, arg, false),
        .print, .panic => try readArguments(c, state, args),
        .@"alignment-units" => return alignmentUnits(c, args),
        else => unreachable,
    }
    return value_.make(c.arena, .{});
}

fn alignmentUnits(c: *Checker, args: []const *const Value) Error!*const Value {
    if (args.len != 1) return value_.make(c.arena, .{});
    const units = args[0];
    if (units.poison or units.initialization != .definite or units.tokens.len != 0 or units.fields.len != 0) return value_.make(c.arena, .{});
    const known = try c.integerConstant(units) orelse return value_.make(c.arena, .{});
    if (known <= 0 or known & (known - 1) != 0) return value_.make(c.arena, .{});
    const exponent: i64 = std.math.log2_int(u64, @intCast(known));
    return value_.make(c.arena, .{ .constant = .{ .integer = .{ .small = exponent } } });
}

/// The reference's contract_read_arguments: every value nested in the
/// arguments is used, then every pointer stored below the pointers they
/// carry.
fn readArguments(c: *Checker, state: *State, args: []const *const Value) Error!void {
    var pointers: std.ArrayList(Token) = .empty;
    for (args) |arg| try readNested(c, state, arg, &pointers);
    var stored: std.ArrayList(Token) = .empty;
    for (state.memory.keys(), state.memory.values()) |place, cell| {
        for (pointers.items) |pointer| {
            if (place.region != pointer.region) continue;
            const path = c.tables.steps(place.path);
            const prefix = c.tables.steps(pointer.path);
            if (path.len < prefix.len) continue;
            const below = for (prefix, path[0..prefix.len]) |a, b| {
                if (!a.eql(b)) break false;
            } else true;
            if (below) try stored.appendSlice(c.arena, cell.tokens);
        }
    }
    try memory.use(c, state, try value_.make(c.arena, .{ .tokens = value_.tokenSet(stored.items) }), false);
}

fn readNested(c: *Checker, state: *State, v: *const Value, pointers: *std.ArrayList(Token)) Error!void {
    try memory.use(c, state, v, false);
    const sized = switch (v.length) {
        .unknown, .zero => false,
        .count => |n| n != 0,
    };
    if (v.tokens.len == 0 and sized) try c.unknown("argument-provenance");
    try pointers.appendSlice(c.arena, v.tokens);
    for (v.fields) |field| try readNested(c, state, field, pointers);
}
