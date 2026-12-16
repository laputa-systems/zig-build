//! The result of checking one root, with the keys and canonical JSON of the
//! reference's CheckResult. The reference writes it as
//! json.dumps(result, sort_keys=True, separators=(',', ':'), ensure_ascii=True);
//! write produces the same bytes.

const std = @import("std");
const Allocator = std.mem.Allocator;
const Writer = std.Io.Writer;

const facts = @import("facts.zig");
const value_ = @import("domain/value.zig");
const Tables = value_.Tables;
const LocationId = value_.LocationId;
const RegionId = value_.RegionId;
const PathId = value_.PathId;
const pyjson = @import("pyjson.zig");

pub const Verdict = enum { accepted, rejected, unproven };

pub const Rule = enum { R1, R2, R3, R4 };

pub const Violation = struct {
    rule: Rule,
    borrow: LocationId,
    invalidated: LocationId,
    use: LocationId,

    /// Python's order of (rule, borrow, invalidated, use) tuples.
    pub fn order(tables: *const Tables, a: Violation, b: Violation) std.math.Order {
        const rule = std.mem.order(u8, @tagName(a.rule), @tagName(b.rule));
        if (rule != .eq) return rule;
        const borrow = tables.locationOrder(a.borrow, b.borrow);
        if (borrow != .eq) return borrow;
        const invalidated = tables.locationOrder(a.invalidated, b.invalidated);
        if (invalidated != .eq) return invalidated;
        return tables.locationOrder(a.use, b.use);
    }

    pub fn writeJson(v: Violation, tables: *const Tables, w: *Writer) Writer.Error!void {
        try w.writeByte('[');
        try pyjson.writeString(w, @tagName(v.rule));
        try w.writeByte(',');
        try tables.writeLocationJson(w, v.borrow);
        try w.writeByte(',');
        try tables.writeLocationJson(w, v.invalidated);
        try w.writeByte(',');
        try tables.writeLocationJson(w, v.use);
        try w.writeByte(']');
    }
};

pub const RequirementKind = enum {
    live,
    @"pointer-content",
};

/// The reference's (kind, region, path, ()) requirement tuple.
pub const Requirement = struct {
    kind: RequirementKind,
    region: RegionId,
    path: PathId,

    /// The reference's repr() of the tuple, which orders requirements. Region
    /// names of parameters hold no character that repr() escapes.
    pub fn writeRepr(r: Requirement, tables: *const Tables, w: *Writer) Writer.Error!void {
        try w.print("('{s}', '", .{@tagName(r.kind)});
        try tables.renderRegion(w, r.region);
        try w.writeAll("', ");
        try tables.writePathRepr(w, r.path);
        try w.writeAll(", ())");
    }

    pub fn writeJson(r: Requirement, tables: *const Tables, w: *Writer) Writer.Error!void {
        try w.writeByte('[');
        try pyjson.writeString(w, @tagName(r.kind));
        try w.writeByte(',');
        try tables.writeRegionJson(w, r.region);
        try w.writeByte(',');
        try tables.writePathJson(w, r.path);
        try w.writeAll(",[]]");
    }
};

pub const Result = struct {
    callees: []const facts.DigestId = &.{},


    function: value_.FunctionIndex,
    verdict: Verdict,
    /// Sorted by Violation.order.
    violations: []const Violation,
    /// Sorted by bytes.
    unproven: []const []const u8,
    /// Sorted by Requirement.writeRepr text.
    requirements: []const Requirement,
    alternatives: usize,
    /// Sorted by bytes.
    merges: []const []const u8,
    visits: u64,
    iterations: u64,
    /// Whether the root was interpreted: it visited an instruction or entered a block.
    interpreted: bool,

    fn writeInstances(r: Result, tables: *const Tables, w: *Writer, root: ?[]const u8) Writer.Error!void {
        var pending = root;
        var comma = false;
        for (r.callees) |id| {
            const name = std.fmt.bytesToHex(tables.f.digest(id).*, .lower);
            if (pending) |first| {
                if (std.mem.lessThan(u8, first, &name)) {
                    if (comma) try w.writeByte(',');
                    try pyjson.writeString(w, first);
                    pending = null;
                    comma = true;
                }
            }
            if (comma) try w.writeByte(',');
            try pyjson.writeString(w, &name);
            comma = true;
        }
        if (pending) |last| {
            if (comma) try w.writeByte(',');
            try pyjson.writeString(w, last);
        }
    }

    pub fn writeJson(r: Result, tables: *const Tables, w: *Writer) Writer.Error!void {
        var buffer: facts.FunctionNameBuffer = undefined;
        const name = tables.functionName(r.function, &buffer);
        try w.print("{{\"alternatives\":{d},\"contract_instances\":[],\"contracts\":[],\"discharged\":[", .{r.alternatives});
        try r.writeInstances(tables, w, null);
        try w.writeAll("],\"function\":");
        try pyjson.writeString(w, name);
        try w.print(",\"interpreted_instance_count\":{d},\"interpreted_instances\":[", .{r.callees.len + @intFromBool(r.interpreted)});
        if (r.interpreted) try r.writeInstances(tables, w, name);
        try w.print("],\"iterations\":{d},\"merges\":[", .{r.iterations});
        for (r.merges, 0..) |site, index| {
            if (index != 0) try w.writeByte(',');
            try pyjson.writeString(w, site);
        }
        try w.writeAll("],\"missing\":[],\"reached_instances\":[");
        try r.writeInstances(tables, w, name);
        try w.writeAll("],\"requirements\":[");
        for (r.requirements, 0..) |requirement, index| {
            if (index != 0) try w.writeByte(',');
            try requirement.writeJson(tables, w);
        }
        try w.writeAll("],\"trusted_instance_count\":0,\"trusted_only_instance_count\":0,\"trusted_only_instances\":[],\"unproven\":[");
        for (r.unproven, 0..) |reason, index| {
            if (index != 0) try w.writeByte(',');
            try pyjson.writeString(w, reason);
        }
        try w.writeAll("],\"unresolved\":[],\"verdict\":");
        try pyjson.writeString(w, @tagName(r.verdict));
        try w.writeAll(",\"violations\":[");
        for (r.violations, 0..) |violation, index| {
            if (index != 0) try w.writeByte(',');
            try violation.writeJson(tables, w);
        }
        try w.print("],\"visits\":{d}}}", .{r.visits});
    }
};
