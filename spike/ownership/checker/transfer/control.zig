//! The checker of one root: the walk over structured control, blocks, joins
//! and select(), the instruction dispatch, and the result. It mirrors the
//! reference Checker for roots and straight-line direct calls. Every family that is
//! not ported ends the root with the unproven reason port-missing:FAMILY.

const std = @import("std");
const Allocator = std.mem.Allocator;
const Writer = std.Io.Writer;

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const Inst = value_.Inst;
const Tables = value_.Tables;
const state_ = @import("../domain/state.zig");
const State = state_.State;
const Flow = state_.Flow;
const Cells = @import("../domain/memory.zig").Cells;
const Join = @import("../domain/join.zig").Join;
const result_ = @import("../result.zig");
const families = @import("families.zig");
const Family = families.Family;
const liveness_ = @import("liveness.zig");
const Body = @import("Body.zig");
const types = @import("types.zig");
const memory = @import("memory.zig");
const operands_ = @import("operands.zig");
const Operands = operands_.Operands;
const pyjson = @import("../pyjson.zig");

pub const region_limit = 4096;
pub const token_limit = 64;

pub const Trace = enum(u2) {
    off = 0,
    /// One line per unknown(), violation, select() and budget event.
    events = 1,
    /// Also the state digest after every instruction.
    states = 2,
};

pub const Options = struct {
    strict: bool = false,
    visit_budget: u64 = 2_000_000,
    alternatives: usize = 4,
    trace: Trace = .off,
};

/// PortMissing: the root needs a family that is not ported; the result
/// carries the reason port-missing:FAMILY.
pub const Error = Allocator.Error || Writer.Error || error{PortMissing};

const Exit = struct {
    state: *State,
    result: *const Value,
};

/// Where the reference's join() runs: the site names block:, branch: and
/// loop: with the instruction.
pub const JoinKind = enum { block, branch, loop, loop_exit };

/// The reference's select() site string.
pub const Site = union(enum) {
    join: struct { kind: JoinKind, inst: Inst, flow: Flow },
    @"return",
    error_return,
    /// bound_returns: EXIT_KIND-return:FUNCTION.
    exit_return: value_.ExitKind,
};

pub const Checker = struct {
    gpa: Allocator,
    tables: *Tables,
    options: Options,
    /// Receives trace lines; required when options.trace is not off.
    trace_out: ?*Writer,
    root_arena: std.heap.ArenaAllocator,
    scratch_arena: std.heap.ArenaAllocator,

    arena: Allocator = undefined,
    root: value_.FunctionIndex = undefined,
    body: Body = undefined,
    liveness: ?liveness_.Liveness = null,
    unproven: std.StringArrayHashMapUnmanaged(void) = .empty,
    violations: std.ArrayList(result_.Violation) = .empty,
    requirements: std.ArrayList(result_.Requirement) = .empty,
    visits: u64 = 0,
    peak: usize = 0,
    interpreted: bool = false,
    exits: std.ArrayList(Exit) = .empty,
    current: std.ArrayList(Inst) = .empty,
    caller_values: []const *const Value = &.{},
    returns: std.AutoArrayHashMapUnmanaged(facts.DigestId, summaries.Linear) = .empty,
    missing: ?Family = null,
    merges: std.AutoArrayHashMapUnmanaged(value_.TextId, void) = .empty,
    iterations: u64 = 0,

    pub fn init(gpa: Allocator, tables: *Tables, options: Options, trace_out: ?*Writer) Checker {
        return .{
            .gpa = gpa,
            .tables = tables,
            .options = options,
            .trace_out = trace_out,
            .root_arena = .init(gpa),
            .scratch_arena = .init(gpa),
        };
    }

    pub fn deinit(c: *Checker) void {
        c.root_arena.deinit();
        c.scratch_arena.deinit();
        c.* = undefined;
    }

    /// Checks one root. The result borrows the checker until the next check.
    pub fn check(c: *Checker, root: value_.FunctionIndex) (Allocator.Error || Writer.Error)!result_.Result {
        _ = c.root_arena.reset(.retain_capacity);
        c.arena = c.root_arena.allocator();
        c.root = root;
        c.liveness = null;
        c.unproven = .empty;
        c.violations = .empty;
        c.requirements = .empty;
        c.visits = 0;
        c.peak = 0;
        c.interpreted = false;
        c.exits = .empty;
        c.current = .empty;
        c.missing = null;
        c.returns = .empty;
        c.merges = .empty;
        c.iterations = 0;

        c.run() catch |err| switch (err) {
            error.PortMissing => {
                const reason = try std.fmt.allocPrint(c.arena, "port-missing:{s}", .{@tagName(c.missing.?)});
                try c.unknown(reason);
            },
            else => |other| return other,
        };
        return c.finish();
    }

    fn run(c: *Checker) Error!void {
        const f = c.tables.f;
        const function = f.functions[c.root];
        const state = try c.arena.create(State);
        state.* = .{};
        if (function.identity == .unsupported_identity) {
            try c.unknown("unsupported:instance-identity");
            return;
        }
        c.body = Body.init(c.arena, f, c.root) catch |err| switch (err) {
            error.NumberRange => return c.portMissing(.integers),
            error.OutOfMemory => return error.OutOfMemory,
        };
        var args: std.ArrayList(*const Value) = .empty;
        for (c.body.top.start..c.body.top.end()) |p| {
            const position: u32 = @intCast(p);
            const node = c.body.at(position);
            if (node.tag != .air or node.tag.air != .arg) continue;
            const region = try c.tables.region(.{ .param = .{ .function = c.root, .inst = node.number } });
            try state.kind.put(c.arena, region, .param);
            const arg_type = c.body.resultType(position) orelse "";
            const loc = try operands_.location(c, node.source);
            if (types.isPointer(arg_type) or std.mem.indexOf(u8, arg_type, "mem.Allocator") != null) {
                const tokens = try c.arena.alloc(value_.Token, 1);
                tokens[0] = .{ .region = region, .path = .empty, .borrow = loc, .identity = null };
                try args.append(c.arena, try value_.make(c.arena, .{ .tokens = tokens }));
            } else {
                try args.append(c.arena, try value_.make(c.arena, .{}));
            }
        }
        try c.functionRoot(state, args.items);
    }

    fn functionRoot(c: *Checker, state: *State, args: []const *const Value) Error!void {
        c.liveness = liveness_.compute(c.arena, &c.body) catch |err| switch (err) {
            error.UnsupportedControl => null,
            error.OutOfMemory => return error.OutOfMemory,
        };
        if (c.liveness == null) try c.unknown("unsupported-structured-cfg");
        if (try c.summaryApplies(state)) return c.portMissing(.summaries);

        var index: usize = 0;
        for (c.body.top.start..c.body.top.end()) |p| {
            const position: u32 = @intCast(p);
            const node = c.body.at(position);
            if (node.tag != .air or node.tag.air != .arg) continue;
            const argument_type = c.body.resultType(position) orelse "";
            const bound = if (index < args.len) args[index] else if (types.isPointer(argument_type)) &Value.poisoned else &Value.empty;
            try state.env.put(c.arena, node.number, bound);
            if (types.isBytes(argument_type)) {
                for (bound.tokens) |token| try state.byte_regions.put(c.arena, token.region, {});
            }
            index += 1;
        }

        const states = try c.arena.alloc(*State, 1);
        states[0] = state;
        const leftover = try c.walk(states, c.body.top);
        for (c.exits.items) |exit| {
            var i: usize = 0;
            while (i < exit.state.memory.count()) {
                if (c.tables.inFrame(exit.state.memory.keys()[i].region, c.root)) {
                    exit.state.memory.orderedRemoveAt(i);
                } else i += 1;
            }
            exit.state.env.clearRetainingCapacity();
            exit.state.assumptions.clearRetainingCapacity();
        }
        for (leftover) |remaining| {
            try c.unknown(if (remaining.flow == .br) "unresolved-branch" else "missing-return");
        }
        var errors: std.ArrayList(*State) = .empty;
        var normal: std.ArrayList(*State) = .empty;
        for (c.exits.items) |exit| {
            if (exit.result.exit_kind == .@"error" or exit.result.exit_kind == .unknown) try errors.append(c.arena, exit.state);
        }
        _ = try c.select(errors.items, .error_return);
        for (c.exits.items) |exit| {
            if (exit.result.exit_kind != .@"error") try normal.append(c.arena, exit.state);
        }
        _ = try c.select(normal.items, .@"return");
    }

    fn summaryApplies(c: *Checker, state: *const State) Allocator.Error!bool {
        if (c.visits + c.body.top.len > c.options.visit_budget) return false;
        if (summaries.linear(c.body) != null) return false;
        if (summaries.parameterReturn(&c.body)) return state.kind.count() <= region_limit;
        return summaries.orderedEffects(&c.body, c.arena);
    }

    fn directReturn(c: *Checker, state: *State, ops: Operands) Error!*const Value {
        if (ops.real.len < 2 or ops.real[0].value != .function) return c.portMissing(.calls);
        const id = ops.real[0].value.function;
        const summary = c.returns.get(id) orelse resolved: {
            var target: ?value_.FunctionIndex = null;
            for (c.tables.f.functions, 0..) |function, index| {
                if (function.identity != .defined or function.identity.defined.id != id) continue;
                if (target != null or index == c.root) return c.portMissing(.calls);
                target = @intCast(index);
            }
            const body = Body.init(c.arena, c.tables.f, target orelse return c.portMissing(.calls)) catch |err| switch (err) {
                error.NumberRange => return c.portMissing(.integers),
                error.OutOfMemory => return error.OutOfMemory,
            };
            break :resolved summaries.linear(body) orelse return c.portMissing(.calls);
        };
        const parameters = summary.parameters;
        const details = c.tables.f.instructions.items(.detail)[parameters.start..parameters.end()];
        const args = try c.arena.alloc(*const Value, details.len);
        var bound: usize = 0;
        for (ops.real[1..], 0..) |operand, index| {
            const position = if (bound < details.len and details[bound] == .parameter_index)
                details[bound].parameter_index
            else
                bound;
            if (index < position or bound == details.len) {
                if (operand.value != .constant or operand.value.constant != .null or
                    !std.mem.eql(u8, operands_.typeName(c.tables.f, .{ .real = operand }), "void"))
                    return c.portMissing(.calls);
                continue;
            }
            if (index != position or operand.value != .ref) return c.portMissing(.calls);
            const arg = try operands_.evaluate(c, state, .{ .real = operand });
            if (arg.poison) return c.portMissing(.calls);
            args[bound] = arg;
            bound += 1;
        }
        if (bound != details.len) return c.portMissing(.calls);
        const result = try c.applyLinear(state, summary, args);
        try c.returns.put(c.arena, id, summary);
        return result;
    }

    fn applyLinear(c: *Checker, state: *State, summary: summaries.Linear, args: []const *const Value) Error!*const Value {
        const body = summary.body;
        const caller = c.body;
        const env = state.env;
        const assumptions = state.assumptions;
        const loc = state.loc;
        c.caller_values = env.values();
        state.env = .empty;
        state.assumptions = .empty;
        c.body = body;
        c.root = body.function;
        defer {
            c.root = caller.function;
            c.body = caller;
            state.env = env;
            state.assumptions = assumptions;
            state.loc = loc;
            c.caller_values = &.{};
        }
        var slot: ?value_.RegionId = null;
        defer if (slot) |region| {
            var i: usize = 0;
            while (i < state.memory.count()) {
                if (state.memory.keys()[i].region == region) state.memory.orderedRemoveAt(i) else i += 1;
            }
            _ = state.kind.orderedRemove(region);
        };
        for (body.top.start..body.top.end(), 0..) |p, index| {
            if (!try c.visit()) return &Value.poisoned;
            const pos: u32 = @intCast(p);
            const node = body.at(pos);
            if (index < args.len) {
                try state.env.put(c.arena, node.number, args[index]);
                continue;
            }
            if (pos == body.top.end() - 1) {
                state.loc = try operands_.location(c, node.source);
                const operand = try operands_.get(c, state, .{ .real = body.operands(pos) }, 0);
                if (slot == null) return operand;
                var result = (try memory.memoryLoad(c, state, operand)).*;
                result.origin = null;
                return value_.make(c.arena, result);
            }
            _ = try c.dispatch(state, pos, node, node.tag.air);
            if (node.tag.air == .ret_ptr) slot = state.env.get(node.number).?.tokens[0].region;
        }
        unreachable;
    }

    fn finish(c: *Checker) (Allocator.Error || Writer.Error)!result_.Result {
        const tables = c.tables;
        const violations = try c.arena.dupe(result_.Violation, c.violations.items);
        std.mem.sort(result_.Violation, violations, tables, struct {
            fn lessThan(t: *const Tables, a: result_.Violation, b: result_.Violation) bool {
                return result_.Violation.order(t, a, b) == .lt;
            }
        }.lessThan);
        const unproven = try c.arena.dupe([]const u8, c.unproven.keys());
        std.mem.sort([]const u8, unproven, {}, struct {
            fn lessThan(_: void, a: []const u8, b: []const u8) bool {
                return std.mem.order(u8, a, b) == .lt;
            }
        }.lessThan);
        const Keyed = struct { repr: []const u8, requirement: result_.Requirement };
        const keyed = try c.arena.alloc(Keyed, c.requirements.items.len);
        for (keyed, c.requirements.items) |*slot, requirement| {
            var repr: Writer.Allocating = .init(c.arena);
            try requirement.writeRepr(tables, &repr.writer);
            slot.* = .{ .repr = repr.written(), .requirement = requirement };
        }
        std.mem.sort(Keyed, keyed, {}, struct {
            fn lessThan(_: void, a: Keyed, b: Keyed) bool {
                return std.mem.order(u8, a.repr, b.repr) == .lt;
            }
        }.lessThan);
        const requirements = try c.arena.alloc(result_.Requirement, keyed.len);
        for (requirements, keyed) |*slot, item| slot.* = item.requirement;
        const callees = try c.arena.dupe(facts.DigestId, c.returns.keys());
        std.mem.sort(facts.DigestId, callees, tables.f, struct {
            fn lessThan(f: *const facts.Facts, a: facts.DigestId, b: facts.DigestId) bool {
                return std.mem.lessThan(u8, f.digest(a), f.digest(b));
            }
        }.lessThan);
        const merges = try c.sortedMerges(c.merges.keys());
        return .{
            .function = c.root,
            .callees = callees,
            .verdict = if (violations.len != 0) .rejected else if (unproven.len != 0) .unproven else .accepted,
            .violations = violations,
            .unproven = unproven,
            .requirements = requirements,
            .alternatives = c.peak,
            .merges = merges,
            .visits = c.visits,
            .iterations = c.iterations,
            .interpreted = c.interpreted,
        };
    }

    pub fn portMissing(c: *Checker, family: Family) error{PortMissing} {
        c.missing = family;
        return error.PortMissing;
    }

    pub fn unknown(c: *Checker, reason: []const u8) (Allocator.Error || Writer.Error)!void {
        const entry = try c.unproven.getOrPut(c.arena, reason);
        if (!entry.found_existing) entry.key_ptr.* = try c.arena.dupe(u8, reason);
        if (c.options.trace == .off) return;
        const w = c.trace_out.?;
        try w.writeAll(if (std.mem.startsWith(u8, reason, "budget:")) "{\"event\":\"budget\"" else "{\"event\":\"unknown\"");
        try c.writeStamp(w);
        try w.writeAll(",\"reason\":");
        try pyjson.writeString(w, reason);
        try w.print(",\"visits\":{d}}}\n", .{c.visits});
    }

    fn writeStamp(c: *Checker, w: *Writer) Writer.Error!void {
        try c.writeFunction(w);
        try c.writeInstruction(w);
    }

    fn writeFunction(c: *Checker, w: *Writer) Writer.Error!void {
        var buffer: facts.FunctionNameBuffer = undefined;
        try w.writeAll(",\"function\":");
        try pyjson.writeString(w, c.tables.functionName(c.root, &buffer));
    }

    fn writeInstruction(c: *Checker, w: *Writer) Writer.Error!void {
        if (c.current.items.len == 0) {
            try w.writeAll(",\"instruction\":null");
        } else {
            try w.print(",\"instruction\":{d}", .{c.current.items[c.current.items.len - 1]});
        }
    }

    pub fn require(c: *Checker, kind: result_.RequirementKind, region: value_.RegionId, path: value_.PathId) Allocator.Error!void {
        const requirement: result_.Requirement = .{ .kind = kind, .region = region, .path = path };
        for (c.requirements.items) |existing| if (std.meta.eql(existing, requirement)) return;
        try c.requirements.append(c.arena, requirement);
    }

    pub fn addViolation(c: *Checker, v: result_.Violation) Error!void {
        if (c.options.trace != .off) {
            const w = c.trace_out.?;
            try w.writeAll("{\"event\":\"violation\"");
            try c.writeStamp(w);
            try w.writeAll(",\"rule\":");
            try pyjson.writeString(w, @tagName(v.rule));
            try w.writeAll(",\"spans\":[");
            try c.tables.writeLocationJson(w, v.borrow);
            try w.writeByte(',');
            try c.tables.writeLocationJson(w, v.invalidated);
            try w.writeByte(',');
            try c.tables.writeLocationJson(w, v.use);
            try w.print("],\"visits\":{d}}}\n", .{c.visits});
        }
        for (c.violations.items) |existing| if (std.meta.eql(existing, v)) return;
        try c.violations.append(c.arena, v);
    }

    /// The reference's violation(): a finding on a state that merged
    /// alternatives is reported as unproven, naming the merge sites.
    pub fn violation(c: *Checker, state: *const State, rule: result_.Rule, borrow: value_.LocationId, invalidated: value_.LocationId, use: value_.LocationId) Error!void {
        if (state.merges.count() == 0) {
            return c.addViolation(.{ .rule = rule, .borrow = borrow, .invalidated = invalidated, .use = use });
        }
        var reason: Writer.Allocating = .init(c.arena);
        try reason.writer.writeAll("merged-alternatives:");
        for (try c.sortedMerges(state.merges.keys()), 0..) |site, index| {
            if (index != 0) try reason.writer.writeByte(',');
            try reason.writer.writeAll(site);
        }
        try c.unknown(reason.written());
    }

    fn sortedMerges(c: *Checker, sites: []const value_.TextId) Allocator.Error![]const []const u8 {
        const names = try c.arena.alloc([]const u8, sites.len);
        for (names, sites) |*slot, site| slot.* = c.tables.string(site);
        std.mem.sort([]const u8, names, {}, struct {
            fn lessThan(_: void, a: []const u8, b: []const u8) bool {
                return std.mem.order(u8, a, b) == .lt;
            }
        }.lessThan);
        return names;
    }

    fn visit(c: *Checker) Error!bool {
        c.visits += 1;
        if (c.visits > c.options.visit_budget) {
            try c.unknown("budget:visits");
            return false;
        }
        c.interpreted = true;
        return true;
    }

    pub fn walk(c: *Checker, states: []*State, range: facts.Range) Error![]*State {
        var current = states;
        for (range.start..range.end()) |p| {
            const position: u32 = @intCast(p);
            const node = c.body.at(position);
            if (node.tag == .air and (node.tag.air == .block or node.tag.air == .dbg_inline_block)) {
                current = try c.enterBlock(current, position);
                for (current) |output| {
                    if (output.flow == .next) c.dropDeadSsa(output, node.number);
                }
            } else {
                var produced: std.ArrayList(*State) = .empty;
                for (current) |state| {
                    if (state.flow != .next) {
                        try produced.append(c.arena, state);
                        continue;
                    }
                    if (!try c.visit()) return &.{};
                    const outputs = try c.instruction(state, position);
                    const control_transfer = node.tag == .air and (node.tag.air == .br or node.tag.air == .repeat);
                    for (outputs) |output| {
                        if (output.flow == .next or control_transfer) c.dropDeadSsa(output, node.number);
                    }
                    try produced.appendSlice(c.arena, outputs);
                }
                current = produced.items;
            }
            if (current.len == 0) break;
        }
        return current;
    }

    fn dropDeadSsa(c: *Checker, state: *State, number: Inst) void {
        const liveness = &(c.liveness orelse return);
        var i: usize = 0;
        while (i < state.env.count()) {
            if (liveness.isLive(number, state.env.keys()[i])) {
                i += 1;
            } else state.env.orderedRemoveAt(i);
        }
        i = 0;
        while (i < state.assumptions.count()) {
            if (liveness.isLive(number, state.assumptions.keys()[i])) {
                i += 1;
            } else state.assumptions.orderedRemoveAt(i);
        }
    }

    fn enterBlock(c: *Checker, states: []*State, position: u32) Error![]*State {
        const node = c.body.at(position);
        try c.current.append(c.arena, node.number);
        defer _ = c.current.pop();
        var outputs: std.ArrayList(*State) = .empty;
        var entering: std.ArrayList(*State) = .empty;
        for (states) |state| {
            if (state.flow == .next or (state.flow == .br and state.flow.br == node.number)) {
                state.flow = .next;
                try entering.append(c.arena, state);
            } else try outputs.append(c.arena, state);
        }
        if (entering.items.len != 0) c.interpreted = true;
        for (entering.items) |state| {
            if (node.arms.len == 0) {
                try state.env.put(c.arena, node.number, try value_.make(c.arena, .{}));
                try outputs.append(c.arena, state);
                continue;
            }
            const one = try c.arena.alloc(*State, 1);
            one[0] = state;
            for (try c.walk(one, c.body.arm(position, 0))) |output| {
                if (output.flow == .br and output.flow.br == node.number) output.flow = .next;
                try output.env.put(c.arena, node.number, output.result);
                output.result = try value_.make(c.arena, .{});
                try outputs.append(c.arena, output);
            }
        }
        return c.join(outputs.items, .block, node.number);
    }

    /// The reference's join(): groups by flow, in the string order of the
    /// flow labels, and selects within each group.
    pub fn join(c: *Checker, states: []*State, kind: JoinKind, inst: Inst) Error![]*State {
        const Group = struct { label: []const u8, flow: Flow, states: std.ArrayList(*State) };
        var groups: std.ArrayList(Group) = .empty;
        for (states) |state| {
            for (groups.items) |*group| {
                if (group.flow.eql(state.flow)) {
                    try group.states.append(c.arena, state);
                    break;
                }
            } else {
                var label: Writer.Allocating = .init(c.arena);
                try state.flow.write(&label.writer);
                var members: std.ArrayList(*State) = .empty;
                try members.append(c.arena, state);
                try groups.append(c.arena, .{ .label = label.written(), .flow = state.flow, .states = members });
            }
        }
        std.mem.sort(Group, groups.items, {}, struct {
            fn lessThan(_: void, a: Group, b: Group) bool {
                return std.mem.order(u8, a.label, b.label) == .lt;
            }
        }.lessThan);
        var joined: std.ArrayList(*State) = .empty;
        for (groups.items) |group| {
            try joined.appendSlice(c.arena, try c.select(group.states.items, .{ .join = .{ .kind = kind, .inst = inst, .flow = group.flow } }));
        }
        return joined.items;
    }

    fn writeSite(c: *Checker, w: *Writer, site: Site) Writer.Error!void {
        var buffer: facts.FunctionNameBuffer = undefined;
        const name = c.tables.functionName(c.root, &buffer);
        switch (site) {
            .join => |join_site| {
                const prefix = switch (join_site.kind) {
                    .block => "block",
                    .branch => "branch",
                    .loop, .loop_exit => "loop",
                };
                try w.print("{s}:{s}:{d}", .{ prefix, name, join_site.inst });
                if (join_site.kind == .loop_exit) try w.writeAll(":exit");
                if (join_site.flow != .next) {
                    try w.writeByte(':');
                    try join_site.flow.write(w);
                }
            },
            .@"return" => try w.print("return:{s}", .{name}),
            .error_return => try w.print("error-return:{s}", .{name}),
            .exit_return => |kind| try w.print("{s}-return:{s}", .{ @tagName(kind), name }),
        }
    }

    /// The reference's select(): the first of each set of equal states, with
    /// the assumptions they agree on; past the alternative bound, all of them
    /// merged onto the first.
    pub fn select(c: *Checker, states: []*State, site: Site) Error![]*State {
        if (states.len <= 1) {
            c.peak = @max(c.peak, states.len);
            try c.traceSelect(site, states.len, states.len);
            return states;
        }
        var unique: std.AutoArrayHashMapUnmanaged([32]u8, *State) = .empty;
        for (states) |state| {
            defer _ = c.scratch_arena.reset(.retain_capacity);
            const key = try state_.signature(c.tables, c.scratch_arena.allocator(), state, .signature);
            const entry = try unique.getOrPut(c.arena, key);
            if (!entry.found_existing) {
                entry.value_ptr.* = state;
                continue;
            }
            const kept = entry.value_ptr.*;
            var i: usize = 0;
            while (i < kept.assumptions.count()) {
                const ref = kept.assumptions.keys()[i];
                const truth = kept.assumptions.values()[i];
                const other = state.assumptions.get(ref);
                if (other == null or other.? != truth) {
                    kept.assumptions.orderedRemoveAt(i);
                } else i += 1;
            }
        }
        const ordered = unique.values();
        c.peak = @max(c.peak, ordered.len);
        if (ordered.len <= c.options.alternatives) {
            try c.traceSelect(site, states.len, ordered.len);
            return ordered;
        }
        var label: Writer.Allocating = .init(c.arena);
        try c.writeSite(&label.writer, site);
        const name = try c.tables.intern(label.written());
        try c.merges.put(c.arena, name, {});
        const join_model: Join = .{ .tables = c.tables, .arena = c.arena };
        const merged = try join_model.mergeStates(ordered, name);
        try c.traceSelect(site, states.len, 1);
        return c.single(merged);
    }

    fn traceSelect(c: *Checker, site: Site, in: usize, out: usize) Error!void {
        if (c.options.trace == .off) return;
        const w = c.trace_out.?;
        try w.writeAll("{\"event\":\"select\"");
        try c.writeFunction(w);
        try w.print(",\"in\":{d}", .{in});
        try c.writeInstruction(w);
        try w.print(",\"out\":{d},\"site\":", .{out});
        var label: Writer.Allocating = .init(c.arena);
        try c.writeSite(&label.writer, site);
        try pyjson.writeString(w, label.written());
        try w.print(",\"visits\":{d}}}\n", .{c.visits});
    }

    fn traceStates(c: *Checker, outputs: []const *State) Error!void {
        if (c.options.trace != .states) return;
        const w = c.trace_out.?;
        for (outputs) |output| {
            defer _ = c.scratch_arena.reset(.retain_capacity);
            const digest = try state_.digest(c.tables, c.scratch_arena.allocator(), output);
            try w.print("{{\"digest\":\"{s}\",\"event\":\"state\",\"flow\":", .{&digest});
            var label: Writer.Allocating = .init(c.scratch_arena.allocator());
            try output.flow.write(&label.writer);
            try pyjson.writeString(w, label.written());
            try c.writeStamp(w);
            try w.writeAll(",\"loc\":");
            try c.tables.writeLocationJson(w, output.loc);
            try w.print(",\"visits\":{d}}}\n", .{c.visits});
        }
    }

    pub fn readCell(c: *Checker, cells: *const state_.Memory, region: value_.RegionId, path: value_.PathId) Error!*const Value {
        const model: Cells = .{ .tables = c.tables, .arena = c.arena };
        return model.read(cells, region, path) catch |err| switch (err) {
            error.IntegerRange => c.portMissing(.integers),
            error.OutOfMemory => error.OutOfMemory,
        };
    }

    pub fn loadCell(c: *Checker, cells: *const state_.Memory, region: value_.RegionId, path: value_.PathId) Error!*const Value {
        const model: Cells = .{ .tables = c.tables, .arena = c.arena };
        return model.load(cells, region, path) catch |err| switch (err) {
            error.IntegerRange => c.portMissing(.integers),
            error.OutOfMemory => error.OutOfMemory,
        };
    }

    pub fn writeCell(c: *Checker, cells: *state_.Memory, region: value_.RegionId, path: value_.PathId, v: *const Value) Error!void {
        const model: Cells = .{ .tables = c.tables, .arena = c.arena };
        return model.write(cells, region, path, v) catch |err| switch (err) {
            error.IntegerRange => c.portMissing(.integers),
            error.OutOfMemory => error.OutOfMemory,
        };
    }

    /// The reference's bound_returns: the root's exits so far, out of the
    /// frame and without bindings, selected per exit kind.
    pub fn boundReturns(c: *Checker) Error!void {
        const Group = struct { kind: value_.ExitKind, states: std.ArrayList(*State) };
        var groups: std.ArrayList(Group) = .empty;
        for (c.exits.items) |exit| {
            var i: usize = 0;
            while (i < exit.state.memory.count()) {
                if (c.tables.inFrame(exit.state.memory.keys()[i].region, c.root)) {
                    exit.state.memory.orderedRemoveAt(i);
                } else i += 1;
            }
            exit.state.env.clearRetainingCapacity();
            exit.state.assumptions.clearRetainingCapacity();
            for (groups.items) |*group| {
                if (group.kind == exit.result.exit_kind) {
                    try group.states.append(c.arena, exit.state);
                    break;
                }
            } else {
                var members: std.ArrayList(*State) = .empty;
                try members.append(c.arena, exit.state);
                try groups.append(c.arena, .{ .kind = exit.result.exit_kind, .states = members });
            }
        }
        var bounded: std.ArrayList(Exit) = .empty;
        for (groups.items) |group| {
            for (try c.select(group.states.items, .{ .exit_return = group.kind })) |selected| {
                try bounded.append(c.arena, .{ .state = selected, .result = selected.result });
            }
        }
        c.exits = bounded;
    }

    pub fn single(c: *Checker, state: *State) Allocator.Error![]*State {
        const one = try c.arena.alloc(*State, 1);
        one[0] = state;
        return one;
    }

    fn instruction(c: *Checker, state: *State, position: u32) Error![]*State {
        const node = c.body.at(position);
        try c.current.append(c.arena, node.number);
        defer _ = c.current.pop();
        const tag = switch (node.tag) {
            .air => |air| air,
            .other => return c.portMissing(.@"other-tags"),
        };
        const family = families.ofTag(tag);
        if (!family.ported() and family != .calls) {
            if (!summaries.fieldIndexTag(tag) or summaries.linear(c.body) == null) return c.portMissing(family);
        }
        const outputs = try c.dispatch(state, position, node, tag);
        try c.traceStates(outputs);
        return outputs;
    }

    fn dispatch(c: *Checker, state: *State, position: u32, node: Body.Node, tag: facts.AirTag) Error![]*State {
        const f = c.tables.f;
        _ = state.assumptions.orderedRemove(node.number);
        if (tag == .arg) return c.single(state);
        state.loc = try operands_.location(c, node.source);
        if (node.source == null and sourceTag(tag) and node.origin != .error_trace_bookkeeping) try c.unknown("missing-source");
        const real = c.body.operands(position);
        for (real) |operand| {
            if (operand.uninterpreted()) {
                try c.unknown("unsupported-structured-operand");
                break;
            }
        }
        var ops: Operands = .{ .real = real };
        if (typePrefixTag(tag) and (real.len == 0 or real[0].value != .type)) {
            if (node.result_type == null) try c.unknown("missing-result-type");
            ops.prefix = .{ .type_prefix = node.result_type };
        }

        var out: *const Value = &Value.empty;
        switch (tag) {
            .dbg_stmt, .dbg_var_ptr, .dbg_var_val, .dbg_arg_inline, .save_err_return_trace_index, .dbg_empty_stmt => {},
            .set_err_return_trace => {
                if (node.origin == .error_trace_bookkeeping) {
                    try memory.use(c, state, try operands_.get(c, state, ops, 0), false);
                } else {
                    try c.unknown("unsupported:set_err_return_trace");
                }
            },
            .err_return_trace => {
                if (node.origin != .error_trace_bookkeeping) try c.unknown("unsupported:err_return_trace");
                const region = try c.tables.region(.internal_trace);
                try state.kind.put(c.arena, region, .internal);
                const tokens = try c.arena.alloc(value_.Token, 1);
                tokens[0] = .{ .region = region, .path = .empty, .borrow = state.loc, .identity = null };
                out = try value_.make(c.arena, .{ .tokens = tokens });
            },
            .alloc, .ret_ptr => {
                var array: ?value_.Array = null;
                if (tag == .alloc) {
                    const name = c.body.resultType(position) orelse "";
                    const shape = types.arrayPointer(name) catch return c.portMissing(.integers);
                    if (shape) |s| array = .{ .count = s.count, .element = try c.tables.intern(s.element), .kind = .pointer };
                }
                const alignment: ?u64 = switch (node.detail) {
                    .alignment_bytes => |bytes| bytes,
                    else => null,
                };
                out = try memory.stackAddress(c, state, node.number, array, alignment);
            },
            .store, .store_safe => {
                const address = try operands_.get(c, state, ops, 0);
                const stored = try operands_.get(c, state, ops, 1);
                try memory.memoryStore(c, state, address, stored, false);
            },
            .load => {
                const result_type = c.body.resultType(position) orelse "";
                if (std.mem.startsWith(u8, result_type, "*const fn ")) return c.portMissing(.dispatch);
                const address = try operands_.get(c, state, ops, 1);
                out = try memory.typedLoad(c, state, address, operands_.typeName(f, ops.at(0)));
                if (out.poison and out.origin != null and out.tokens.len == 0 and
                    (std.mem.eql(u8, result_type, "[*]u8") or std.mem.eql(u8, result_type, "[*]const u8")))
                    return c.portMissing(.@"empty-slices");
            },
            .br => {
                const target = c.body.branchTarget(position).?;
                state.flow = .{ .br = target };
                state.result = try operands_.get(c, state, ops, 1);
                return c.single(state);
            },
            .struct_field_ptr_index_0, .struct_field_ptr_index_1, .struct_field_ptr_index_2, .struct_field_ptr_index_3 => {
                const base = c.body.source(position, 0) orelse return c.portMissing(.fields);
                if (!std.meta.eql(c.body.at(base).tag, facts.Tag{ .air = .ret_ptr })) return c.portMissing(.fields);
                const address = try operands_.get(c, state, ops, 1);
                if (address.poison or address.tokens.len != 1) return c.portMissing(.fields);
                const token = try c.arena.dupe(value_.Token, address.tokens);
                token[0].path = try c.tables.append(token[0].path, .{ .kind = .field, .index = .{ .number = summaries.fieldIndex(tag) } });
                token[0].borrow = state.loc;
                token[0].identity = .{ .frame = c.root, .inst = node.number };
                out = try value_.make(c.arena, .{ .tokens = token });
            },
            .borrow => out = try operands_.get(c, state, ops, 0),
            .lifetime_end => {
                const address = try operands_.get(c, state, ops, 0);
                for (address.tokens) |token| {
                    if (state.kind.get(token.region) == .stack and !state.status.contains(token.region))
                        try state.status.put(c.arena, token.region, state.loc);
                }
            },
            .call, .call_always_tail, .call_never_tail, .call_never_inline => out = try c.directReturn(state, ops),
            .ret, .ret_safe, .ret_load => {
                const operand = try operands_.get(c, state, ops, 0);
                state.result = if (tag == .ret_load) try memory.memoryLoad(c, state, operand) else operand;
                if (state.result.poison and !try c.conditionalPointerReturn(state, real)) try c.unknown("unknown-provenance");
                for (state.result.tokens) |token| {
                    if (c.tables.inFrame(token.region, c.root)) try c.violation(state, .R3, token.borrow, state.loc, state.loc);
                }
                for (state.memory.keys(), state.memory.values()) |place, stored| {
                    switch (c.tables.regionKey(place.region)) {
                        .global_decl, .literal_bytes, .param => {},
                        else => continue,
                    }
                    for (stored.tokens) |token| {
                        if (c.tables.inFrame(token.region, c.root)) try c.violation(state, .R3, token.borrow, state.loc, state.loc);
                    }
                }
                state.flow = .@"return";
                try c.exits.append(c.arena, .{ .state = try state.clone(c.arena), .result = state.result });
                return &.{};
            },
            .unreach, .trap => return &.{},
            .cond_br, .switch_br => return branches.transfer(c, state, position, node, ops, tag),
            .loop_switch_br => {
                try c.unknown("unsupported:loop_switch_br");
                return c.single(state);
            },
            .loop => return loops.transfer(c, state, position, node),
            .repeat => {
                state.flow = .repeat;
                return c.single(state);
            },
            .int_cast, .int_cast_safe, .trunc, .bit_cast, .bit_cast_safe, .ptr_cast, .int_from_ptr => out = try casts.transfer(c, state, position, node, ops, tag),
            .memset, .memset_safe, .memcpy, .memmove => try memops.transfer(c, state, ops, tag),
            .cmp_vector, .select, .reduce, .array_to_vector, .splat, .shuffle_one => out = try vectors.transfer(c, state, position, node, ops, tag),
            .atomic_load, .atomic_rmw, .atomic_store_monotonic, .atomic_store_release, .atomic_store_unordered, .cmpxchg_strong, .cmpxchg_weak => out = try atomics.transfer(c, state, ops, tag),
            else => unreachable,
        }
        if (out.constant == .alignment and !keepsAlignment(tag)) {
            var plain = out.*;
            plain.constant = .none;
            out = try value_.make(c.arena, plain);
        }
        try c.bindResult(state, node.number, out);
        return c.single(state);
    }

    fn bindResult(c: *Checker, state: *State, number: Inst, out: *const Value) Error!void {
        if (state.kind.count() > region_limit) return c.portMissing(.@"region-limit");
        try state.env.put(c.arena, number, try c.boundTokens(out));
    }

    fn boundTokens(c: *Checker, v: *const Value) Error!*const Value {
        var long_path = false;
        for (v.tokens) |token| long_path = long_path or c.tables.steps(token.path).len > token_limit;
        if (v.tokens.len > token_limit or long_path) {
            try c.unknown("budget:tokens");
            return &Value.poisoned;
        }
        return v;
    }

    /// The reference's conditional_pointer_return for a root, which has no
    /// callers.
    fn conditionalPointerReturn(c: *Checker, state: *State, real: []const facts.Operand) Error!bool {
        if (real.len != 1) return false;
        const ref = Body.ref(real[0]) orelse return false;
        const origin = state.result.origin orelse return false;
        if (state.kind.get(origin.region) != .param) return false;
        const steps = c.tables.steps(origin.path);
        if (steps.len == 0) return false;
        for (steps) |step| if (step.kind != .field or step.index != .number) return false;
        for (state.memory.keys()) |place| {
            if (place.region != origin.region) continue;
            if (overlaps(c, place.path, origin.path)) return false;
        }
        const position = c.body.definition(ref) orelse return false;
        const definition = c.body.at(position);
        if (definition.tag != .air or definition.tag.air != .load) return false;
        const result_type = c.body.resultType(position) orelse return false;
        if (!std.mem.startsWith(u8, result_type, "*")) return false;
        try c.require(.@"pointer-content", origin.region, origin.path);
        return true;
    }
};

fn overlaps(c: *Checker, a: value_.PathId, b: value_.PathId) bool {
    const x = c.tables.steps(a);
    const y = c.tables.steps(b);
    for (x[0..@min(x.len, y.len)], y[0..@min(x.len, y.len)]) |p, q| {
        if (p.kind == q.kind and p.index != .unknown and q.index != .unknown and !std.meta.eql(p.index, q.index)) return false;
        if (p.index == .unknown or q.index == .unknown) return true;
    }
    return true;
}

const summaries = @import("summaries.zig");
const branches = @import("branches.zig");
const loops = @import("loops.zig");
const memops = @import("memops.zig");
const vectors = @import("vectors.zig");
const atomics = @import("atomics.zig");
const casts = @import("casts.zig");

fn sourceTag(tag: facts.AirTag) bool {
    return switch (tag) {
        .alloc, .ret_ptr, .load, .store, .store_safe, .slice_elem_val, .call, .call_never_tail, .call_always_tail, .call_never_inline, .ret_load, .memcpy, .memmove, .memset, .memset_safe => true,
        else => false,
    };
}

fn typePrefixTag(tag: facts.AirTag) bool {
    return switch (tag) {
        .load, .bit_cast, .int_cast, .int_cast_safe, .trunc, .struct_field_ptr, .ptr_elem_ptr, .slice_elem_ptr, .aggregate_init, .slice, .ptr_add, .ptr_sub, .ptr_slice_ptr_ptr, .ptr_slice_len_ptr => true,
        .struct_field_ptr_index_0, .struct_field_ptr_index_1, .struct_field_ptr_index_2, .struct_field_ptr_index_3 => true,
        else => false,
    };
}

fn keepsAlignment(tag: facts.AirTag) bool {
    return switch (tag) {
        .alloc, .int_from_ptr, .ptr_cast, .load, .agg_field_val, .wrap_optional, .optional_payload, .wrap_errunion_payload, .unwrap_errunion_payload => true,
        else => false,
    };
}
