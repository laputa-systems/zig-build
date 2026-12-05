//! The canonical facts serialization: a byte stream that renders everything the
//! reference reader returns, in a fixed order, so two readers agree exactly
//! when their serializations are equal. `checker/parity/facts_digest.py` writes
//! the same bytes from the reference reader's Python objects.
//!
//! The stream is a header followed by one block per function, blocks in
//! ascending byte order of the function name:
//!
//!     export_sha256 "<hex>"
//!     functions# <count>
//!     function <name>
//!     entries# 1
//!     [0].name "<name>"
//!     ...
//!
//! Each line is `PATH VALUE` or `PATH# COUNT`. A path names a field of the
//! reference's dataclasses (`.field`) or a sequence item (`[index]`); fields
//! appear in dataclass declaration order and a sequence's count line precedes
//! its items. A value is `null`, `true`, `false`, a decimal integer, or a
//! string: `"`, then each WTF-8 byte (CPython: UTF-8 with `surrogatepass`)
//! literally if it is printable ASCII other than `"` and `\`, else as `\xHH`
//! with lowercase hex, then `"`. The facts digest is the SHA-256 of the whole
//! stream; a function digest is the SHA-256 of its block.

const std = @import("std");
const Allocator = std.mem.Allocator;
const Writer = std.Io.Writer;
const Sha256 = std.crypto.hash.sha2.Sha256;

const facts = @import("facts.zig");
const Facts = facts.Facts;

pub const Error = Writer.Error || Allocator.Error;

pub fn writeHeader(f: *const Facts, w: *Writer) Writer.Error!void {
    try w.writeAll("export_sha256 ");
    try writeString(w, &std.fmt.bytesToHex(f.export_sha256, .lower));
    try w.print("\nfunctions# {d}\n", .{f.functions.len});
}

/// Writes the whole stream.
pub fn write(gpa: Allocator, f: *const Facts, w: *Writer) Error!void {
    try writeHeader(f, w);
    for (f.functions) |function| try writeFunction(gpa, f, function, w);
}

/// Writes one function's block.
pub fn writeFunction(gpa: Allocator, f: *const Facts, function: facts.Function, w: *Writer) Error!void {
    var emitter: Emitter = .{ .gpa = gpa, .f = f, .w = w };
    defer emitter.path.deinit(gpa);
    try emitter.function(function);
}

pub fn digest(gpa: Allocator, f: *const Facts) Error!facts.Sha256 {
    var buffer: [4096]u8 = undefined;
    var hashing: Writer.Hashing(Sha256) = .init(&buffer);
    try write(gpa, f, &hashing.writer);
    try hashing.writer.flush();
    return hashing.hasher.finalResult();
}

pub fn functionDigest(gpa: Allocator, f: *const Facts, function: facts.Function) Error!facts.Sha256 {
    var buffer: [4096]u8 = undefined;
    var hashing: Writer.Hashing(Sha256) = .init(&buffer);
    try writeFunction(gpa, f, function, &hashing.writer);
    try hashing.writer.flush();
    return hashing.hasher.finalResult();
}

fn writeString(w: *Writer, bytes: []const u8) Writer.Error!void {
    try w.writeByte('"');
    var plain_start: usize = 0;
    for (bytes, 0..) |byte, position| {
        if (isPlain(byte)) continue;
        try w.writeAll(bytes[plain_start..position]);
        try w.print("\\x{x:0>2}", .{byte});
        plain_start = position + 1;
    }
    try w.writeAll(bytes[plain_start..]);
    try w.writeByte('"');
}

fn isPlain(byte: u8) bool {
    return byte >= 0x20 and byte <= 0x7e and byte != '"' and byte != '\\';
}

const Emitter = struct {
    gpa: Allocator,
    f: *const Facts,
    w: *Writer,
    path: std.ArrayList(u8) = .empty,

    fn push(e: *Emitter, comptime format: []const u8, args: anytype) Error!usize {
        const mark = e.path.items.len;
        try e.path.print(e.gpa, format, args);
        return mark;
    }

    fn pop(e: *Emitter, mark: usize) void {
        e.path.shrinkRetainingCapacity(mark);
    }

    fn field(e: *Emitter, comptime name: []const u8) Error!usize {
        const mark = e.path.items.len;
        try e.path.appendSlice(e.gpa, "." ++ name);
        return mark;
    }

    fn item(e: *Emitter, position: usize) Error!usize {
        return e.push("[{d}]", .{position});
    }

    fn begin(e: *Emitter) Writer.Error!void {
        try e.w.writeAll(e.path.items);
    }

    fn count(e: *Emitter, n: usize) Writer.Error!void {
        try e.begin();
        try e.w.print("# {d}\n", .{n});
    }

    fn nullValue(e: *Emitter) Writer.Error!void {
        try e.begin();
        try e.w.writeAll(" null\n");
    }

    fn boolean(e: *Emitter, value: bool) Writer.Error!void {
        try e.begin();
        try e.w.writeAll(if (value) " true\n" else " false\n");
    }

    fn unsigned(e: *Emitter, value: u64) Writer.Error!void {
        try e.begin();
        try e.w.print(" {d}\n", .{value});
    }

    fn signed(e: *Emitter, value: i65) Writer.Error!void {
        try e.begin();
        try e.w.print(" {d}\n", .{value});
    }

    fn integer(e: *Emitter, value: facts.Integer) Writer.Error!void {
        try e.begin();
        switch (value) {
            .small => |small| try e.w.print(" {d}\n", .{small}),
            .big => |big| try e.w.print(" {s}\n", .{e.f.string(big)}),
        }
    }

    fn integerText(e: *Emitter, value: facts.Integer) Writer.Error!void {
        try e.begin();
        switch (value) {
            .small => |small| try e.w.print(" \"{d}\"\n", .{small}),
            .big => |big| try e.w.print(" \"{s}\"\n", .{e.f.string(big)}),
        }
    }

    fn text(e: *Emitter, bytes: []const u8) Writer.Error!void {
        try e.begin();
        try e.w.writeByte(' ');
        try writeString(e.w, bytes);
        try e.w.writeByte('\n');
    }

    fn string(e: *Emitter, id: facts.StringId) Writer.Error!void {
        try e.text(e.f.string(id));
    }

    fn optionalString(e: *Emitter, id: ?facts.StringId) Writer.Error!void {
        if (id) |present| try e.string(present) else try e.nullValue();
    }

    fn digestText(e: *Emitter, id: facts.DigestId) Writer.Error!void {
        try e.text(&std.fmt.bytesToHex(e.f.digest(id).*, .lower));
    }

    fn function(e: *Emitter, function_facts: facts.Function) Error!void {
        var name_buffer: facts.FunctionNameBuffer = undefined;
        const name = e.f.functionName(function_facts, &name_buffer);
        try e.w.print("function {s}\nentries# 1\n", .{name});
        const entry = try e.item(0);
        defer e.pop(entry);

        var mark = try e.field("name");
        try e.text(name);
        e.pop(mark);
        mark = try e.field("lines");
        try e.count(0);
        e.pop(mark);
        mark = try e.field("_body");
        try e.body(function_facts.body);
        e.pop(mark);
        mark = try e.field("declaration");
        try e.string(function_facts.declaration);
        e.pop(mark);
        mark = try e.field("source_file");
        try e.string(function_facts.source_file);
        e.pop(mark);
        mark = try e.field("source_digest");
        if (function_facts.source_digest) |id| try e.digestText(id) else try e.nullValue();
        e.pop(mark);
        mark = try e.field("unsupported_identity");
        try e.boolean(function_facts.identity == .unsupported_identity);
        e.pop(mark);
        mark = try e.field("binding");
        const binding: ?facts.DefinitionBinding = switch (function_facts.identity) {
            .defined => |defined| defined.binding,
            .unsupported_identity => null,
        };
        if (binding) |present| {
            var inner = try e.field("qualified_name");
            try e.string(present.qualified_name);
            e.pop(inner);
            inner = try e.field("signature");
            try e.string(present.signature);
            e.pop(inner);
            inner = try e.field("declaration_sha256");
            try e.digestText(present.declaration_sha256);
            e.pop(inner);
        } else try e.nullValue();
        e.pop(mark);
        mark = try e.field("target");
        switch (function_facts.identity) {
            .defined => try e.string(e.f.target),
            .unsupported_identity => try e.nullValue(),
        }
        e.pop(mark);
    }

    fn body(e: *Emitter, range: facts.Range) Error!void {
        try e.count(range.len);
        for (0..range.len) |position| {
            const mark = try e.item(position);
            try e.instruction(range.start + position);
            e.pop(mark);
        }
    }

    fn instruction(e: *Emitter, slot: usize) Error!void {
        const inst = e.f.instructions.get(slot);
        var mark = try e.field("number");
        try e.integerText(inst.number);
        e.pop(mark);
        mark = try e.field("tag");
        try e.text(e.f.tagName(inst.tag));
        e.pop(mark);
        mark = try e.field("text");
        try e.text("");
        e.pop(mark);
        mark = try e.field("arms");
        try e.count(inst.arms.len);
        for (0..inst.arms.len) |position| {
            const arm = try e.item(position);
            try e.body(e.f.bodies[inst.arms.start + position]);
            e.pop(arm);
        }
        e.pop(mark);
        mark = try e.field("last_use");
        try e.boolean(false);
        e.pop(mark);
        mark = try e.field("operands");
        try e.operands(inst.operands);
        e.pop(mark);
        mark = try e.field("source");
        if (inst.source) |id| try e.location(e.f.source(id)) else try e.nullValue();
        e.pop(mark);
        mark = try e.field("result_type");
        try e.optionalString(inst.result_type);
        e.pop(mark);
        mark = try e.field("origin");
        if (inst.origin) |origin| try e.text(@tagName(origin)) else try e.nullValue();
        e.pop(mark);

        mark = try e.field("switch_cases");
        if (inst.detail == .switch_cases) try e.switchCases(inst.detail.switch_cases) else try e.nullValue();
        e.pop(mark);
        mark = try e.field("integer_cast");
        if (inst.detail == .integer_cast) {
            const cast = inst.detail.integer_cast;
            var inner = try e.field("bits");
            try e.unsigned(cast.bits);
            e.pop(inner);
            inner = try e.field("signed");
            try e.boolean(cast.signed);
            e.pop(inner);
        } else try e.nullValue();
        e.pop(mark);
        mark = try e.field("field_origin");
        if (inst.detail == .field_origin) {
            const origin = inst.detail.field_origin;
            var inner = try e.field("container");
            try e.digestText(origin.container);
            e.pop(inner);
            inner = try e.field("index");
            try e.unsigned(origin.index);
            e.pop(inner);
        } else try e.nullValue();
        e.pop(mark);
        mark = try e.field("parameter_index");
        if (inst.detail == .parameter_index) try e.unsigned(inst.detail.parameter_index) else try e.nullValue();
        e.pop(mark);
        mark = try e.field("payload_fields");
        if (inst.detail == .payload_fields) try e.unsigned(inst.detail.payload_fields) else try e.nullValue();
        e.pop(mark);
        mark = try e.field("vector_operation");
        if (inst.detail == .vector_operation) try e.text(@tagName(inst.detail.vector_operation)) else try e.nullValue();
        e.pop(mark);
        mark = try e.field("alignment_bytes");
        if (inst.detail == .alignment_bytes) try e.unsigned(inst.detail.alignment_bytes) else try e.nullValue();
        e.pop(mark);
        mark = try e.field("atomic_order");
        if (inst.detail == .atomic_order) {
            const order = inst.detail.atomic_order;
            var inner = try e.field("success");
            try e.text(@tagName(order.success));
            e.pop(inner);
            inner = try e.field("failure");
            try e.text(@tagName(order.failure));
            e.pop(inner);
        } else try e.nullValue();
        e.pop(mark);
        mark = try e.field("union_field");
        if (inst.detail == .union_field) {
            const union_field = inst.detail.union_field;
            var inner = try e.field("index");
            try e.unsigned(union_field.index);
            e.pop(inner);
            inner = try e.field("payload_type");
            try e.string(union_field.payload_type);
            e.pop(inner);
        } else try e.nullValue();
        e.pop(mark);
        mark = try e.field("union_member");
        if (inst.detail == .union_member) try e.signed(inst.detail.union_member) else try e.nullValue();
        e.pop(mark);
    }

    fn switchCases(e: *Emitter, range: facts.Range) Error!void {
        try e.count(range.len);
        for (e.f.switch_cases[range.start..range.end()], 0..) |case, case_position| {
            const case_mark = try e.item(case_position);
            try e.count(case.len);
            for (e.f.switch_intervals[case.start..case.end()], 0..) |interval, interval_position| {
                const interval_mark = try e.item(interval_position);
                try e.count(2);
                var bound = try e.item(0);
                try e.integer(interval.low);
                e.pop(bound);
                bound = try e.item(1);
                try e.integer(interval.high);
                e.pop(bound);
                e.pop(interval_mark);
            }
            e.pop(case_mark);
        }
    }

    fn location(e: *Emitter, source: facts.SourceLocation) Error!void {
        try e.span(source.span);
        var mark = try e.field("inline_calls");
        try e.count(source.inline_calls.len);
        for (e.f.inline_calls[source.inline_calls.start..source.inline_calls.end()], 0..) |site, position| {
            const site_mark = try e.item(position);
            try e.span(site);
            e.pop(site_mark);
        }
        e.pop(mark);
        mark = try e.field("cleanup");
        try e.boolean(source.cleanup);
        e.pop(mark);
    }

    fn span(e: *Emitter, source_span: facts.SourceSpan) Error!void {
        var mark = try e.field("file");
        try e.string(source_span.file);
        e.pop(mark);
        mark = try e.field("line");
        try e.integer(source_span.start.line);
        e.pop(mark);
        mark = try e.field("column");
        try e.integer(source_span.start.column);
        e.pop(mark);
        mark = try e.field("end_line");
        if (source_span.end) |end| try e.integer(end.line) else try e.nullValue();
        e.pop(mark);
        mark = try e.field("end_column");
        if (source_span.end) |end| try e.integer(end.column) else try e.nullValue();
        e.pop(mark);
    }

    fn operands(e: *Emitter, range: facts.Range) Error!void {
        try e.count(range.len);
        for (0..range.len) |position| {
            const mark = try e.item(position);
            try e.operand(e.f.operands[range.start + position]);
            e.pop(mark);
        }
    }

    fn operand(e: *Emitter, op: facts.Operand) Error!void {
        var mark = try e.field("kind");
        try e.text(@tagName(op.value));
        e.pop(mark);
        mark = try e.field("value");
        switch (op.value) {
            .ref => |number| try e.integerText(number),
            .type, .unsupported, .static_address, .@"error", .error_union_error => |id| try e.string(id),
            .function => |id| try e.digestText(id),
            .constant => |constant| switch (constant) {
                .null => try e.nullValue(),
                .bool => |flag| try e.boolean(flag),
                .integer => |value| try e.integer(value),
                .string => |id| try e.string(id),
            },
            .external => |external| {
                var inner = try e.field("symbol");
                try e.string(external.symbol);
                e.pop(inner);
                inner = try e.field("library");
                try e.optionalString(external.library);
                e.pop(inner);
                inner = try e.field("signature");
                try e.string(external.signature);
                e.pop(inner);
                inner = try e.field("declaration_sha256");
                try e.digestText(external.declaration_sha256);
                e.pop(inner);
            },
            .function_table => |table| {
                var inner = try e.field("pointer_type");
                try e.string(table.pointer_type);
                e.pop(inner);
                inner = try e.field("fields");
                try e.count(table.fields.len);
                for (e.f.function_pointers[table.fields.start..table.fields.end()], 0..) |pointer, position| {
                    const pointer_mark = try e.item(position);
                    var pointer_field = try e.field("target");
                    try e.digestText(pointer.target);
                    e.pop(pointer_field);
                    pointer_field = try e.field("pointer_type");
                    try e.string(pointer.pointer_type);
                    e.pop(pointer_field);
                    e.pop(pointer_mark);
                }
                e.pop(inner);
                inner = try e.field("declaration");
                if (table.declaration) |id| try e.string(id) else try e.text("");
                e.pop(inner);
            },
            .aggregate => |items| try e.operands(items),
            .void_variant, .error_union_payload => |child| try e.operands(.{ .start = @intFromEnum(child), .len = 1 }),
            .undefined, .empty_mutable_slice => try e.nullValue(),
            .byte_slice, .bytes => |length| try e.unsigned(length),
            .float, .integer => |id| try e.string(id),
            .optional, .bitpack => |child| try e.operands(.{ .start = @intFromEnum(child), .len = 1 }),
            .@"union", .slice => |items| try e.operands(items),
            .pointer => |index| {
                const pointer = e.f.constant_pointers[index];
                var inner = try e.field("base");
                try e.text(@tagName(pointer.base));
                e.pop(inner);
                inner = try e.field("target");
                switch (pointer.target) {
                    .none => try e.nullValue(),
                    .declaration => |id| try e.string(id),
                    .operand => |child| try e.operand(e.f.operand(child)),
                }
                e.pop(inner);
                inner = try e.field("index");
                if (pointer.index) |position| try e.unsigned(position) else try e.nullValue();
                e.pop(inner);
                inner = try e.field("offset");
                try e.unsigned(pointer.offset);
                e.pop(inner);
            },
        }
        e.pop(mark);
        mark = try e.field("type_name");
        try e.optionalString(op.type_name);
        e.pop(mark);
    }
};
