//! Operand evaluation: the reference's Checker.value() over structured
//! operands, and instruction_location().

const std = @import("std");
const Allocator = std.mem.Allocator;

const facts = @import("../facts.zig");
const pyjson = @import("../pyjson.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const State = @import("../domain/state.zig").State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;

/// An instruction operand, or the type operand the reference prepends to
/// instructions that need one; its type may be absent.
pub const Operand = union(enum) {
    real: facts.Operand,
    type_prefix: ?facts.StringId,
};

pub const Operands = struct {
    prefix: ?Operand = null,
    real: []const facts.Operand,

    pub fn len(o: Operands) usize {
        return o.real.len + @intFromBool(o.prefix != null);
    }

    pub fn at(o: Operands, index: usize) Operand {
        if (o.prefix) |prefix| {
            if (index == 0) return prefix;
            return .{ .real = o.real[index - 1] };
        }
        return .{ .real = o.real[index] };
    }
};

/// The reference's operand_type.
pub fn typeName(f: *const facts.Facts, operand: Operand) []const u8 {
    return switch (operand) {
        .type_prefix => |name| if (name) |n| f.string(n) else "",
        .real => |real| switch (real.value) {
            .type => |name| f.string(name),
            else => if (real.type_name) |n| f.string(n) else "",
        },
    };
}

pub fn get(c: *Checker, state: *State, operands: Operands, index: usize) Error!*const Value {
    if (index >= operands.len()) return &Value.poisoned;
    return evaluate(c, state, operands.at(index));
}

pub fn evaluate(c: *Checker, state: *State, operand: Operand) Error!*const Value {
    const real = switch (operand) {
        .type_prefix => return &Value.poisoned,
        .real => |real| real,
    };
    return evaluateReal(c, state, real);
}

fn evaluateReal(c: *Checker, state: *State, operand: facts.Operand) Error!*const Value {
    const f = c.tables.f;
    const arena = c.arena;
    switch (operand.value) {
        .ref => |number| {
            const ref = @import("Body.zig").narrow(number).?;
            const bound = state.env.get(ref) orelse {
                try c.unknown("unresolved-ssa-reference");
                return &Value.poisoned;
            };
            switch (bound.constant) {
                .named_union_tag => |tag| {
                    var copy = bound.*;
                    copy.constant = if (tag.number) |tag_number| .{ .integer = tag_number } else .none;
                    return value_.make(arena, copy);
                },
                else => return bound,
            }
        },
        .aggregate => |range| {
            const fields = try arena.alloc(*const Value, range.len);
            for (fields, f.operands[range.start..range.end()]) |*slot, item| slot.* = try evaluateReal(c, state, item);
            return value_.aggregate(arena, fields);
        },
        .function_table => |table| {
            const constant: value_.Constant = .{ .function_table = .{ .canonical = try functionTableText(c, table), .pointer_type = table.pointer_type } };
            const declaration = table.declaration orelse return value_.make(arena, .{ .constant = constant });
            const region = try c.tables.region(.{ .global_decl = declaration });
            try state.kind.put(arena, region, .@"const");
            const tokens = try arena.alloc(value_.Token, 1);
            tokens[0] = .{ .region = region, .path = .empty, .borrow = state.loc, .identity = null };
            return value_.make(arena, .{ .tokens = tokens, .constant = constant });
        },
        .@"error" => |name| return value_.make(arena, .{ .constant = .{ .error_name = name } }),
        .error_union_error => |name| return value_.make(arena, .{ .exit_kind = .@"error", .constant = .{ .error_name = name } }),
        .error_union_payload => |payload| {
            var inner = (try evaluateReal(c, state, f.operand(payload))).*;
            inner.exit_kind = .success;
            return value_.make(arena, inner);
        },
        .undefined => return &Value.undefined_value,
        .void_variant => return value_.make(arena, .{}),
        .byte_slice => |len| {
            const region = try c.tables.region(.literal_bytes);
            try state.kind.put(arena, region, .@"const");
            try state.byte_regions.put(arena, region, {});
            const tokens = try arena.alloc(value_.Token, 1);
            tokens[0] = .{ .region = region, .path = .empty, .borrow = state.loc, .identity = null };
            return value_.make(arena, .{
                .tokens = tokens,
                .length = if (len == 0) .zero else .{ .count = len },
                .array = .{ .count = len, .element = try c.tables.intern("u8"), .kind = .literal },
            });
        },
        .empty_mutable_slice => return value_.make(arena, .{ .length = .zero }),
        .static_address => |declaration| {
            const region = try c.tables.region(.{ .global_decl = declaration });
            const entry = try state.kind.getOrPut(arena, region);
            if (!entry.found_existing) entry.value_ptr.* = .global;
            const tokens = try arena.alloc(value_.Token, 1);
            tokens[0] = .{ .region = region, .path = .empty, .borrow = state.loc, .identity = null };
            return value_.make(arena, .{ .tokens = tokens });
        },
        .unsupported, .optional, .float, .integer, .bytes, .@"union", .bitpack, .pointer, .slice => {
            try c.unknown("unsupported-structured-operand");
            return &Value.poisoned;
        },
        .constant => |constant| switch (constant) {
            .null => {
                const name = typeName(f, .{ .real = operand });
                if (std.mem.startsWith(u8, name, "?*") or std.mem.startsWith(u8, name, "?[*") or std.mem.startsWith(u8, name, "[*c]"))
                    return value_.make(arena, .{ .constant = .{ .null_pointer = operand.type_name.? } });
                if (std.mem.startsWith(u8, name, "?")) return value_.make(arena, .{ .constant = .{ .boolean = false } });
                return value_.make(arena, .{});
            },
            .bool => |b| return value_.make(arena, .{ .constant = .{ .boolean = b } }),
            .integer => |n| return value_.make(arena, .{ .constant = .{ .integer = .fromFacts(f, n) } }),
            .string => |s| return value_.make(arena, .{ .constant = .{ .string = s } }),
        },
        .type, .function, .external => return &Value.poisoned,
    }
}

/// The canonical constant form of a function table, interned.
fn functionTableText(c: *Checker, table: facts.FunctionTable) Error!value_.TextId {
    const f = c.tables.f;
    var out: std.Io.Writer.Allocating = .init(c.arena);
    const w = &out.writer;
    write: {
        w.writeAll("[\"FunctionTable\",") catch break :write;
        pyjson.writeString(w, f.string(table.pointer_type)) catch break :write;
        w.writeAll(",[") catch break :write;
        for (f.function_pointers[table.fields.start..table.fields.end()], 0..) |field, index| {
            if (index != 0) w.writeByte(',') catch break :write;
            w.print("[\"{s}\",", .{&std.fmt.bytesToHex(f.digest(field.target).*, .lower)}) catch break :write;
            pyjson.writeString(w, f.string(field.pointer_type)) catch break :write;
            w.writeByte(']') catch break :write;
        }
        w.writeAll("],") catch break :write;
        pyjson.writeString(w, if (table.declaration) |declaration| f.string(declaration) else "") catch break :write;
        w.writeByte(']') catch break :write;
        return c.tables.intern(out.written());
    }
    return error.OutOfMemory;
}

/// The reference's instruction_location.
pub fn location(c: *Checker, source: ?facts.SourceId) Allocator.Error!value_.LocationId {
    const f = c.tables.f;
    const id = source orelse return .unknown;
    const s = f.source(id);
    var context: std.Io.Writer.Allocating = .init(c.arena);
    const w = &context.writer;
    var count: usize = 0;
    for (f.inline_calls[s.inline_calls.start..s.inline_calls.end()]) |site| {
        if (count != 0) w.writeAll(", ") catch return error.OutOfMemory;
        count += 1;
        w.writeAll("inline at ") catch return error.OutOfMemory;
        w.writeAll(f.string(site.file)) catch return error.OutOfMemory;
        w.writeByte(':') catch return error.OutOfMemory;
        writeInteger(w, f, site.start.line) catch return error.OutOfMemory;
        w.writeByte(':') catch return error.OutOfMemory;
        writeInteger(w, f, site.start.column) catch return error.OutOfMemory;
        if (site.end) |end| {
            w.writeByte('-') catch return error.OutOfMemory;
            writeInteger(w, f, end.line) catch return error.OutOfMemory;
            w.writeByte(':') catch return error.OutOfMemory;
            writeInteger(w, f, end.column) catch return error.OutOfMemory;
        }
    }
    if (s.cleanup) {
        if (count != 0) w.writeAll(", ") catch return error.OutOfMemory;
        count += 1;
        w.writeAll("cleanup") catch return error.OutOfMemory;
    }
    const shape: value_.Location.Shape = if (s.span.end) |end|
        .{ .span = .{ .file = s.span.file, .context = try c.tables.intern(context.written()), .end_line = end.line, .end_column = end.column } }
    else if (count != 0)
        .{ .context = .{ .file = s.span.file, .context = try c.tables.intern(context.written()) } }
    else
        .{ .file = s.span.file };
    return c.tables.location(.{ .line = s.span.start.line, .column = s.span.start.column, .shape = shape });
}

fn writeInteger(w: *std.Io.Writer, f: *const facts.Facts, n: facts.Integer) std.Io.Writer.Error!void {
    switch (n) {
        .small => |x| try w.print("{d}", .{x}),
        .big => |text| try w.writeAll(f.string(text)),
    }
}
