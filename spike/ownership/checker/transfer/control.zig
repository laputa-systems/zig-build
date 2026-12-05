//! The checker of one root: the walk over structured control, blocks, joins
//! and select(), the instruction dispatch, and the result. It mirrors the
//! reference Checker for a root that calls nothing; every family that is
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
const contracts_ = @import("../contracts/set.zig");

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
    /// Owns the contract set and what init derives from it.
    contract_arena: std.heap.ArenaAllocator,
    contracts: contracts_.Set,
    /// The interfaces whose handle type a root parameter can have: every
    /// exported instance of the interface's file carries its pinned digest.
    interface_handles: []const *const contracts_.Interface,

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
    missing: ?Family = null,
    flow: ?Dataflow = null,
    merges: std.AutoArrayHashMapUnmanaged(value_.TextId, void) = .empty,
    iterations: u64 = 0,

    pub const InitError = Allocator.Error || error{InvalidContract};

    /// Loads the contracts compiled into the library; InvalidContract means
    /// the embedded data does not pass the loader's validation.
    pub fn init(gpa: Allocator, tables: *Tables, options: Options, trace_out: ?*Writer) InitError!Checker {
        var contract_arena: std.heap.ArenaAllocator = .init(gpa);
        errdefer contract_arena.deinit();
        var diagnostic: contracts_.Diagnostic = .{};
        const set = try contracts_.embedded(contract_arena.allocator(), &diagnostic);
        const handles = try boundInterfaces(contract_arena.allocator(), tables.f, set);
        return .{
            .gpa = gpa,
            .tables = tables,
            .options = options,
            .trace_out = trace_out,
            .root_arena = .init(gpa),
            .scratch_arena = .init(gpa),
            .contract_arena = contract_arena,
            .contracts = set,
            .interface_handles = handles,
        };
    }

    pub fn deinit(c: *Checker) void {
        c.root_arena.deinit();
        c.scratch_arena.deinit();
        c.contract_arena.deinit();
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
        c.flow = null;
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
            if (c.interfaceHandle(arg_type) != null) {
                try args.append(c.arena, try parameterHandle(c, .{ .region = region, .path = .empty, .borrow = loc, .identity = null }));
            } else if (types.isPointer(arg_type) or std.mem.indexOf(u8, arg_type, "mem.Allocator") != null) {
                const tokens = try c.arena.alloc(value_.Token, 1);
                tokens[0] = .{ .region = region, .path = .empty, .borrow = loc, .identity = null };
                try args.append(c.arena, try value_.make(c.arena, .{ .tokens = tokens }));
            } else {
                try args.append(c.arena, try value_.make(c.arena, .{}));
            }
        }
        try c.functionRoot(state, args.items);
    }

    pub fn interfaceHandle(c: *const Checker, type_name: []const u8) ?*const contracts_.Interface {
        for (c.interface_handles) |interface| {
            if (std.mem.eql(u8, interface.handle, type_name)) return interface;
        }
        return null;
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
        if (summaries.parameterReturn(&c.body)) return state.kind.count() <= region_limit;
        return summaries.orderedEffects(&c.body, c.arena);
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
        const merges = try c.sortedMerges(c.merges.keys());
        return .{
            .function = c.root,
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

    /// The root's def-use structure, built on first use.
    pub fn dataflow(c: *Checker) Allocator.Error!*const Dataflow {
        if (c.flow == null) c.flow = try Dataflow.init(c.arena, &c.body);
        return &c.flow.?;
    }

    /// The value's integer constant, or null when it holds none; an integer
    /// outside i64, which a path index cannot hold, ends the root.
    pub fn integerConstant(c: *Checker, v: *const Value) error{PortMissing}!?i64 {
        return switch (v.constant) {
            .integer => |integer| switch (integer) {
                .small => |number| number,
                .big => c.portMissing(.integers),
            },
            else => null,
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
        return c.writeCellAs(cells, region, path, v, null);
    }

    pub fn writeCellAs(c: *Checker, cells: *state_.Memory, region: value_.RegionId, path: value_.PathId, v: *const Value, store_type: ?[]const u8) Error!void {
        const model: Cells = .{ .tables = c.tables, .arena = c.arena };
        return model.writeAs(cells, region, path, v, store_type) catch |err| switch (err) {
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
        if (!family.ported()) return c.portMissing(family);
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
                const records_words = memory.recordsWords(c, state, real, address, stored);
                var store_type: ?[]const u8 = if (real.len == 2) casts.sourceType(c, .{ .real = real[1] }) else null;
                if (store_type) |name| if (name.len != 0) {
                    const pointer_type = casts.sourceType(c, .{ .real = real[0] }) orelse "";
                    if (pointer_type.len != name.len + 1 or pointer_type[0] != '*' or !std.mem.eql(u8, pointer_type[1..], name)) store_type = null;
                };
                try memory.memoryStoreAs(c, state, address, stored, false, store_type);
                if (records_words) return c.portMissing(.@"library-state");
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
            .abs, .add, .add_safe, .add_sat, .add_wrap, .sub, .sub_safe, .sub_sat, .sub_wrap, .mul, .mul_safe, .mul_wrap, .div_exact, .div_floor, .div_trunc, .rem, .mod, .min, .max, .bit_and, .bit_or, .xor, .not, .shl, .shl_sat, .shr, .clz, .ctz, .byte_swap, .bit_reverse, .cmp_eq, .cmp_neq, .cmp_lt, .cmp_lte, .cmp_gt, .cmp_gte, .ret_addr, .add_with_overflow, .sub_with_overflow, .mul_with_overflow, .shl_with_overflow => out = try scalars.transfer(c, state, position, node, ops, tag),
            .struct_field_ptr, .struct_field_ptr_index_0, .struct_field_ptr_index_1, .struct_field_ptr_index_2, .struct_field_ptr_index_3, .agg_field_val, .aggregate_init, .field_parent_ptr => out = try fields.transfer(c, state, position, node, ops, tag),
            .array_to_slice, .slice_ptr, .slice_elem_ptr, .ptr_elem_ptr, .slice, .ptr_add, .ptr_sub, .ptr_slice_ptr_ptr, .ptr_slice_len_ptr, .slice_elem_val, .array_elem_val, .slice_len => out = try slices.transfer(c, state, position, node, ops, tag),
            .wrap_optional, .optional_payload, .optional_payload_ptr, .optional_payload_ptr_set, .is_null, .is_non_null, .is_non_null_ptr => out = try optionals.transfer(c, state, ops, tag, c.body.resultType(position)),
            .set_union_tag, .get_union_tag, .is_named_enum_value, .tag_name, .union_init => out = try unions.transfer(c, state, position, node, ops, tag),
            .@"try", .try_cold, .try_ptr => return error_unions.try_(c, state, position, node, ops),
            .wrap_errunion_err, .wrap_errunion_payload, .unwrap_errunion_err, .unwrap_errunion_err_ptr, .unwrap_errunion_payload, .unwrap_errunion_payload_ptr, .is_non_err, .is_non_err_ptr, .errunion_payload_ptr_set, .error_cast, .int_from_error, .error_from_int, .error_name, .error_set_has_value, .cmp_lte_errors_len => out = try error_unions.transfer(c, state, position, node, ops, tag),
            .memset, .memset_safe, .memcpy, .memmove => try memops.transfer(c, state, ops, tag),
            .cmp_vector, .select, .reduce, .array_to_vector, .splat, .shuffle_one => out = try vectors.transfer(c, state, position, node, ops, tag),
            .atomic_load, .atomic_rmw, .atomic_store_monotonic, .atomic_store_release, .atomic_store_unordered, .cmpxchg_strong, .cmpxchg_weak => out = try atomics.transfer(c, state, ops, tag),
            else => unreachable,
        }
        const kept = switch (out.constant) {
            .alignment => keepsAlignment(tag),
            .word_range => keepsWordRange(tag),
            .projected_field => keepsProjectedField(tag),
            else => true,
        };
        if (!kept) {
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
const slices = @import("slices.zig");
const optionals = @import("optionals.zig");
const unions = @import("unions.zig");
const error_unions = @import("errors.zig");
const fields = @import("fields.zig");
const scalars = @import("scalars.zig");
const Dataflow = @import("dataflow.zig");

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

fn isFieldPointer(tag: facts.AirTag) bool {
    return switch (tag) {
        .struct_field_ptr, .struct_field_ptr_index_0, .struct_field_ptr_index_1, .struct_field_ptr_index_2, .struct_field_ptr_index_3 => true,
        else => false,
    };
}

fn keepsWordRange(tag: facts.AirTag) bool {
    return isFieldPointer(tag) or switch (tag) {
        .load, .ptr_cast, .ptr_add, .ptr_elem_ptr, .slice_elem_ptr, .slice => true,
        else => false,
    };
}

fn keepsProjectedField(tag: facts.AirTag) bool {
    return isFieldPointer(tag) or switch (tag) {
        .load, .ptr_cast, .wrap_optional, .optional_payload, .wrap_errunion_payload, .unwrap_errunion_payload, .agg_field_val => true,
        else => false,
    };
}

fn keepsAlignment(tag: facts.AirTag) bool {
    return switch (tag) {
        .alloc, .int_from_ptr, .ptr_cast, .load, .agg_field_val, .wrap_optional, .optional_payload, .wrap_errunion_payload, .unwrap_errunion_payload => true,
        else => false,
    };
}

/// The module file of a declaration key: the text before its last "::".
pub fn declarationSource(declaration: []const u8) []const u8 {
    const split = std.mem.lastIndexOf(u8, declaration, "::") orelse return "";
    return declaration[0..split];
}

fn boundInterfaces(arena: Allocator, f: *const facts.Facts, set: contracts_.Set) Allocator.Error![]const *const contracts_.Interface {
    var bound: std.ArrayList(*const contracts_.Interface) = .empty;
    for (set.interfaces) |*interface| {
        const pinned = interface.declaration.source_sha256.?;
        var seen = false;
        const uniform = for (f.functions) |function| {
            const digest = function.source_digest orelse continue;
            if (!std.mem.eql(u8, declarationSource(f.string(function.declaration)), interface.declaration.source)) continue;
            seen = true;
            const hex = std.fmt.bytesToHex(f.digest(digest).*, .lower);
            if (!std.mem.eql(u8, &hex, pinned)) break false;
        } else true;
        if (seen and uniform) try bound.append(arena, interface);
    }
    return bound.items;
}

/// The reference's parameter_handle: the parameter's token, with the
/// context and function table fields of the handle as its two fields.
fn parameterHandle(c: *Checker, token: value_.Token) Allocator.Error!*const Value {
    const tokens = try c.arena.alloc(value_.Token, 1);
    tokens[0] = token;
    const handle_fields = try c.arena.alloc(*const Value, 2);
    for (handle_fields, 0..) |*slot, index| {
        const field_tokens = try c.arena.alloc(value_.Token, 1);
        field_tokens[0] = token;
        field_tokens[0].path = try c.tables.path(&.{.{ .kind = .field, .index = .{ .number = @intCast(index) } }});
        slot.* = try value_.make(c.arena, .{ .tokens = field_tokens });
    }
    return value_.make(c.arena, .{ .tokens = tokens, .fields = handle_fields });
}
