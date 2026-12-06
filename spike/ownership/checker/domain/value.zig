//! Abstract values. A Value is immutable once built and may be shared by any
//! number of states and alternatives; every operation returns a new value.
//! Region, path and location keys are interned in Tables, whose render and
//! write functions reproduce the reference checker's strings and tuples.

const std = @import("std");
const Allocator = std.mem.Allocator;
const Writer = std.Io.Writer;

const facts = @import("../facts.zig");
const interning = @import("../intern.zig");
const pyjson = @import("../pyjson.zig");

pub const Inst = u32;
/// Index into Facts.functions.
pub const FunctionIndex = u32;

pub const TextId = enum(u32) { _ };
/// A call frame of the reference: the root's name, then "/CALL" per call
/// instruction on the active-call stack.
pub const FrameId = enum(u32) { _ };

pub const Frame = union(enum) {
    root: FunctionIndex,
    call: struct { parent: FrameId, inst: Inst },
};
pub const RegionId = enum(u32) { _ };
pub const PathId = enum(u32) {
    empty = 0,
    _,
};
pub const LocationId = enum(u32) {
    unknown = 0,
    _,
};

/// A storage region. The reference names regions by strings with meaning;
/// Tables.renderRegion gives that string.
pub const Region = union(enum) {
    /// stack:FRAME:INST#GENERATION
    stack: Site,
    /// param:FUNCTION:INST
    param: Param,
    /// global:decl:DECLARATION
    global_decl: facts.StringId,
    /// global:literal-bytes#0
    literal_bytes,
    /// internal:trace
    internal_trace,
};

pub const Site = struct {
    frame: FrameId,
    inst: Inst,
    generation: u32,
};

pub const Param = struct {
    function: FunctionIndex,
    inst: Inst,
};

/// The generation counter key of a stack site, stack:FRAME:INST.
pub const SiteKey = struct {
    frame: FrameId,
    inst: Inst,
};

pub const StepKind = enum { field, elem, slice, payload };

pub const StepIndex = union(enum) {
    number: i64,
    unknown,
    ptr,
    len,
};

pub const Step = struct {
    kind: StepKind,
    index: StepIndex,

    pub fn eql(a: Step, b: Step) bool {
        return a.kind == b.kind and std.meta.eql(a.index, b.index);
    }
};

/// A source position as the reference's Location tuple: (line, column),
/// (line, column, file), (line, column, file, context) or
/// (line, column, file, context, end_line, end_column).
pub const Location = struct {
    line: facts.Integer,
    column: facts.Integer,
    shape: Shape,

    pub const Shape = union(enum) {
        pair,
        file: facts.StringId,
        context: struct { file: facts.StringId, context: TextId },
        span: struct { file: facts.StringId, context: TextId, end_line: facts.Integer, end_column: facts.Integer },
    };
};

/// The function instance and instruction that produced a borrow.
pub const Identity = struct {
    frame: FrameId,
    inst: Inst,
};

pub const Token = struct {
    region: RegionId,
    path: PathId,
    borrow: LocationId,
    identity: ?Identity,

    pub fn order(a: Token, b: Token) std.math.Order {
        if (a.region != b.region) return std.math.order(@intFromEnum(a.region), @intFromEnum(b.region));
        if (a.path != b.path) return std.math.order(@intFromEnum(a.path), @intFromEnum(b.path));
        if (a.borrow != b.borrow) return std.math.order(@intFromEnum(a.borrow), @intFromEnum(b.borrow));
        const x = a.identity orelse return if (b.identity == null) .eq else .lt;
        const y = b.identity orelse return .gt;
        if (x.frame != y.frame) return std.math.order(@intFromEnum(x.frame), @intFromEnum(y.frame));
        return std.math.order(x.inst, y.inst);
    }

    pub fn lessThan(_: void, a: Token, b: Token) bool {
        return order(a, b) == .lt;
    }

    pub fn eql(a: Token, b: Token) bool {
        return order(a, b) == .eq;
    }
};

pub const Place = struct {
    region: RegionId,
    path: PathId,
};

pub const Constant = union(enum) {
    none,
    boolean: bool,
    integer: Int,
    string: facts.StringId,
    /// NullPointer(type_name)
    null_pointer: facts.StringId,
    /// ErrorName(name)
    error_name: facts.StringId,
    /// AddressAlignment(bytes)
    alignment: u64,
    /// ProjectedField(origin, parent_borrow, parent_identity)
    projected_field: ProjectedField,
    /// WordRange(field, capacity, start, length)
    word_range: WordRange,
    /// PointerOrder(left, right)
    pointer_order: PointerOrder,
    /// ActiveUnionField(union_type, number, tag_type, field, capture)
    active_union_field: ActiveUnionField,
    /// NamedUnionTag(tag_type, number)
    named_union_tag: NamedUnionTag,
    /// FunctionTable(pointer_type, fields, declaration)
    function_table: FunctionTable,

    pub fn eql(a: Constant, b: Constant) bool {
        return switch (a) {
            .integer => |x| b == .integer and x.eql(b.integer),
            .active_union_field => |x| b == .active_union_field and x.eql(b.active_union_field),
            .named_union_tag => |x| b == .named_union_tag and x.eql(b.named_union_tag),
            else => std.meta.eql(a, b),
        };
    }
};

pub const Int = @import("integer.zig").Int;

/// The variant a set_union_tag stored in a union.
pub const ActiveUnionField = struct {
    union_type: TextId,
    number: Int,
    tag_type: facts.StringId,
    field: facts.UnionField,
    /// The switch arm whose first instruction projects the payload.
    capture: ?Capture = null,

    pub const Capture = struct {
        frame: FrameId,
        source: Inst,
        projection: Inst,
    };

    pub fn eql(a: ActiveUnionField, b: ActiveUnionField) bool {
        return a.union_type == b.union_type and a.number.eql(b.number) and a.tag_type == b.tag_type and
            std.meta.eql(a.field, b.field) and std.meta.eql(a.capture, b.capture);
    }
};

/// The tag get_union_tag read from an active union field.
pub const NamedUnionTag = struct {
    tag_type: facts.StringId,
    number: ?Int,

    pub fn eql(a: NamedUnionTag, b: NamedUnionTag) bool {
        if (a.tag_type != b.tag_type) return false;
        if (a.number == null or b.number == null) return a.number == null and b.number == null;
        return a.number.?.eql(b.number.?);
    }
};

/// The regions of the two sides of a pointer comparison of the copy alias
/// check.
pub const PointerOrder = struct {
    left: RegionId,
    right: RegionId,
};

/// The witness of a field pointer projected from a single exact parent.
pub const ProjectedField = struct {
    container: facts.DigestId,
    index: u32,
    parent_borrow: LocationId,
    parent_identity: ?Identity,
};

/// A view of u16 words of a stack array field.
pub const WordRange = struct {
    field: PathId,
    capacity: u64,
    start: u64,
    length: u64,
};

/// A function table by content: canonical is the interned text of its
/// canonical constant form, ["FunctionTable", POINTER_TYPE, [[TARGET,
/// POINTER_TYPE]...], DECLARATION], so equal tables are equal constants.
pub const FunctionTable = struct {
    canonical: TextId,
    pointer_type: facts.StringId,
};

pub const Length = union(enum) {
    unknown,
    zero,
    count: u64,
};

pub const ArrayKind = enum { pointer, slice, literal };

pub const Array = struct {
    count: u64,
    element: TextId,
    kind: ArrayKind,
};

pub const ExitKind = enum { normal, success, @"error", unknown };
pub const Initialization = enum { definite, partial };

pub const Value = struct {
    /// Sorted by Token.order, without duplicates: a set.
    tokens: []const Token = &.{},
    fields: []const *const Value = &.{},
    origin: ?Place = null,
    poison: bool = false,
    exit_kind: ExitKind = .normal,
    length: Length = .unknown,
    constant: Constant = .none,
    initialization: Initialization = .definite,
    array: ?Array = null,

    pub const empty: Value = .{};
    pub const poisoned: Value = .{ .poison = true };
    pub const undefined_value: Value = .{ .poison = true, .initialization = .partial };

    pub fn isEmpty(v: *const Value) bool {
        return v.tokens.len == 0 and v.fields.len == 0 and !v.poison and v.origin == null and
            v.exit_kind == .normal and v.length == .unknown and v.constant == .none and
            v.initialization == .definite and v.array == null;
    }

    pub fn eql(a: *const Value, b: *const Value) bool {
        if (a == b) return true;
        if (a.tokens.len != b.tokens.len or a.fields.len != b.fields.len) return false;
        for (a.tokens, b.tokens) |x, y| if (!x.eql(y)) return false;
        for (a.fields, b.fields) |x, y| if (!x.eql(y)) return false;
        return std.meta.eql(a.origin, b.origin) and a.poison == b.poison and a.exit_kind == b.exit_kind and
            std.meta.eql(a.length, b.length) and a.constant.eql(b.constant) and
            a.initialization == b.initialization and std.meta.eql(a.array, b.array);
    }
};

pub fn make(arena: Allocator, value: Value) Allocator.Error!*const Value {
    const result = try arena.create(Value);
    result.* = value;
    return result;
}

/// Sorts and deduplicates tokens in place and returns the set.
pub fn tokenSet(tokens: []Token) []const Token {
    std.mem.sort(Token, tokens, {}, Token.lessThan);
    var kept: usize = 0;
    for (tokens) |token| {
        if (kept != 0 and tokens[kept - 1].eql(token)) continue;
        tokens[kept] = token;
        kept += 1;
    }
    return tokens[0..kept];
}

pub fn tokenUnion(arena: Allocator, values: []const *const Value) Allocator.Error![]const Token {
    var count: usize = 0;
    for (values) |value| count += value.tokens.len;
    if (count == 0) return &.{};
    const all = try arena.alloc(Token, count);
    var at: usize = 0;
    for (values) |value| {
        @memcpy(all[at..][0..value.tokens.len], value.tokens);
        at += value.tokens.len;
    }
    return tokenSet(all);
}

/// The reference's aggregate(fields).
pub fn aggregate(arena: Allocator, fields: []const *const Value) Allocator.Error!*const Value {
    var poison = false;
    for (fields) |field| poison = poison or field.poison;
    return make(arena, .{ .tokens = try tokenUnion(arena, fields), .fields = fields, .poison = poison });
}

/// The reference's union(values): the least value that covers every input.
pub fn join(arena: Allocator, input: []const *const Value) Allocator.Error!*const Value {
    var present: std.ArrayList(*const Value) = .empty;
    for (input) |value| if (!value.isEmpty()) try present.append(arena, value);
    const values = present.items;
    if (values.len == 0) return make(arena, .{});
    const absent = values.len != input.len;

    const first = values[0];
    var same_shape = true;
    var same_origin = true;
    var same_length = true;
    var same_constant = true;
    var same_array = true;
    var poison = absent;
    var partial = absent;
    var kinds: std.EnumSet(ExitKind) = .empty;
    for (values) |value| {
        same_shape = same_shape and value.fields.len == first.fields.len;
        same_origin = same_origin and std.meta.eql(value.origin, first.origin);
        same_length = same_length and std.meta.eql(value.length, first.length);
        same_constant = same_constant and value.constant.eql(first.constant);
        same_array = same_array and std.meta.eql(value.array, first.array);
        poison = poison or value.poison;
        partial = partial or value.initialization == .partial;
        kinds.insert(value.exit_kind);
    }
    if (absent or !same_constant) {
        for (values) |value| {
            if (value.constant == .active_union_field) return make(arena, .{ .tokens = try tokenUnion(arena, values), .poison = true });
        }
    }
    var fields: []const *const Value = &.{};
    if (same_shape and first.fields.len != 0) {
        const joined = try arena.alloc(*const Value, first.fields.len);
        const column = try arena.alloc(*const Value, values.len);
        for (joined, 0..) |*slot, index| {
            for (values, 0..) |value, row| column[row] = value.fields[index];
            slot.* = try join(arena, column);
        }
        fields = joined;
    }
    const exit_kind: ExitKind = if (kinds.count() == 1 and !absent) first.exit_kind else blk: {
        var others = kinds;
        others.remove(.normal);
        break :blk if (others.count() != 0) .unknown else .normal;
    };
    return make(arena, .{
        .tokens = try tokenUnion(arena, values),
        .fields = fields,
        .origin = if (same_origin) first.origin else null,
        .poison = poison or !same_shape,
        .exit_kind = exit_kind,
        .length = if (same_length) first.length else .unknown,
        .constant = if (same_constant) first.constant else .none,
        .initialization = if (partial) .partial else .definite,
        .array = if (same_array and !absent) first.array else null,
    });
}

/// Interned keys of one export: regions, paths, locations and derived text.
pub const Tables = struct {
    gpa: Allocator,
    arena: std.heap.ArenaAllocator,
    f: *const facts.Facts,
    regions: interning.Values(RegionId, Region) = .{},
    frames: interning.Values(FrameId, Frame) = .{},
    locations: interning.Values(LocationId, Location) = .{},
    text: interning.Strings(TextId) = .{},
    paths: std.ArrayHashMapUnmanaged([]const Step, void, PathContext, true) = .empty,

    pub fn init(gpa: Allocator, f: *const facts.Facts) Allocator.Error!Tables {
        var tables: Tables = .{ .gpa = gpa, .arena = .init(gpa), .f = f };
        errdefer tables.deinit();
        _ = try tables.path(&.{});
        _ = try tables.location(.{ .line = .{ .small = 0 }, .column = .{ .small = 0 }, .shape = .pair });
        return tables;
    }

    pub fn deinit(tables: *Tables) void {
        tables.regions.deinit(tables.gpa);
        tables.frames.deinit(tables.gpa);
        tables.locations.deinit(tables.gpa);
        tables.text.deinit(tables.gpa);
        tables.paths.deinit(tables.gpa);
        tables.arena.deinit();
        tables.* = undefined;
    }

    pub fn region(tables: *Tables, key: Region) Allocator.Error!RegionId {
        return tables.regions.intern(tables.gpa, key);
    }

    pub fn regionKey(tables: *const Tables, id: RegionId) Region {
        return tables.regions.get(id);
    }

    pub fn location(tables: *Tables, key: Location) Allocator.Error!LocationId {
        return tables.locations.intern(tables.gpa, key);
    }

    pub fn intern(tables: *Tables, bytes: []const u8) Allocator.Error!TextId {
        return tables.text.intern(tables.gpa, tables.arena.allocator(), bytes);
    }

    pub fn string(tables: *const Tables, id: TextId) []const u8 {
        return tables.text.get(id);
    }

    pub fn path(tables: *Tables, steps_: []const Step) Allocator.Error!PathId {
        const entry = try tables.paths.getOrPut(tables.gpa, steps_);
        if (!entry.found_existing) {
            entry.key_ptr.* = tables.arena.allocator().dupe(Step, steps_) catch |err| {
                tables.paths.swapRemoveAt(entry.index);
                return err;
            };
        }
        return @enumFromInt(entry.index);
    }

    pub fn steps(tables: *const Tables, id: PathId) []const Step {
        return tables.paths.keys()[@intFromEnum(id)];
    }

    pub fn append(tables: *Tables, base: PathId, step: Step) Allocator.Error!PathId {
        const head = tables.steps(base);
        const joined = try tables.gpa.alloc(Step, head.len + 1);
        defer tables.gpa.free(joined);
        @memcpy(joined[0..head.len], head);
        joined[head.len] = step;
        return tables.path(joined);
    }

    pub fn prefix(tables: *Tables, id: PathId, len: usize) Allocator.Error!PathId {
        const head = try tables.gpa.dupe(Step, tables.steps(id)[0..len]);
        defer tables.gpa.free(head);
        return tables.path(head);
    }

    /// Whether descendant extends ancestor by at least one step.
    pub fn strictlyExtends(tables: *const Tables, descendant: PathId, ancestor: PathId) bool {
        const long = tables.steps(descendant);
        const short = tables.steps(ancestor);
        if (long.len <= short.len) return false;
        for (short, long[0..short.len]) |a, b| if (!a.eql(b)) return false;
        return true;
    }

    pub fn functionName(tables: *const Tables, function: FunctionIndex, buffer: *facts.FunctionNameBuffer) []const u8 {
        return tables.f.functionName(tables.f.functions[function], buffer);
    }

    pub fn frame(tables: *Tables, key: Frame) Allocator.Error!FrameId {
        return tables.frames.intern(tables.gpa, key);
    }

    pub fn writeFrame(tables: *const Tables, w: *Writer, id: FrameId) Writer.Error!void {
        switch (tables.frames.get(id)) {
            .root => |function| {
                var buffer: facts.FunctionNameBuffer = undefined;
                try w.writeAll(tables.functionName(function, &buffer));
            },
            .call => |call| {
                try tables.writeFrame(w, call.parent);
                try w.print("/{d}", .{call.inst});
            },
        }
    }

    pub fn frameAlloc(tables: *const Tables, arena: Allocator, id: FrameId) Allocator.Error![]const u8 {
        var out: Writer.Allocating = .init(arena);
        tables.writeFrame(&out.writer, id) catch return error.OutOfMemory;
        return out.written();
    }

    /// Whether frame is ancestor or one of its callees, directly or not.
    pub fn frameWithin(tables: *const Tables, frame_: FrameId, ancestor: FrameId) bool {
        var current = frame_;
        while (true) {
            if (current == ancestor) return true;
            switch (tables.frames.get(current)) {
                .root => return false,
                .call => |call| current = call.parent,
            }
        }
    }

    pub fn renderRegion(tables: *const Tables, w: *Writer, id: RegionId) Writer.Error!void {
        var buffer: facts.FunctionNameBuffer = undefined;
        switch (tables.regionKey(id)) {
            .stack => |site| {
                try w.writeAll("stack:");
                try tables.writeFrame(w, site.frame);
                try w.print(":{d}#{d}", .{ site.inst, site.generation });
            },
            .param => |param| try w.print("param:{s}:{d}", .{ tables.functionName(param.function, &buffer), param.inst }),
            .global_decl => |declaration| try w.print("global:decl:{s}", .{tables.f.string(declaration)}),
            .literal_bytes => try w.writeAll("global:literal-bytes#0"),
            .internal_trace => try w.writeAll("internal:trace"),
        }
    }

    pub fn renderRegionAlloc(tables: *const Tables, arena: Allocator, id: RegionId) Allocator.Error![]const u8 {
        var out: Writer.Allocating = .init(arena);
        tables.renderRegion(&out.writer, id) catch return error.OutOfMemory;
        return out.written();
    }

    /// Whether the region name ends with the summary suffix "#0".
    pub fn isSummary(tables: *const Tables, id: RegionId) bool {
        return switch (tables.regionKey(id)) {
            .stack => |site| site.generation == 0,
            .param => false,
            .global_decl => |declaration| std.mem.endsWith(u8, tables.f.string(declaration), "#0"),
            .literal_bytes => true,
            .internal_trace => false,
        };
    }

    /// Whether the region name starts with "stack:FRAME:".
    pub fn inFrame(tables: *const Tables, id: RegionId, frame_: FrameId) bool {
        return switch (tables.regionKey(id)) {
            .stack => |site| site.frame == frame_,
            else => false,
        };
    }

    /// The reference's frame_stack prefixes: a stack region of the frame or
    /// of a frame it called.
    pub fn inFrameStack(tables: *const Tables, id: RegionId, frame_: FrameId) bool {
        return switch (tables.regionKey(id)) {
            .stack => |site| tables.frameWithin(site.frame, frame_),
            else => false,
        };
    }

    pub fn writeStep(w: *Writer, step: Step) Writer.Error!void {
        try w.writeByte('[');
        try pyjson.writeString(w, @tagName(step.kind));
        try w.writeByte(',');
        switch (step.index) {
            .number => |n| try w.print("{d}", .{n}),
            .unknown => try pyjson.writeString(w, "?"),
            .ptr => try pyjson.writeString(w, "ptr"),
            .len => try pyjson.writeString(w, "len"),
        }
        try w.writeByte(']');
    }

    pub fn writePathJson(tables: *const Tables, w: *Writer, id: PathId) Writer.Error!void {
        try w.writeByte('[');
        for (tables.steps(id), 0..) |step, index| {
            if (index != 0) try w.writeByte(',');
            try writeStep(w, step);
        }
        try w.writeByte(']');
    }

    /// The reference's repr() of a path tuple.
    pub fn writePathRepr(tables: *const Tables, w: *Writer, id: PathId) Writer.Error!void {
        const all = tables.steps(id);
        try w.writeByte('(');
        for (all, 0..) |step, index| {
            if (index != 0) try w.writeAll(", ");
            try w.print("('{s}', ", .{@tagName(step.kind)});
            switch (step.index) {
                .number => |n| try w.print("{d}", .{n}),
                .unknown => try w.writeAll("'?'"),
                .ptr => try w.writeAll("'ptr'"),
                .len => try w.writeAll("'len'"),
            }
            try w.writeByte(')');
        }
        if (all.len == 1) try w.writeByte(',');
        try w.writeByte(')');
    }

    pub fn writeRegionJson(tables: *const Tables, w: *Writer, id: RegionId) Writer.Error!void {
        var buffer: [1024]u8 = undefined;
        var fixed: Writer = .fixed(&buffer);
        tables.renderRegion(&fixed, id) catch {
            var allocating: Writer.Allocating = .init(tables.gpa);
            defer allocating.deinit();
            tables.renderRegion(&allocating.writer, id) catch return error.WriteFailed;
            return pyjson.writeString(w, allocating.written());
        };
        try pyjson.writeString(w, fixed.buffered());
    }

    pub fn writeLocationJson(tables: *const Tables, w: *Writer, id: LocationId) Writer.Error!void {
        const loc = tables.locations.get(id);
        try w.writeByte('[');
        try pyjson.writeInteger(w, tables.f, loc.line);
        try w.writeByte(',');
        try pyjson.writeInteger(w, tables.f, loc.column);
        switch (loc.shape) {
            .pair => {},
            .file => |file| {
                try w.writeByte(',');
                try pyjson.writeString(w, tables.f.string(file));
            },
            .context => |c| {
                try w.writeByte(',');
                try pyjson.writeString(w, tables.f.string(c.file));
                try w.writeByte(',');
                try pyjson.writeString(w, tables.string(c.context));
            },
            .span => |s| {
                try w.writeByte(',');
                try pyjson.writeString(w, tables.f.string(s.file));
                try w.writeByte(',');
                try pyjson.writeString(w, tables.string(s.context));
                try w.writeByte(',');
                try pyjson.writeInteger(w, tables.f, s.end_line);
                try w.writeByte(',');
                try pyjson.writeInteger(w, tables.f, s.end_column);
            },
        }
        try w.writeByte(']');
    }

    pub fn writeIdentityJson(tables: *const Tables, w: *Writer, identity: ?Identity) Writer.Error!void {
        const known = identity orelse return pyjson.writeString(w, "");
        var buffer: [1024]u8 = undefined;
        var fixed: Writer = .fixed(&buffer);
        if (tables.writeFrame(&fixed, known.frame)) {
            if (fixed.print(":{d}", .{known.inst})) {
                return pyjson.writeString(w, fixed.buffered());
            } else |_| {}
        } else |_| {}
        var allocating: Writer.Allocating = .init(tables.gpa);
        defer allocating.deinit();
        tables.writeFrame(&allocating.writer, known.frame) catch return error.WriteFailed;
        allocating.writer.print(":{d}", .{known.inst}) catch return error.WriteFailed;
        try pyjson.writeString(w, allocating.written());
    }

    pub fn writeTokenJson(tables: *const Tables, w: *Writer, token: Token) Writer.Error!void {
        try w.writeByte('[');
        try tables.writeRegionJson(w, token.region);
        try w.writeByte(',');
        try tables.writePathJson(w, token.path);
        try w.writeByte(',');
        try tables.writeLocationJson(w, token.borrow);
        try w.writeByte(',');
        try tables.writeIdentityJson(w, token.identity);
        try w.writeByte(']');
    }

    /// Python's tuple order of two locations, as min() and sorted() use it.
    pub fn locationOrder(tables: *const Tables, a: LocationId, b: LocationId) std.math.Order {
        if (a == b) return .eq;
        var x: Items = .{};
        var y: Items = .{};
        tables.locationItems(tables.locations.get(a), &x);
        tables.locationItems(tables.locations.get(b), &y);
        const n = @min(x.len, y.len);
        for (x.items[0..n], y.items[0..n]) |p, q| {
            const o = tables.itemOrder(p, q);
            if (o != .eq) return o;
        }
        return std.math.order(x.len, y.len);
    }

    const Item = union(enum) { integer: facts.Integer, f: facts.StringId, t: TextId };
    const Items = struct {
        items: [6]Item = undefined,
        len: usize = 0,

        fn add(list: *Items, item: Item) void {
            list.items[list.len] = item;
            list.len += 1;
        }
    };

    fn locationItems(tables: *const Tables, loc: Location, items: *Items) void {
        _ = tables;
        items.add(.{ .integer = loc.line });
        items.add(.{ .integer = loc.column });
        switch (loc.shape) {
            .pair => {},
            .file => |file| items.add(.{ .f = file }),
            .context => |c| {
                items.add(.{ .f = c.file });
                items.add(.{ .t = c.context });
            },
            .span => |s| {
                items.add(.{ .f = s.file });
                items.add(.{ .t = s.context });
                items.add(.{ .integer = s.end_line });
                items.add(.{ .integer = s.end_column });
            },
        }
    }

    fn itemOrder(tables: *const Tables, p: Item, q: Item) std.math.Order {
        return switch (p) {
            .integer => |a| integerOrder(tables.f, a, q.integer),
            .f => |a| std.mem.order(u8, tables.f.string(a), tables.itemString(q)),
            .t => |a| std.mem.order(u8, tables.string(a), tables.itemString(q)),
        };
    }

    fn itemString(tables: *const Tables, item: Item) []const u8 {
        return switch (item) {
            .f => |id| tables.f.string(id),
            .t => |id| tables.string(id),
            .integer => unreachable,
        };
    }
};

pub fn integerOrder(f: *const facts.Facts, a: facts.Integer, b: facts.Integer) std.math.Order {
    switch (a) {
        .small => |x| switch (b) {
            .small => |y| return std.math.order(x, y),
            .big => |y| return if (f.string(y)[0] == '-') .gt else .lt,
        },
        .big => |x| switch (b) {
            .small => return if (f.string(x)[0] == '-') .lt else .gt,
            .big => |y| {
                const p = f.string(x);
                const q = f.string(y);
                return json.Integer.order(.{ .negative = p[0] == '-', .text = p }, .{ .negative = q[0] == '-', .text = q });
            },
        },
    }
}

const json = @import("../facts/json.zig");

const PathContext = struct {
    pub fn hash(_: PathContext, key: []const Step) u32 {
        var hasher = std.hash.Wyhash.init(0);
        for (key) |step| {
            hasher.update(&.{@intFromEnum(step.kind)});
            switch (step.index) {
                .number => |n| {
                    hasher.update(&.{0});
                    hasher.update(std.mem.asBytes(&n));
                },
                .unknown => hasher.update(&.{1}),
                .ptr => hasher.update(&.{2}),
                .len => hasher.update(&.{3}),
            }
        }
        return @truncate(hasher.final());
    }

    pub fn eql(_: PathContext, a: []const Step, b: []const Step, _: usize) bool {
        if (a.len != b.len) return false;
        for (a, b) |x, y| if (!x.eql(y)) return false;
        return true;
    }
};
