//! The result of checking one root, with the keys and canonical JSON of the
//! reference's CheckResult. The reference writes it as
//! json.dumps(result, sort_keys=True, separators=(',', ':'), ensure_ascii=True);
//! write produces the same bytes. The missing key, which only a function
//! without a declaration fills, is present and empty.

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

/// The reference's (function, location, callee) record of a call it could
/// not resolve to one exported body.
pub const Unresolved = struct {
    function: value_.FunctionIndex,
    loc: LocationId,
    /// The external symbol, the callee's name or "<indirect>".
    callee: []const u8,

    /// Python's order of the tuples.
    pub fn order(tables: *const Tables, a: Unresolved, b: Unresolved) std.math.Order {
        var x: facts.FunctionNameBuffer = undefined;
        var y: facts.FunctionNameBuffer = undefined;
        const name = std.mem.order(u8, tables.functionName(a.function, &x), tables.functionName(b.function, &y));
        if (name != .eq) return name;
        const loc = tables.locationOrder(a.loc, b.loc);
        if (loc != .eq) return loc;
        return std.mem.order(u8, a.callee, b.callee);
    }
};

pub const Result = struct {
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
    /// Each sorted by name.
    reached: []const value_.FunctionIndex,
    /// The functions whose bodies visited an instruction or entered a block.
    interpreted: []const value_.FunctionIndex,
    discharged: []const value_.FunctionIndex,
    /// The declarations of the callees whose contract applied, sorted by bytes.
    contracts: []const []const u8,
    /// Sorted by name.
    contract_instances: []const value_.FunctionIndex,
    /// Sorted by Unresolved.order.
    unresolved: []const Unresolved,

    fn writeNames(tables: *const Tables, w: *Writer, functions: []const value_.FunctionIndex) Writer.Error!void {
        var buffer: facts.FunctionNameBuffer = undefined;
        try w.writeByte('[');
        for (functions, 0..) |function, index| {
            if (index != 0) try w.writeByte(',');
            try pyjson.writeString(w, tables.functionName(function, &buffer));
        }
        try w.writeByte(']');
    }

    pub fn writeJson(r: Result, tables: *const Tables, w: *Writer) Writer.Error!void {
        var buffer: facts.FunctionNameBuffer = undefined;
        const name = tables.functionName(r.function, &buffer);
        try w.print("{{\"alternatives\":{d},\"contract_instances\":", .{r.alternatives});
        try writeNames(tables, w, r.contract_instances);
        try w.writeAll(",\"contracts\":[");
        for (r.contracts, 0..) |identity, index| {
            if (index != 0) try w.writeByte(',');
            try pyjson.writeString(w, identity);
        }
        try w.writeAll("],\"discharged\":");
        try writeNames(tables, w, r.discharged);
        try w.writeAll(",\"function\":");
        try pyjson.writeString(w, name);
        try w.print(",\"interpreted_instance_count\":{d},\"interpreted_instances\":", .{r.interpreted.len});
        try writeNames(tables, w, r.interpreted);
        try w.print(",\"iterations\":{d},\"merges\":[", .{r.iterations});
        for (r.merges, 0..) |site, index| {
            if (index != 0) try w.writeByte(',');
            try pyjson.writeString(w, site);
        }
        try w.writeAll("],\"missing\":[],\"reached_instances\":");
        try writeNames(tables, w, r.reached);
        try w.writeAll(",\"requirements\":[");
        for (r.requirements, 0..) |requirement, index| {
            if (index != 0) try w.writeByte(',');
            try requirement.writeJson(tables, w);
        }
        var trusted_only: usize = 0;
        for (r.contract_instances) |function| {
            if (std.mem.indexOfScalar(value_.FunctionIndex, r.interpreted, function) == null) trusted_only += 1;
        }
        try w.print("],\"trusted_instance_count\":{d},\"trusted_only_instance_count\":{d},\"trusted_only_instances\":[", .{ r.contract_instances.len, trusted_only });
        var first = true;
        for (r.contract_instances) |function| {
            if (std.mem.indexOfScalar(value_.FunctionIndex, r.interpreted, function) != null) continue;
            if (!first) try w.writeByte(',');
            first = false;
            try pyjson.writeString(w, tables.functionName(function, &buffer));
        }
        try w.writeAll("],\"unproven\":[");
        for (r.unproven, 0..) |reason, index| {
            if (index != 0) try w.writeByte(',');
            try pyjson.writeString(w, reason);
        }
        try w.writeAll("],\"unresolved\":[");
        for (r.unresolved, 0..) |record, index| {
            if (index != 0) try w.writeByte(',');
            try w.writeByte('[');
            try pyjson.writeString(w, tables.functionName(record.function, &buffer));
            try w.writeByte(',');
            try tables.writeLocationJson(w, record.loc);
            try w.writeByte(',');
            try pyjson.writeString(w, record.callee);
            try w.writeByte(']');
        }
        try w.writeAll("],\"verdict\":");
        try pyjson.writeString(w, @tagName(r.verdict));
        try w.writeAll(",\"violations\":[");
        for (r.violations, 0..) |violation, index| {
            if (index != 0) try w.writeByte(',');
            try violation.writeJson(tables, w);
        }
        try w.print("],\"visits\":{d}}}", .{r.visits});
    }
};
