//! The checker of one root: the walk over structured control, blocks, joins
//! and select(), the instruction dispatch, direct calls into exported bodies,
//! and the result. A call interprets the callee in a frame named after the
//! call instruction, with the caller's bindings saved in State.callers, by
//! recursion of the walk; Checker.call_depth bounds it. Every family that is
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

    /// The functions of each defined identity, by the digest that names it.
    instances: std.AutoHashMapUnmanaged(facts.DigestId, Instances),
    /// Per function: a contract is declared for its binding's declaration,
    /// so a call to it needs the contracts family.
    contract_candidates: []const bool,
    /// Per function: a span anchor or a bound interface's file covers it,
    /// so a finding inside it reports the call that entered the file.
    anchors: []const bool,

    arena: Allocator = undefined,
    root: value_.FunctionIndex = undefined,
    /// The function and frame being interpreted: the root's, or a callee's.
    function: value_.FunctionIndex = undefined,
    frame: value_.FrameId = undefined,
    /// The functions on the active-call stack, the root first, with the
    /// location of the call that entered each callee.
    active: std.ArrayList(value_.FunctionIndex) = .empty,
    call_sites: std.ArrayList(value_.LocationId) = .empty,
    bodies: std.AutoHashMapUnmanaged(value_.FunctionIndex, *Callee) = .empty,
    body: Body = undefined,
    liveness: ?liveness_.Liveness = null,
    unproven: std.StringArrayHashMapUnmanaged(void) = .empty,
    violations: std.ArrayList(result_.Violation) = .empty,
    requirements: std.ArrayList(result_.Requirement) = .empty,
    visits: u64 = 0,
    peak: usize = 0,
    reached: std.AutoArrayHashMapUnmanaged(value_.FunctionIndex, void) = .empty,
    interpreted: std.AutoArrayHashMapUnmanaged(value_.FunctionIndex, void) = .empty,
    discharged: std.AutoArrayHashMapUnmanaged(value_.FunctionIndex, void) = .empty,
    /// The declarations of the callees whose contract applied, and the
    /// callees themselves.
    contract_identities: std.AutoArrayHashMapUnmanaged(facts.StringId, void) = .empty,
    contract_instances: std.AutoArrayHashMapUnmanaged(value_.FunctionIndex, void) = .empty,
    unresolved: std.ArrayList(result_.Unresolved) = .empty,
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
        const derived = try derive(contract_arena.allocator(), tables.f, set, handles);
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
            .instances = derived.instances,
            .contract_candidates = derived.contract_candidates,
            .anchors = derived.anchors,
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
        c.function = root;
        c.frame = try c.tables.frame(.{ .root = root });
        c.active = .empty;
        c.call_sites = .empty;
        c.bodies = .empty;
        c.reached = .empty;
        c.interpreted = .empty;
        c.discharged = .empty;
        c.contract_identities = .empty;
        c.contract_instances = .empty;
        c.unresolved = .empty;
        try c.active.append(c.arena, root);
        try c.reached.put(c.arena, root, {});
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
        c.body = (try c.callee(c.root)).body;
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
        _ = try c.interpret(c.root, state, args.items);
    }

    const Callee = struct {
        body: Body,
        liveness: ?liveness_.Liveness,
    };

    /// The function's body and liveness, built on first use in the root.
    fn callee(c: *Checker, function: value_.FunctionIndex) Error!*Callee {
        const entry = try c.bodies.getOrPut(c.arena, function);
        if (entry.found_existing) return entry.value_ptr.*;
        const built = try c.arena.create(Callee);
        built.body = Body.init(c.arena, c.tables.f, function) catch |err| switch (err) {
            error.NumberRange => {
                _ = c.bodies.remove(function);
                return c.portMissing(.integers);
            },
            error.OutOfMemory => return error.OutOfMemory,
        };
        built.liveness = liveness_.compute(c.arena, &built.body) catch |err| switch (err) {
            error.UnsupportedControl => null,
            error.OutOfMemory => return error.OutOfMemory,
        };
        entry.value_ptr.* = built;
        return built;
    }

    pub fn interfaceHandle(c: *const Checker, type_name: []const u8) ?*const contracts_.Interface {
        for (c.interface_handles) |interface| {
            if (std.mem.eql(u8, interface.handle, type_name)) return interface;
        }
        return null;
    }

    const FunctionExits = struct {
        /// Each state's result is the value it returns.
        normal: []*State,
        errors: []*State,
    };

    /// The reference's function(): interprets the body in the current frame
    /// with the arguments bound, and selects its normal and error exits,
    /// whose states leave the frame's stack cells and bindings behind.
    fn interpret(c: *Checker, function_index: value_.FunctionIndex, state: *State, args: []const *const Value) Error!FunctionExits {
        const entry = try c.callee(function_index);
        c.body = entry.body;
        c.liveness = entry.liveness;
        c.flow = null;
        c.exits = .empty;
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
            c.discardFrame(exit.state);
            exit.state.env = .empty;
            exit.state.assumptions = .empty;
        }
        for (leftover) |remaining| {
            try c.unknown(if (remaining.flow == .br) "unresolved-branch" else "missing-return");
        }
        var errors: std.ArrayList(*State) = .empty;
        var normal: std.ArrayList(*State) = .empty;
        for (c.exits.items) |exit| {
            switch (exit.result.exit_kind) {
                .@"error" => try errors.append(c.arena, exit.state),
                .unknown => try errors.append(c.arena, try exit.state.clone(c.arena)),
                else => {},
            }
        }
        const selected_errors = try c.select(errors.items, .error_return);
        for (c.exits.items) |exit| {
            if (exit.result.exit_kind != .@"error") try normal.append(c.arena, exit.state);
        }
        const selected_normal = try c.select(normal.items, .@"return");
        return .{ .normal = selected_normal, .errors = selected_errors };
    }

    /// The reference's discard_frame: the cells of the frame's stack regions
    /// and of the frames it called.
    fn discardFrame(c: *Checker, state: *State) void {
        var i: usize = 0;
        while (i < state.memory.count()) {
            if (c.tables.inFrameStack(state.memory.keys()[i].region, c.frame)) {
                state.memory.orderedRemoveAt(i);
            } else i += 1;
        }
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
        const unresolved = try c.arena.dupe(result_.Unresolved, c.unresolved.items);
        std.mem.sort(result_.Unresolved, unresolved, tables, struct {
            fn lessThan(t: *const Tables, a: result_.Unresolved, b: result_.Unresolved) bool {
                return result_.Unresolved.order(t, a, b) == .lt;
            }
        }.lessThan);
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
            .reached = try c.sortedFunctions(c.reached.keys()),
            .interpreted = try c.sortedFunctions(c.interpreted.keys()),
            .discharged = try c.sortedFunctions(c.discharged.keys()),
            .contracts = try c.sortedIdentities(),
            .contract_instances = try c.sortedFunctions(c.contract_instances.keys()),
            .unresolved = unresolved,
        };
    }

    fn sortedIdentities(c: *Checker) Allocator.Error![]const []const u8 {
        const names = try c.arena.alloc([]const u8, c.contract_identities.count());
        for (names, c.contract_identities.keys()) |*slot, id| slot.* = c.tables.f.string(id);
        std.mem.sort([]const u8, names, {}, struct {
            fn lessThan(_: void, a: []const u8, b: []const u8) bool {
                return std.mem.order(u8, a, b) == .lt;
            }
        }.lessThan);
        return names;
    }

    fn sortedFunctions(c: *Checker, functions: []const value_.FunctionIndex) Allocator.Error![]const value_.FunctionIndex {
        const sorted = try c.arena.dupe(value_.FunctionIndex, functions);
        std.mem.sort(value_.FunctionIndex, sorted, c.tables, struct {
            fn lessThan(t: *const Tables, a: value_.FunctionIndex, b: value_.FunctionIndex) bool {
                var x: facts.FunctionNameBuffer = undefined;
                var y: facts.FunctionNameBuffer = undefined;
                return std.mem.order(u8, t.functionName(a, &x), t.functionName(b, &y)) == .lt;
            }
        }.lessThan);
        return sorted;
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
        try c.interpreted.put(c.arena, c.function, {});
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
        if (entering.items.len != 0) try c.interpreted.put(c.arena, c.function, {});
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
        const name = c.tables.functionName(c.function, &buffer);
        switch (site) {
            .join => |join_site| {
                const prefix = switch (join_site.kind) {
                    .block => "block",
                    .branch => "branch",
                    .loop, .loop_exit => "loop",
                };
                try w.print("{s}:", .{prefix});
                try c.tables.writeFrame(w, c.frame);
                try w.print(":{d}", .{join_site.inst});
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
            c.discardFrame(exit.state);
            exit.state.env = .empty;
            exit.state.assumptions = .empty;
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
        state.loc = try c.anchoredLocation(node.source);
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
                    if (c.tables.inFrame(token.region, c.frame)) try c.violation(state, .R3, token.borrow, state.loc, state.loc);
                }
                for (state.memory.keys(), state.memory.values()) |place, stored| {
                    switch (c.tables.regionKey(place.region)) {
                        .global_decl, .literal_bytes, .param => {},
                        else => if (!c.outlivesFrame(state, place.region)) continue,
                    }
                    for (stored.tokens) |token| {
                        if (c.tables.inFrame(token.region, c.frame)) try c.violation(state, .R3, token.borrow, state.loc, state.loc);
                    }
                }
                state.flow = .@"return";
                try c.exits.append(c.arena, .{ .state = try state.clone(c.arena), .result = state.result });
                return &.{};
            },
            .unreach, .trap => return &.{},
            .call, .call_always_tail, .call_never_inline, .call_never_tail => return c.call(state, position, node, ops),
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

    /// The reference's anchored_location: inside a function a span anchor
    /// covers, the location of the call that entered the outermost such
    /// callee.
    fn anchoredLocation(c: *Checker, source: ?facts.SourceId) Allocator.Error!value_.LocationId {
        for (c.active.items[1..], 0..) |function, depth| {
            if (c.anchors[function]) return c.call_sites.items[depth];
        }
        return operands_.location(c, source);
    }

    /// The deepest call the port interprets: a call that would enter a
    /// body below this many active functions ends the root with the reason
    /// port-missing:call-depth, as the reference observer records it.
    pub const call_depth = 32;

    /// The reference's call and call_outputs for a call whose callee is a
    /// function or external operand.
    fn call(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands) Error![]*State {
        const real = ops.real;
        if (real.len != 0 and real[0].value == .ref) return c.portMissing(.dispatch);
        const resolved: ?value_.FunctionIndex = if (real.len != 0 and real[0].value == .function)
            (if (c.instances.get(real[0].value.function)) |found| (if (found.count == 1) found.first else null) else null)
        else
            null;
        var args: std.ArrayList(*const Value) = .empty;
        for (1..real.len) |index| try args.append(c.arena, try operands_.get(c, state, ops, index));
        const result_type = c.body.resultType(position);

        const outcomes = try c.callOutcomes(state, node, real, resolved, args.items, result_type);
        if (result_type != null and std.mem.eql(u8, result_type.?, "noreturn")) return &.{};
        const outputs = try c.arena.alloc(*State, outcomes.len);
        for (outputs, outcomes) |*slot, outcome| {
            try outcome.state.env.put(c.arena, node.number, outcome.result);
            slot.* = outcome.state;
        }
        return outputs;
    }

    const Outcome = struct { state: *State, result: *const Value };

    fn callOutcomes(c: *Checker, state: *State, node: Body.Node, real: []const facts.Operand, resolved: ?value_.FunctionIndex, given: []const *const Value, result_type: ?[]const u8) Error![]Outcome {
        const f = c.tables.f;
        const index = resolved orelse {
            const external = real.len != 0 and real[0].value == .external;
            const callee_name: []const u8 = if (external)
                f.string(real[0].value.external.symbol)
            else if (real.len != 0 and real[0].value == .function)
                try c.arena.dupe(u8, &std.fmt.bytesToHex(f.digest(real[0].value.function).*, .lower))
            else
                "<indirect>";
            const record: result_.Unresolved = .{ .function = c.function, .loc = state.loc, .callee = callee_name };
            const known = for (c.unresolved.items) |existing| {
                if (existing.function == record.function and existing.loc == record.loc and std.mem.eql(u8, existing.callee, record.callee)) break true;
            } else false;
            if (!known) try c.unresolved.append(c.arena, record);
            try c.unknown(if (external) "undeclared-external" else "unresolved-callee");
            return c.oneOutcome(state, &Value.poisoned);
        };
        if (result_type != null and std.mem.eql(u8, result_type.?, "mem.Allocator")) return c.portMissing(.allocators);
        const entry = try c.callee(index);
        var parameters: std.ArrayList(u32) = .empty;
        for (entry.body.top.start..entry.body.top.end()) |p| {
            const at = entry.body.at(@intCast(p));
            if (at.tag == .air and at.tag.air == .arg) try parameters.append(c.arena, @intCast(p));
        }
        const caller: ?value_.FunctionIndex = if (parameters.items.len == given.len) c.function else null;
        const site: ?contracts_.CallSite = if (node.origin) |origin| .{ .tag = f.tagName(node.tag), .origin = @tagName(origin) } else null;
        const contract = try c.bindContract(index, result_type, caller, site);
        if (contract) |bound| if (contract_effects.family(bound.effect)) |needed| return c.portMissing(needed);
        const recursive = std.mem.indexOfScalar(value_.FunctionIndex, c.active.items, index) != null;
        if (contract == null and !recursive and c.active.items.len >= call_depth) return c.portMissing(.@"call-depth");
        try c.reached.put(c.arena, index, {});
        if (result_type == null) try c.unknown("missing-call-type");
        if (contract) |bound| {
            try c.contract_identities.put(c.arena, f.functions[index].declaration, {});
            try c.contract_instances.put(c.arena, index, {});
            return c.oneOutcome(state, try contract_effects.apply(c, state, bound.effect, given));
        }
        if (recursive) {
            try c.unknown("recursive-summary");
            return c.oneOutcome(state, &Value.poisoned);
        }
        var args = given;
        if (parameters.items.len != 0 and entry.body.at(parameters.items[0]).detail == .parameter_index) {
            const ordered = try c.arena.alloc(*const Value, parameters.items.len);
            for (ordered, parameters.items) |*slot, p| {
                const position_ = switch (entry.body.at(p).detail) {
                    .parameter_index => |n| n,
                    else => null,
                };
                if (position_ == null or position_.? >= given.len) {
                    try c.unknown("call-argument-position");
                    return c.oneOutcome(state, &Value.poisoned);
                }
                slot.* = given[position_.?];
            }
            args = ordered;
        } else if (parameters.items.len != 0 and parameters.items.len != given.len) {
            try c.unknown("call-argument-position");
            return c.oneOutcome(state, &Value.poisoned);
        }

        const before_loc = state.loc;
        const callers = try c.arena.alloc(state_.CallerFrame, state.callers.len + 1);
        @memcpy(callers[0..state.callers.len], state.callers);
        callers[state.callers.len] = .{ .env = state.env, .assumptions = state.assumptions };
        state.callers = callers;
        state.env = .empty;
        state.assumptions = .empty;

        const saved = .{ c.function, c.frame, c.body, c.liveness, c.flow, c.exits };
        try c.active.append(c.arena, index);
        try c.call_sites.append(c.arena, try operands_.location(c, node.source));
        try c.discharged.put(c.arena, index, {});
        c.function = index;
        c.frame = try c.tables.frame(.{ .call = .{ .parent = saved[1], .inst = node.number } });
        const exits = try c.interpret(index, state, args);
        c.function, c.frame, c.body, c.liveness, c.flow, c.exits = saved;
        _ = c.call_sites.pop();
        _ = c.active.pop();

        const fallible = result_type != null and std.mem.indexOfScalar(u8, result_type.?, '!') != null;
        var outcomes: std.ArrayList(Outcome) = .empty;
        for (exits.normal) |exit_state| {
            var result = exit_state.result;
            if (fallible) {
                var copy = result.*;
                copy.exit_kind = .success;
                result = try value_.make(c.arena, copy);
            }
            try outcomes.append(c.arena, .{ .state = resume_(exit_state, before_loc), .result = result });
        }
        for (exits.errors) |error_state| {
            const result = if (error_state.result.exit_kind == .@"error") error_state.result else try value_.make(c.arena, .{ .exit_kind = .@"error" });
            try outcomes.append(c.arena, .{ .state = resume_(error_state, before_loc), .result = result });
        }
        return outcomes.items;
    }

    /// The reference's ContractSet.bind for a structured call: the first
    /// contract for the callee's binding whose declaration, target,
    /// signature, callers, call site and shape all hold. No capability is
    /// enabled, as for a checker without a corpus.
    pub fn bindContract(c: *Checker, index: value_.FunctionIndex, result_type: ?[]const u8, caller: ?value_.FunctionIndex, site: ?contracts_.CallSite) Error!?*const contracts_.Contract {
        if (!c.contract_candidates[index]) return null;
        const f = c.tables.f;
        const binding = f.functions[index].identity.defined.binding.?;
        const wanted = result_type orelse return null;
        const signature = f.string(binding.signature);
        const result = contracts_.signatureResult(signature) orelse return null;
        if (!std.mem.eql(u8, result, wanted)) return null;
        const declared = (try contracts_.signatureParameters(c.arena, signature)) orelse return null;
        const entry = try c.callee(index);
        var runtime: std.ArrayList(?[]const u8) = .empty;
        for (entry.body.top.start..entry.body.top.end()) |p| {
            const at = entry.body.at(@intCast(p));
            if (at.tag == .air and at.tag.air == .arg) try runtime.append(c.arena, entry.body.resultType(@intCast(p)));
        }
        var position: usize = 0;
        for (declared) |parameter| {
            if (std.mem.eql(u8, parameter, "@TypeOf(.{})")) continue;
            if (position >= runtime.items.len) return null;
            const actual = runtime.items[position] orelse return null;
            if (!std.mem.eql(u8, actual, parameter)) return null;
            position += 1;
        }
        if (position != runtime.items.len) return null;
        for (c.contracts.contracts) |*contract| {
            if (!c.declarationBinds(contract.declaration, index)) continue;
            if (!std.mem.eql(u8, contract.target, f.string(f.target))) continue;
            if (contract.signatures) |signatures| {
                const listed = for (signatures) |text| {
                    if (std.mem.eql(u8, text, signature)) break true;
                } else false;
                if (!listed) continue;
            }
            if (contract.capability != null) continue;
            if (contract.callers.len != 0) {
                const who = caller orelse continue;
                const named = for (contract.callers) |declaration| {
                    if (c.declarationBinds(declaration, who)) break true;
                } else false;
                if (!named) continue;
            }
            if (contract.call) |expected| {
                const actual = site orelse continue;
                if (!std.mem.eql(u8, expected.tag, actual.tag) or !std.mem.eql(u8, expected.origin, actual.origin)) continue;
            }
            if (contract.shape) |shape| switch (shape) {
                .@"pointer-barrier" => if (!c.pointerBarrier(index, wanted, runtime.items)) continue,
            };
            return contract;
        }
        return null;
    }

    /// The reference's Declaration.binds.
    fn declarationBinds(c: *const Checker, declaration: contracts_.Declaration, index: value_.FunctionIndex) bool {
        const f = c.tables.f;
        const function = f.functions[index];
        const defined = switch (function.identity) {
            .defined => |defined| defined,
            .unsupported_identity => return false,
        };
        const binding = defined.binding orelse return false;
        if (!std.mem.eql(u8, declarationSource(f.string(function.declaration)), declaration.source)) return false;
        if (declaration.source_sha256) |pinned| {
            const digest = function.source_digest orelse return false;
            if (!std.mem.eql(u8, &std.fmt.bytesToHex(f.digest(digest).*, .lower), pinned)) return false;
        }
        return std.mem.eql(u8, f.string(binding.qualified_name), declaration.qualified_name) and
            std.mem.eql(u8, &std.fmt.bytesToHex(f.digest(binding.declaration_sha256).*, .lower), declaration.declaration_sha256);
    }

    /// The reference's pointer_barrier shape: fn (P) R whose body stores its
    /// argument into a slot and passes the slot's address to assembly.
    fn pointerBarrier(c: *Checker, index: value_.FunctionIndex, result_type: []const u8, runtime: []const ?[]const u8) bool {
        const f = c.tables.f;
        if (runtime.len != 1) return false;
        const parameter = runtime[0] orelse return false;
        const signature = f.string(f.functions[index].identity.defined.binding.?.signature);
        if (!std.mem.startsWith(u8, signature, "fn (") or !std.mem.endsWith(u8, signature, result_type)) return false;
        const middle = signature["fn (".len .. signature.len - result_type.len];
        if (!std.mem.endsWith(u8, middle, ") ") or !std.mem.eql(u8, middle[0 .. middle.len - 2], parameter)) return false;
        const body = &(c.bodies.get(index).?.body);
        var kept: [6]u32 = undefined;
        var count: usize = 0;
        for (body.top.start..body.top.end()) |p| {
            const at = body.at(@intCast(p));
            if (at.arms.len != 0) return false;
            if (at.tag == .air and (at.tag.air == .dbg_stmt or at.tag.air == .save_err_return_trace_index)) continue;
            if (count == kept.len) return false;
            kept[count] = @intCast(p);
            count += 1;
        }
        const expected = [_]facts.AirTag{ .arg, .alloc, .store_safe, .ptr_cast, .assembly, .ret_safe };
        if (count != expected.len) return false;
        for (kept, expected) |p, tag| {
            const at = body.at(p);
            if (at.tag != .air or at.tag.air != tag) return false;
        }
        const argument = body.at(kept[0]);
        const slot = body.at(kept[1]);
        const slot_type = body.resultType(kept[1]) orelse return false;
        const argument_type = body.resultType(kept[0]) orelse return false;
        if (slot_type.len != argument_type.len + 1 or slot_type[0] != '*' or !std.mem.eql(u8, slot_type[1..], argument_type)) return false;
        const store = body.operands(kept[2]);
        if (store.len != 2 or !plainRef(store[0], slot.number) or !plainRef(store[1], argument.number)) return false;
        const cast = body.operands(kept[3]);
        if (cast.len != 1 or !plainRef(cast[0], slot.number)) return false;
        const ret = body.operands(kept[5]);
        if (ret.len != 1 or ret[0].value != .constant or ret[0].value.constant != .null) return false;
        const ret_type = ret[0].type_name orelse return false;
        return std.mem.eql(u8, f.string(ret_type), "void");
    }

    fn oneOutcome(c: *Checker, state: *State, result: *const Value) Allocator.Error![]Outcome {
        const one = try c.arena.alloc(Outcome, 1);
        one[0] = .{ .state = state, .result = result };
        return one;
    }

    /// The reference's resume: the caller's bindings back, at the call.
    fn resume_(state: *State, loc: value_.LocationId) *State {
        if (state.callers.len != 0) {
            const frame = state.callers[state.callers.len - 1];
            state.callers = state.callers[0 .. state.callers.len - 1];
            state.env = frame.env;
            state.assumptions = frame.assumptions;
        } else {
            state.env = .empty;
            state.assumptions = .empty;
        }
        state.loc = loc;
        state.flow = .next;
        state.result = &Value.empty;
        return state;
    }

    /// The reference's outlives_frame: a live stack region of a calling
    /// frame, which a callee's cell can reach and which outlives its return.
    fn outlivesFrame(c: *Checker, state: *const State, region: value_.RegionId) bool {
        return state.kind.get(region) == .stack and !c.tables.inFrameStack(region, c.frame) and
            (!state.status.contains(region) or state.uncertain.contains(region));
    }

    /// The reference's conditional_pointer_return.
    fn conditionalPointerReturn(c: *Checker, state: *State, real: []const facts.Operand) Error!bool {
        if (state.callers.len != 0 or real.len != 1) return false;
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

fn plainRef(operand: facts.Operand, number: Inst) bool {
    return operand.type_name == null and (Body.ref(operand) orelse return false) == number;
}

const summaries = @import("summaries.zig");
const contract_effects = @import("contract_effects.zig");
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

pub const Instances = struct {
    first: value_.FunctionIndex,
    count: u32,
};

const Derived = struct {
    instances: std.AutoHashMapUnmanaged(facts.DigestId, Instances),
    contract_candidates: []const bool,
    anchors: []const bool,
};

/// What the checker reads per function of the export: the functions of each
/// name, the functions a declared contract may bind, and the anchored ones.
fn derive(arena: Allocator, f: *const facts.Facts, set: contracts_.Set, handles: []const *const contracts_.Interface) Allocator.Error!Derived {
    var instances: std.AutoHashMapUnmanaged(facts.DigestId, Instances) = .empty;
    const candidates = try arena.alloc(bool, f.functions.len);
    const anchors = try arena.alloc(bool, f.functions.len);
    const target = f.string(f.target);
    for (f.functions, 0..) |function, index| {
        candidates[index] = false;
        anchors[index] = false;
        const defined = switch (function.identity) {
            .defined => |defined| defined,
            .unsupported_identity => continue,
        };
        const entry = try instances.getOrPut(arena, defined.id);
        if (entry.found_existing) {
            entry.value_ptr.count += 1;
        } else entry.value_ptr.* = .{ .first = @intCast(index), .count = 1 };
        if (defined.binding) |binding| {
            const declaration_hex = std.fmt.bytesToHex(f.digest(binding.declaration_sha256).*, .lower);
            for (set.contracts) |contract| {
                if (std.mem.eql(u8, contract.declaration.qualified_name, f.string(binding.qualified_name)) and
                    std.mem.eql(u8, contract.declaration.declaration_sha256, &declaration_hex))
                {
                    candidates[index] = true;
                    break;
                }
            }
        }
        const digest = function.source_digest orelse continue;
        const source_hex = std.fmt.bytesToHex(f.digest(digest).*, .lower);
        const source = declarationSource(f.string(function.declaration));
        for (handles) |interface| {
            if (std.mem.eql(u8, interface.declaration.source, source) and std.mem.eql(u8, interface.declaration.source_sha256.?, &source_hex)) anchors[index] = true;
        }
        for (set.span_anchors) |anchor| {
            if (std.mem.eql(u8, anchor.source, source) and std.mem.eql(u8, anchor.source_sha256, &source_hex) and std.mem.eql(u8, anchor.target, target)) anchors[index] = true;
        }
    }
    return .{ .instances = instances, .contract_candidates = candidates, .anchors = anchors };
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
