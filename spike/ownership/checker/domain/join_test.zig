//! The join machinery against the reference: each test builds the states that
//! checker/parity/join_cases.py builds with the reference's State and Value,
//! applies the same join, and expects the state digest the reference's result
//! has.

const std = @import("std");
const testing = std.testing;
const Allocator = std.mem.Allocator;

const facts = @import("../facts.zig");
const jsonl = @import("../facts/jsonl.zig");
const value_ = @import("value.zig");
const Value = value_.Value;
const Token = value_.Token;
const RegionId = value_.RegionId;
const LocationId = value_.LocationId;
const Tables = value_.Tables;
const state_ = @import("state.zig");
const State = state_.State;
const Join = @import("join.zig").Join;
const Cells = @import("memory.zig").Cells;

const export_text =
    \\{"kind":"header","schema":"zig-ownership-export","version":16,"compiler_build_id":"3333333333333333333333333333333333333333333333333333333333333333","inputs_sha256":"3333333333333333333333333333333333333333333333333333333333333333","target":"x86_64-linux","optimize":"debug","strip":false}
    \\{"kind":"func","id":"1111111111111111111111111111111111111111111111111111111111111111","decl":"root:main.zig::@10","file":"main.zig","binding":{"qualified_name":"main.leak","signature":"fn (**u8) void","declaration_sha256":"4444444444444444444444444444444444444444444444444444444444444444"},"source_digest":null,"body":[{"index":0,"tag":"arg","operands":[],"arms":[],"parameter_index":0,"source":null,"result_type":"**u8","origin":null},{"index":1,"tag":"alloc","operands":[],"arms":[],"alignment_bytes":1,"source":{"file":"root:main.zig","line":3,"column":5},"result_type":"*u8","origin":null},{"index":2,"tag":"dbg_stmt","operands":[],"arms":[],"source":{"file":"root:main.zig","line":4,"column":5},"result_type":"void","origin":null},{"index":3,"tag":"store_safe","operands":[{"ref":0},{"ref":1}],"arms":[],"source":{"file":"root:main.zig","line":4,"column":5},"result_type":"void","origin":null},{"index":4,"tag":"ret_safe","operands":[{"constant":null,"type":"void"}],"arms":[],"source":{"file":"root:main.zig","line":5,"column":5},"result_type":"noreturn","origin":null}]}
    \\{"kind":"complete","functions":1,"sha256":"a7ca017943eeb62c023d75418a2c1de3c88bd7b206bfb238459a7ba52488546b"}
++ "\n";

const Fixture = struct {
    facts: facts.Facts,
    tables: Tables,
    arena_state: std.heap.ArenaAllocator,

    const root_frame: value_.FrameId = @enumFromInt(0);

    fn init(fixture: *Fixture) !void {
        var input: std.Io.Reader = .fixed(export_text);
        var diagnostic: jsonl.Diagnostic = .{};
        fixture.facts = try jsonl.read(testing.allocator, &input, &diagnostic);
        errdefer fixture.facts.deinit();
        fixture.tables = try Tables.init(testing.allocator, &fixture.facts);
        errdefer fixture.tables.deinit();
        std.debug.assert(try fixture.tables.frame(.{ .root = 0 }) == root_frame);
        fixture.arena_state = .init(testing.allocator);
    }

    fn deinit(fixture: *Fixture) void {
        fixture.arena_state.deinit();
        fixture.tables.deinit();
        fixture.facts.deinit();
    }

    fn arena(fixture: *Fixture) Allocator {
        return fixture.arena_state.allocator();
    }

    fn join(fixture: *Fixture) Join {
        return .{ .tables = &fixture.tables, .arena = fixture.arena() };
    }

    fn stack(fixture: *Fixture, inst: value_.Inst, generation: u32) !RegionId {
        return fixture.tables.region(.{ .stack = .{ .frame = root_frame, .inst = inst, .generation = generation } });
    }

    fn parameter(fixture: *Fixture) !RegionId {
        return fixture.tables.region(.{ .param = .{ .function = 0, .inst = 0 } });
    }

    fn at(fixture: *Fixture, line: i64, column: i64) !LocationId {
        const file = for (fixture.facts.strings, 0..) |text, index| {
            if (std.mem.eql(u8, text, "root:main.zig")) break @as(facts.StringId, @enumFromInt(index));
        } else return error.TestUnexpectedResult;
        return fixture.tables.location(.{ .line = .{ .small = line }, .column = .{ .small = column }, .shape = .{ .file = file } });
    }

    fn token(fixture: *Fixture, region: RegionId, borrow: LocationId) Token {
        _ = fixture;
        return .{ .region = region, .path = .empty, .borrow = borrow, .identity = null };
    }

    fn make(fixture: *Fixture, v: Value) !*const Value {
        return value_.make(fixture.arena(), v);
    }

    fn integer(fixture: *Fixture, n: i64) !*const Value {
        return fixture.make(.{ .constant = .{ .integer = .{ .small = n } } });
    }

    fn holding(fixture: *Fixture, tokens: []const Token) !*const Value {
        return fixture.make(.{ .tokens = value_.tokenSet(try fixture.arena().dupe(Token, tokens)) });
    }

    fn fields(fixture: *Fixture, items: []const *const Value) ![]const *const Value {
        return fixture.arena().dupe(*const Value, items);
    }

    fn place(fixture: *Fixture, region: RegionId, steps: []const value_.Step) !value_.Place {
        return .{ .region = region, .path = try fixture.tables.path(steps) };
    }

    fn site(inst: value_.Inst) value_.SiteKey {
        return .{ .frame = root_frame, .inst = inst };
    }

    fn expectDigest(fixture: *Fixture, expected: []const u8, state: *const State) !void {
        var scratch: std.heap.ArenaAllocator = .init(testing.allocator);
        defer scratch.deinit();
        const digest = try state_.digest(&fixture.tables, scratch.allocator(), state);
        try testing.expectEqualStrings(expected, &digest);
    }
};

const field_0: value_.Step = .{ .kind = .field, .index = .{ .number = 0 } };

test "merge_states keeps the first state's order, unions values and joins status as the reference does" {
    var x: Fixture = undefined;
    try x.init();
    defer x.deinit();
    const a = x.arena();
    const t1 = x.token(try x.stack(1, 1), try x.at(3, 5));
    const t2 = x.token(try x.stack(1, 2), try x.at(5, 5));
    const t3 = x.token(try x.stack(3, 1), try x.at(6, 6));

    var first: State = .{};
    try first.kind.put(a, try x.parameter(), .param);
    try first.kind.put(a, try x.stack(1, 1), .stack);
    try first.kind.put(a, try x.stack(3, 1), .stack);
    try first.generation.put(a, Fixture.site(1), 1);
    try first.generation.put(a, Fixture.site(3), 1);
    try first.memory.put(a, try x.place(try x.stack(1, 1), &.{}), try x.integer(1));
    try first.memory.put(a, try x.place(try x.parameter(), &.{field_0}), try x.holding(&.{t1}));
    try first.env.put(a, 2, try x.holding(&.{t1}));
    try first.env.put(a, 4, try x.make(.{ .constant = .{ .boolean = true } }));
    try first.env.put(a, 8, &Value.poisoned);
    try first.status.put(a, try x.stack(3, 1), try x.at(9, 1));
    try first.assumptions.put(a, 4, true);
    try first.assumptions.put(a, 6, false);
    try first.suspended.put(a, t1, .{ .certainty = .definite, .at = try x.at(4, 1) });
    first.result = try x.integer(7);

    var second: State = .{};
    try second.kind.put(a, try x.parameter(), .param);
    try second.kind.put(a, try x.stack(1, 1), .stack);
    try second.kind.put(a, try x.stack(1, 2), .stack);
    try second.kind.put(a, try x.stack(3, 1), .stack);
    try second.generation.put(a, Fixture.site(1), 2);
    try second.generation.put(a, Fixture.site(3), 1);
    try second.memory.put(a, try x.place(try x.stack(1, 1), &.{}), try x.integer(2));
    try second.memory.put(a, try x.place(try x.stack(1, 2), &.{}), &Value.poisoned);
    try second.env.put(a, 2, try x.holding(&.{t2}));
    try second.env.put(a, 5, &Value.empty);
    try second.env.put(a, 8, try x.make(.{ .fields = try x.fields(&.{try x.holding(&.{t3})}) }));
    try second.status.put(a, try x.stack(1, 1), try x.at(6, 1));
    try second.status.put(a, try x.stack(1, 2), try x.at(8, 1));
    try second.assumptions.put(a, 4, true);
    try second.assumptions.put(a, 6, true);
    try second.suspended.put(a, t1, .{ .certainty = .possible, .at = try x.at(7, 1) });
    try second.byte_regions.put(a, try x.stack(1, 2), {});
    second.result = try x.integer(8);

    var third: State = .{};
    try third.kind.put(a, try x.parameter(), .param);
    try third.kind.put(a, try x.stack(1, 1), .stack);
    try third.kind.put(a, try x.stack(1, 3), .stack);
    try third.generation.put(a, Fixture.site(1), 3);
    try third.memory.put(a, try x.place(try x.stack(1, 1), &.{}), try x.integer(1));
    try third.env.put(a, 5, &Value.poisoned);
    try third.env.put(a, 2, try x.holding(&.{t1}));
    try third.status.put(a, try x.stack(1, 1), try x.at(5, 2));
    try third.status.put(a, try x.stack(1, 3), try x.at(2, 2));
    try third.merges.put(a, try x.tables.intern("block:earlier"), {});

    const site = try x.tables.intern("branch:1111111111111111111111111111111111111111111111111111111111111111:9");
    const merged = try x.join().mergeStates(&.{ &first, &second, &third }, site);
    try x.expectDigest("4543de961f6dfc3364684eec6fc5a294577328470078d13815a45c0bcd2ad215", merged);
}

test "widen_loop forgets plain places that differ and keeps the rest as the reference does" {
    var x: Fixture = undefined;
    try x.init();
    defer x.deinit();
    const a = x.arena();
    var first: State = .{};
    var second: State = .{};
    try first.memory.put(a, try x.place(try x.stack(1, 1), &.{}), try x.integer(1));
    try first.memory.put(a, try x.place(try x.stack(1, 2), &.{}), try x.integer(3));
    try first.memory.put(a, try x.place(try x.stack(1, 3), &.{}), try x.integer(1));
    try first.memory.put(a, try x.place(try x.stack(1, 4), &.{}), try x.integer(5));
    try second.memory.put(a, try x.place(try x.stack(1, 1), &.{}), try x.integer(2));
    try second.memory.put(a, try x.place(try x.stack(1, 2), &.{}), try x.integer(3));
    try second.memory.put(a, try x.place(try x.stack(1, 3), &.{}), &Value.poisoned);
    try x.join().widenLoop(&.{ &first, &second });
    try x.expectDigest("e80f69622ec8e35d6e90bd78de9d6be4437e6f3a19e00ff7c8cc646853ce2767", &first);
    try x.expectDigest("e1ea01896b96970d6e6b8e013674eaa50f04178884f00017f17ca1ae0622c56b", &second);
}

test "normalize renames generations in site order and merges colliding regions as the reference does" {
    var x: Fixture = undefined;
    try x.init();
    defer x.deinit();
    const a = x.arena();
    var tokens: [5]Token = undefined;
    for (1..5) |generation| tokens[generation] = x.token(try x.stack(1, @intCast(generation)), try x.at(10 + @as(i64, @intCast(generation)), 1));
    const t12 = x.token(try x.stack(12, 1), try x.at(20, 1));
    var state: State = .{};
    for (1..5) |generation| try state.kind.put(a, try x.stack(1, @intCast(generation)), .stack);
    try state.kind.put(a, try x.stack(12, 1), .stack);
    try state.generation.put(a, Fixture.site(1), 4);
    try state.generation.put(a, Fixture.site(12), 1);
    for (1..5) |generation| try state.memory.put(a, try x.place(try x.stack(1, @intCast(generation)), &.{}), try x.integer(@intCast(generation)));
    try state.memory.put(a, try x.place(try x.stack(12, 1), &.{field_0}), try x.holding(&.{ tokens[4], t12 }));
    try state.env.put(a, 7, try x.holding(&.{tokens[2]}));
    try state.env.put(a, 8, try x.make(.{
        .fields = try x.fields(&.{try x.holding(&.{tokens[3]})}),
        .origin = try x.place(try x.stack(1, 3), &.{}),
    }));
    try state.status.put(a, try x.stack(1, 2), try x.at(30, 1));
    try state.status.put(a, try x.stack(1, 4), try x.at(31, 1));
    try state.uncertain.put(a, try x.stack(1, 4), {});
    try state.suspended.put(a, tokens[1], .{ .certainty = .definite, .at = try x.at(32, 1) });
    try state.suspended.put(a, tokens[2], .{ .certainty = .possible, .at = try x.at(33, 1) });
    try state.byte_regions.put(a, try x.stack(1, 3), {});
    state.result = try x.holding(&.{tokens[1]});
    try x.join().normalize(&state);
    try x.expectDigest("da5aff0b860b85cca01c459ab9735b3616b92a30381ffceabf2dee3031693250", &state);
}

test "read_cell keeps a field below a possibly uninitialized whole value possibly uninitialized, as the reference's covering_content does" {
    var fixture: Fixture = undefined;
    try fixture.init();
    defer fixture.deinit();
    const cells: Cells = .{ .tables = &fixture.tables, .arena = fixture.arena() };
    const field_1: value_.Step = .{ .kind = .field, .index = .{ .number = 1 } };
    var memory: state_.Memory = .empty;
    const pair = try fixture.stack(1, 0);
    try memory.put(fixture.arena(), try fixture.place(pair, &.{}), &Value.undefined_value);
    try memory.put(fixture.arena(), try fixture.place(pair, &.{field_0}), try fixture.integer(1));
    const unwritten = try cells.read(&memory, pair, try fixture.tables.path(&.{field_1}));
    try testing.expect(unwritten.poison and unwritten.initialization == .partial);
    const written = try cells.read(&memory, pair, try fixture.tables.path(&.{field_0}));
    try testing.expect(written.eql(try fixture.integer(1)));
    const known = try fixture.stack(2, 0);
    try memory.put(fixture.arena(), try fixture.place(known, &.{}), try fixture.integer(3));
    try testing.expect((try cells.read(&memory, known, try fixture.tables.path(&.{field_1}))).isEmpty());
}
