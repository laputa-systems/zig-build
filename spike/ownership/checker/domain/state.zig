//! One alternative of the abstract machine state.
//!
//! Canonical state serialization. A state digest is the lowercase hex SHA-256
//! of the state's canonical JSON text; checker/parity/state_digest.py computes
//! the same digest from the reference's State objects. The text is JSON as
//! CPython's json.dumps(separators=(',', ':'), ensure_ascii=True) writes it,
//! with object keys in sorted order. Every collection that is a set or a
//! mapping in the reference is an array sorted by the bytes of each element's
//! own canonical text, so the order of insertion never shows.
//!
//!   state = {"assumptions": [[REF, BOOL]...], "byte_regions": [REGION...],
//!            "callers": [[[[REF, VALUE]...], [[REF, BOOL]...]]...],
//!            "env": [[REF, VALUE]...], "flow": FLOW,
//!            "generation": [[SITE, COUNT]...], "kind": [[REGION, KIND]...],
//!            "memory": [[[REGION, PATH], VALUE]...], "merges": [SITE...],
//!            "result": VALUE,
//!            "status": [[REGION, LOCATION]...],
//!            "suspended": [[TOKEN, [CERTAINTY, LOCATION]]...],
//!            "uncertain": [REGION...]}
//!   value = {"array": null | [COUNT, ELEMENT, KIND], "constant": CONSTANT,
//!            "exit_kind": STR, "fields": [VALUE...], "initialization": STR,
//!            "length": "unknown" | "zero" | INT,
//!            "origin": null | [REGION, PATH], "poison": BOOL,
//!            "tokens": [TOKEN...]}
//!   CONSTANT = null | ["bool", BOOL] | ["int", INT] | ["str", STR]
//!            | ["NullPointer", STR] | ["ErrorName", STR]
//!            | ["AddressAlignment", INT]
//!            | ["ProjectedField", [CONTAINER, INT], LOCATION, IDENTITY]
//!            | ["WordRange", PATH, INT, INT, INT]
//!            | ["PointerOrder", REGION, REGION]
//!            | ["ActiveUnionField", STR, INT, STR, [INT, STR], CAPTURE]
//!            | ["NamedUnionTag", STR, null | INT]
//!   CAPTURE = null | [FRAME, REF, REF]
//!            | ["FunctionTable", STR, [[DIGEST, STR]...], STR]
//!   TOKEN = [REGION, PATH, LOCATION, IDENTITY]
//!   PATH = [[STEP, INDEX]...], INDEX an integer or a string
//!   LOCATION = the reference's Location tuple as an array of 2, 3, 4 or 6
//!   REF = the instruction number as a decimal string; REGION, SITE, FLOW,
//!   IDENTITY = the reference's strings; "merges" holds the join sites whose
//!   alternatives were merged into the state. "callers" holds the bindings
//!   and assumptions of each calling frame, outermost first, and is present
//!   only while a call is active.
//!
//! The location of the state is not part of the digest, as it is not part of
//! the reference's state_signature. The reference's state_signature is the
//! same text without the "merges" member; the hard signature that select()
//! deduplicates by also leaves out "assumptions".

const std = @import("std");
const Allocator = std.mem.Allocator;
const Writer = std.Io.Writer;
const Sha256 = std.crypto.hash.sha2.Sha256;

const value_ = @import("value.zig");
const Value = value_.Value;
const Inst = value_.Inst;
const RegionId = value_.RegionId;
const LocationId = value_.LocationId;
const Token = value_.Token;
const Place = value_.Place;
const SiteKey = value_.SiteKey;
const Tables = value_.Tables;
const pyjson = @import("../pyjson.zig");

pub const Kind = enum {
    stack,
    param,
    @"const",
    global,
    internal,
    heap,
};

pub const Certainty = enum { definite, possible };

pub const Suspension = struct {
    certainty: Certainty,
    at: LocationId,
};

/// Where control goes after the instruction that produced the state.
pub const Flow = union(enum) {
    next,
    br: Inst,
    repeat,
    @"return",

    pub fn eql(a: Flow, b: Flow) bool {
        return std.meta.eql(a, b);
    }

    pub fn write(flow: Flow, w: *Writer) Writer.Error!void {
        switch (flow) {
            .next => {},
            .br => |target| try w.print("br:{d}", .{target}),
            .repeat => try w.writeAll("repeat"),
            .@"return" => try w.writeAll("return"),
        }
    }
};

pub const Memory = std.ArrayHashMapUnmanaged(Place, *const Value, std.array_hash_map.AutoContext(Place), false);

pub const Env = std.AutoArrayHashMapUnmanaged(Inst, *const Value);
pub const Assumptions = std.AutoArrayHashMapUnmanaged(Inst, bool);

/// The bindings of a calling function while its callee runs.
pub const CallerFrame = struct {
    env: Env = .empty,
    assumptions: Assumptions = .empty,
};

/// All maps keep the reference's dict insertion order: a removal keeps the
/// order of the remaining entries.
pub const State = struct {
    env: Env = .empty,
    memory: Memory = .empty,
    status: std.AutoArrayHashMapUnmanaged(RegionId, LocationId) = .empty,
    uncertain: std.AutoArrayHashMapUnmanaged(RegionId, void) = .empty,
    kind: std.AutoArrayHashMapUnmanaged(RegionId, Kind) = .empty,
    generation: std.AutoArrayHashMapUnmanaged(SiteKey, u32) = .empty,
    suspended: std.AutoArrayHashMapUnmanaged(Token, Suspension) = .empty,
    assumptions: Assumptions = .empty,
    byte_regions: std.AutoArrayHashMapUnmanaged(RegionId, void) = .empty,
    merges: std.AutoArrayHashMapUnmanaged(value_.TextId, void) = .empty,
    /// The active calls, outermost first.
    callers: []CallerFrame = &.{},
    loc: LocationId = .unknown,
    flow: Flow = .next,
    result: *const Value = &Value.empty,

    /// A deep copy of the maps; values are shared. Owned by arena.
    pub fn clone(state: *const State, arena: Allocator) Allocator.Error!*State {
        const copy = try arena.create(State);
        copy.* = .{
            .env = try state.env.clone(arena),
            .memory = try state.memory.clone(arena),
            .status = try state.status.clone(arena),
            .uncertain = try state.uncertain.clone(arena),
            .kind = try state.kind.clone(arena),
            .generation = try state.generation.clone(arena),
            .suspended = try state.suspended.clone(arena),
            .assumptions = try state.assumptions.clone(arena),
            .byte_regions = try state.byte_regions.clone(arena),
            .merges = try state.merges.clone(arena),
            .callers = try arena.alloc(CallerFrame, state.callers.len),
            .loc = state.loc,
            .flow = state.flow,
            .result = state.result,
        };
        for (copy.callers, state.callers) |*slot, frame| {
            slot.* = .{ .env = try frame.env.clone(arena), .assumptions = try frame.assumptions.clone(arena) };
        }
        return copy;
    }
};

pub const Section = enum {
    digest,
    /// The reference's state_signature(state, soft=True).
    soft_signature,
    /// The reference's state_signature(state, soft=False).
    signature,
};

/// Writes the canonical text. scratch holds sort buffers and is reset by the
/// caller; nothing written to it outlives the call.
pub fn writeCanonical(tables: *const Tables, scratch: Allocator, state: *const State, section: Section, w: *Writer) (Writer.Error || Allocator.Error)!void {
    var e: Emitter = .{ .tables = tables, .scratch = scratch };
    try w.writeByte('{');
    if (section != .signature) {
        try w.writeAll("\"assumptions\":");
        try e.assumptions(&state.assumptions, w);
        try w.writeByte(',');
    }
    try w.writeAll("\"byte_regions\":");
    try e.regionSet(state.byte_regions.keys(), w);
    if (state.callers.len != 0) {
        try w.writeAll(",\"callers\":[");
        for (state.callers, 0..) |frame, index| {
            if (index != 0) try w.writeByte(',');
            try w.writeByte('[');
            try e.env(&frame.env, w);
            try w.writeByte(',');
            try e.assumptions(&frame.assumptions, w);
            try w.writeByte(']');
        }
        try w.writeByte(']');
    }
    try w.writeAll(",\"env\":");
    try e.env(&state.env, w);
    try w.writeAll(",\"flow\":");
    {
        var buffer: [32]u8 = undefined;
        var fixed: Writer = .fixed(&buffer);
        state.flow.write(&fixed) catch unreachable;
        try pyjson.writeString(w, fixed.buffered());
    }
    try w.writeAll(",\"generation\":");
    {
        var items = try e.list(state.generation.count());
        for (state.generation.keys(), state.generation.values()) |site, count| {
            const out = try items.next();
            var text: Writer.Allocating = .init(scratch);
            try text.writer.writeAll("stack:");
            try tables.writeFrame(&text.writer, site.frame);
            try text.writer.print(":{d}", .{site.inst});
            try out.writeByte('[');
            try pyjson.writeString(out, text.written());
            try out.print(",{d}]", .{count});
        }
        try items.finish(w);
    }
    try w.writeAll(",\"kind\":");
    {
        var items = try e.list(state.kind.count());
        for (state.kind.keys(), state.kind.values()) |region, kind| {
            const out = try items.next();
            try out.writeByte('[');
            try tables.writeRegionJson(out, region);
            try out.writeByte(',');
            try pyjson.writeString(out, @tagName(kind));
            try out.writeByte(']');
        }
        try items.finish(w);
    }
    try w.writeAll(",\"memory\":");
    {
        var items = try e.list(state.memory.count());
        for (state.memory.keys(), state.memory.values()) |place, v| {
            const out = try items.next();
            try out.writeAll("[[");
            try tables.writeRegionJson(out, place.region);
            try out.writeByte(',');
            try tables.writePathJson(out, place.path);
            try out.writeAll("],");
            try e.value(out, v);
            try out.writeByte(']');
        }
        try items.finish(w);
    }
    if (section == .digest) {
        try w.writeAll(",\"merges\":");
        var items = try e.list(state.merges.count());
        for (state.merges.keys()) |site| try pyjson.writeString(try items.next(), tables.string(site));
        try items.finish(w);
    }
    try w.writeAll(",\"result\":");
    try e.value(w, state.result);
    try w.writeAll(",\"status\":");
    {
        var items = try e.list(state.status.count());
        for (state.status.keys(), state.status.values()) |region, at| {
            const out = try items.next();
            try out.writeByte('[');
            try tables.writeRegionJson(out, region);
            try out.writeByte(',');
            try tables.writeLocationJson(out, at);
            try out.writeByte(']');
        }
        try items.finish(w);
    }
    try w.writeAll(",\"suspended\":");
    {
        var items = try e.list(state.suspended.count());
        for (state.suspended.keys(), state.suspended.values()) |token, suspension| {
            const out = try items.next();
            try out.writeByte('[');
            try tables.writeTokenJson(out, token);
            try out.writeAll(",[");
            try pyjson.writeString(out, @tagName(suspension.certainty));
            try out.writeByte(',');
            try tables.writeLocationJson(out, suspension.at);
            try out.writeAll("]]");
        }
        try items.finish(w);
    }
    try w.writeAll(",\"uncertain\":");
    try e.regionSet(state.uncertain.keys(), w);
    try w.writeByte('}');
}

pub fn digest(tables: *const Tables, scratch: Allocator, state: *const State) (Writer.Error || Allocator.Error)![Sha256.digest_length * 2]u8 {
    var buffer: [4096]u8 = undefined;
    var hashing: Writer.Hashing(Sha256) = .init(&buffer);
    try writeCanonical(tables, scratch, state, .digest, &hashing.writer);
    try hashing.writer.flush();
    return std.fmt.bytesToHex(hashing.hasher.finalResult(), .lower);
}

pub fn signature(tables: *const Tables, scratch: Allocator, state: *const State, section: Section) (Writer.Error || Allocator.Error)![Sha256.digest_length]u8 {
    var buffer: [4096]u8 = undefined;
    var hashing: Writer.Hashing(Sha256) = .init(&buffer);
    try writeCanonical(tables, scratch, state, section, &hashing.writer);
    try hashing.writer.flush();
    return hashing.hasher.finalResult();
}

const Emitter = struct {
    tables: *const Tables,
    scratch: Allocator,

    const List = struct {
        scratch: Allocator,
        items: []Writer.Allocating,
        used: usize = 0,

        fn next(items: *List) Allocator.Error!*Writer {
            items.items[items.used] = .init(items.scratch);
            items.used += 1;
            return &items.items[items.used - 1].writer;
        }

        fn finish(items: *List, w: *Writer) Writer.Error!void {
            const texts = items.items[0..items.used];
            std.mem.sort(Writer.Allocating, texts, {}, struct {
                fn lessThan(_: void, a: Writer.Allocating, b: Writer.Allocating) bool {
                    return std.mem.order(u8, a.writer.buffer[0..a.writer.end], b.writer.buffer[0..b.writer.end]) == .lt;
                }
            }.lessThan);
            try w.writeByte('[');
            for (texts, 0..) |text, index| {
                if (index != 0) try w.writeByte(',');
                try w.writeAll(text.writer.buffer[0..text.writer.end]);
            }
            try w.writeByte(']');
        }
    };

    fn list(e: *Emitter, count: usize) Allocator.Error!List {
        return .{ .scratch = e.scratch, .items = try e.scratch.alloc(Writer.Allocating, count) };
    }

    fn env(e: *Emitter, bindings: *const Env, w: *Writer) (Writer.Error || Allocator.Error)!void {
        var items = try e.list(bindings.count());
        for (bindings.keys(), bindings.values()) |ref, v| {
            const out = try items.next();
            try out.print("[\"{d}\",", .{ref});
            try e.value(out, v);
            try out.writeByte(']');
        }
        try items.finish(w);
    }

    fn assumptions(e: *Emitter, facts_: *const Assumptions, w: *Writer) (Writer.Error || Allocator.Error)!void {
        var items = try e.list(facts_.count());
        for (facts_.keys(), facts_.values()) |ref, truth| {
            const out = try items.next();
            try out.print("[\"{d}\",{s}]", .{ ref, if (truth) "true" else "false" });
        }
        try items.finish(w);
    }

    fn regionSet(e: *Emitter, regions: []const RegionId, w: *Writer) (Writer.Error || Allocator.Error)!void {
        var items = try e.list(regions.len);
        for (regions) |region| try e.tables.writeRegionJson(try items.next(), region);
        try items.finish(w);
    }

    fn value(e: *Emitter, w: *Writer, v: *const Value) (Writer.Error || Allocator.Error)!void {
        const tables = e.tables;
        try w.writeAll("{\"array\":");
        if (v.array) |array| {
            try w.print("[{d},", .{array.count});
            try pyjson.writeString(w, tables.string(array.element));
            try w.writeByte(',');
            try pyjson.writeString(w, @tagName(array.kind));
            try w.writeByte(']');
        } else try w.writeAll("null");
        try w.writeAll(",\"constant\":");
        switch (v.constant) {
            .none => try w.writeAll("null"),
            .boolean => |b| try w.writeAll(if (b) "[\"bool\",true]" else "[\"bool\",false]"),
            .integer => |n| {
                try w.writeAll("[\"int\",");
                try n.write(w);
                try w.writeByte(']');
            },
            .string => |s| {
                try w.writeAll("[\"str\",");
                try pyjson.writeString(w, tables.f.string(s));
                try w.writeByte(']');
            },
            .null_pointer => |s| {
                try w.writeAll("[\"NullPointer\",");
                try pyjson.writeString(w, tables.f.string(s));
                try w.writeByte(']');
            },
            .error_name => |s| {
                try w.writeAll("[\"ErrorName\",");
                try pyjson.writeString(w, tables.f.string(s));
                try w.writeByte(']');
            },
            .alignment => |bytes| try w.print("[\"AddressAlignment\",{d}]", .{bytes}),
            .projected_field => |witness| {
                const container = std.fmt.bytesToHex(tables.f.digest(witness.container).*, .lower);
                try w.print("[\"ProjectedField\",[\"{s}\",{d}],", .{ &container, witness.index });
                try tables.writeLocationJson(w, witness.parent_borrow);
                try w.writeByte(',');
                try tables.writeIdentityJson(w, witness.parent_identity);
                try w.writeByte(']');
            },
            .pointer_order => |order| {
                try w.writeAll("[\"PointerOrder\",");
                try tables.writeRegionJson(w, order.left);
                try w.writeByte(',');
                try tables.writeRegionJson(w, order.right);
                try w.writeByte(']');
            },
            .active_union_field => |active| {
                try w.writeAll("[\"ActiveUnionField\",");
                try pyjson.writeString(w, tables.string(active.union_type));
                try w.writeByte(',');
                try active.number.write(w);
                try w.writeByte(',');
                try pyjson.writeString(w, tables.f.string(active.tag_type));
                try w.print(",[{d},", .{active.field.index});
                try pyjson.writeString(w, tables.f.string(active.field.payload_type));
                try w.writeAll("],");
                if (active.capture) |capture| {
                    try w.writeByte('[');
                    try pyjson.writeString(w, try tables.frameAlloc(e.scratch, capture.frame));
                    try w.print(",\"{d}\",\"{d}\"]]", .{ capture.source, capture.projection });
                } else try w.writeAll("null]");
            },
            .named_union_tag => |tag| {
                try w.writeAll("[\"NamedUnionTag\",");
                try pyjson.writeString(w, tables.f.string(tag.tag_type));
                try w.writeByte(',');
                if (tag.number) |number| try number.write(w) else try w.writeAll("null");
                try w.writeByte(']');
            },
            .word_range => |view| {
                try w.writeAll("[\"WordRange\",");
                try tables.writePathJson(w, view.field);
                try w.print(",{d},{d},{d}]", .{ view.capacity, view.start, view.length });
            },
            .function_table => |table| try w.writeAll(tables.string(table.canonical)),
        }
        try w.writeAll(",\"exit_kind\":");
        try pyjson.writeString(w, @tagName(v.exit_kind));
        try w.writeAll(",\"fields\":[");
        for (v.fields, 0..) |field, index| {
            if (index != 0) try w.writeByte(',');
            try e.value(w, field);
        }
        try w.writeAll("],\"initialization\":");
        try pyjson.writeString(w, @tagName(v.initialization));
        try w.writeAll(",\"length\":");
        switch (v.length) {
            .unknown => try w.writeAll("\"unknown\""),
            .zero => try w.writeAll("\"zero\""),
            .count => |n| try w.print("{d}", .{n}),
        }
        try w.writeAll(",\"origin\":");
        if (v.origin) |origin| {
            try w.writeByte('[');
            try tables.writeRegionJson(w, origin.region);
            try w.writeByte(',');
            try tables.writePathJson(w, origin.path);
            try w.writeByte(']');
        } else try w.writeAll("null");
        try w.print(",\"poison\":{s},\"tokens\":", .{if (v.poison) "true" else "false"});
        var items = try e.list(v.tokens.len);
        for (v.tokens) |token| try tables.writeTokenJson(try items.next(), token);
        try items.finish(w);
        try w.writeByte('}');
    }
};
