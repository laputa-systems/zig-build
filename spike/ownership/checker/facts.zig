//! The facts IR: what the ownership checker reads about one compilation.
//! Both entries produce it: `facts/jsonl.zig` from an export file, and an
//! in-compiler adapter from AIR. It holds no JSON types.
//!
//! Every slice and string is owned by `Facts` and freed by `Facts.deinit`.
//! Identifiers (`StringId`, `DigestId`, ...) index tables of one `Facts`;
//! their numeric values carry no order. Compare the underlying bytes wherever
//! order matters.

const std = @import("std");
const Allocator = std.mem.Allocator;

pub const AirTag = @import("facts/tags.zig").AirTag;

pub const Sha256 = [32]u8;

pub const StringId = enum(u32) { _ };
pub const DigestId = enum(u32) { _ };
pub const OperandId = enum(u32) { _ };
pub const SourceId = enum(u32) { _ };

pub const Range = struct {
    start: u32,
    len: u32,

    pub const empty: Range = .{ .start = 0, .len = 0 };

    pub fn end(range: Range) u32 {
        return range.start + range.len;
    }
};

/// An integer of any size, as the export may carry. `small` holds every value
/// that fits in an i64; `big` holds the canonical decimal text (optional
/// `-`, no leading zeros) of every other value, so equal integers have equal
/// representations.
pub const Integer = union(enum) {
    small: i64,
    big: StringId,
};

pub const Tag = union(enum) {
    air: AirTag,
    /// A tag name that is not in `AirTag`; never the name of an `AirTag`.
    other: StringId,
};

pub const Function = struct {
    identity: Identity,
    declaration: StringId,
    source_file: StringId,
    source_digest: ?DigestId,
    /// Instructions of the top-level body; empty for an unsupported identity.
    body: Range,
};

pub const Identity = union(enum) {
    defined: Defined,
    /// The 1-based export line that declared the unsupported identity.
    unsupported_identity: u64,
};

pub const Defined = struct {
    id: DigestId,
    binding: ?DefinitionBinding,
};

pub const DefinitionBinding = struct {
    qualified_name: StringId,
    signature: StringId,
    declaration_sha256: DigestId,
};

pub const Instruction = struct {
    number: Integer,
    tag: Tag,
    /// Indexes `Facts.operands`.
    operands: Range,
    /// Indexes `Facts.bodies`; each body indexes `Facts.instructions`.
    arms: Range,
    source: ?SourceId,
    result_type: ?StringId,
    origin: ?Origin,
    detail: Detail,
};

pub const Origin = enum { error_trace_bookkeeping };

/// The one tag-specific field an instruction carries, if any.
pub const Detail = union(enum) {
    none,
    /// Indexes `Facts.switch_cases`; each case indexes `Facts.switch_intervals`.
    switch_cases: Range,
    integer_cast: IntegerCast,
    field_origin: FieldOrigin,
    parameter_index: u32,
    payload_fields: u32,
    vector_operation: VectorOperation,
    alignment_bytes: u64,
    atomic_order: CompareExchangeOrder,
    union_field: UnionField,
    union_member: i65,
};

pub const IntegerCast = struct {
    bits: u16,
    signed: bool,
};

pub const FieldOrigin = struct {
    container: DigestId,
    index: u32,
};

pub const AtomicOrder = enum { monotonic, acquire, release, acq_rel, seq_cst };

pub const CompareExchangeOrder = struct {
    success: AtomicOrder,
    failure: AtomicOrder,
};

pub const VectorOperation = enum { eq, neq, lt, lte, gt, gte, And, Or, Xor, Min, Max, Add, Mul };

pub const UnionField = struct {
    index: u32,
    payload_type: StringId,
};

pub const Interval = struct {
    low: Integer,
    high: Integer,
};

pub const Operand = struct {
    value: Value,
    type_name: ?StringId,

    /// The reference's UNINTERPRETED_OPERAND_KINDS: operands the checker has
    /// no rule for, whose instruction is unproven.
    pub fn uninterpreted(operand: Operand) bool {
        return switch (operand.value) {
            .unsupported, .optional, .float, .integer, .bytes, .@"union", .bitpack, .pointer, .slice => true,
            else => false,
        };
    }

    pub const Value = union(enum) {
        ref: Integer,
        type: StringId,
        constant: Constant,
        function: DigestId,
        unsupported: StringId,
        external: ExternalFunction,
        function_table: FunctionTable,
        /// Indexes `Facts.operands`.
        aggregate: Range,
        undefined,
        static_address: StringId,
        @"error": StringId,
        error_union_error: StringId,
        error_union_payload: OperandId,
        void_variant: OperandId,
        byte_slice: u64,
        empty_mutable_slice,
        /// Version 18 constants the checker does not interpret.
        optional: OperandId,
        float: StringId,
        integer: StringId,
        bytes: u64,
        /// The tag operand, when the export names one, then the payload.
        @"union": Range,
        bitpack: OperandId,
        /// Indexes `Facts.constant_pointers`.
        pointer: u32,
        /// The pointer operand, then the length operand.
        slice: Range,
    };
};

pub const ConstantPointer = struct {
    base: Base,
    target: Target,
    index: ?u64,
    offset: u64,

    pub const Base = enum { declaration, anonymous, comptime_field, integer, error_union_payload, optional_payload, field, element };

    pub const Target = union(enum) {
        none,
        declaration: StringId,
        operand: OperandId,
    };
};

pub const Constant = union(enum) {
    null,
    bool: bool,
    integer: Integer,
    string: StringId,
};

pub const ExternalFunction = struct {
    symbol: StringId,
    library: ?StringId,
    signature: StringId,
    declaration_sha256: DigestId,
};

pub const FunctionTable = struct {
    pointer_type: StringId,
    /// Indexes `Facts.function_pointers`.
    fields: Range,
    declaration: ?StringId,
};

pub const FunctionPointer = struct {
    target: DigestId,
    pointer_type: StringId,
};

pub const Position = struct {
    line: Integer,
    column: Integer,
};

pub const SourceSpan = struct {
    file: StringId,
    start: Position,
    end: ?Position,
};

pub const SourceLocation = struct {
    span: SourceSpan,
    /// Indexes `Facts.inline_calls`.
    inline_calls: Range,
    cleanup: bool,
};

pub const Facts = struct {
    gpa: Allocator,
    /// Owns `strings` and their bytes.
    arena: std.heap.ArenaAllocator,
    /// SHA-256 of the export bytes.
    export_sha256: Sha256,
    /// The header's target triple; the target of every defined function.
    target: StringId,
    strings: []const []const u8,
    digests: []const Sha256,
    /// Sorted by `functionName` bytes.
    functions: []const Function,
    bodies: []const Range,
    instructions: std.MultiArrayList(Instruction).Slice,
    operands: []const Operand,
    function_pointers: []const FunctionPointer,
    constant_pointers: []const ConstantPointer,
    sources: []const SourceLocation,
    inline_calls: []const SourceSpan,
    switch_cases: []const Range,
    switch_intervals: []const Interval,

    pub fn deinit(facts: *Facts) void {
        const gpa = facts.gpa;
        gpa.free(facts.digests);
        gpa.free(facts.functions);
        gpa.free(facts.bodies);
        facts.instructions.deinit(gpa);
        gpa.free(facts.operands);
        gpa.free(facts.function_pointers);
        gpa.free(facts.constant_pointers);
        gpa.free(facts.sources);
        gpa.free(facts.inline_calls);
        gpa.free(facts.switch_cases);
        gpa.free(facts.switch_intervals);
        facts.arena.deinit();
        facts.* = undefined;
    }

    pub fn string(facts: *const Facts, id: StringId) []const u8 {
        return facts.strings[@intFromEnum(id)];
    }

    pub fn digest(facts: *const Facts, id: DigestId) *const Sha256 {
        return &facts.digests[@intFromEnum(id)];
    }

    pub fn operand(facts: *const Facts, id: OperandId) Operand {
        return facts.operands[@intFromEnum(id)];
    }

    pub fn source(facts: *const Facts, id: SourceId) SourceLocation {
        return facts.sources[@intFromEnum(id)];
    }

    pub fn tagName(facts: *const Facts, tag: Tag) []const u8 {
        return switch (tag) {
            .air => |air| @tagName(air),
            .other => |name| facts.string(name),
        };
    }

    pub fn functionName(facts: *const Facts, function: Function, buffer: *FunctionNameBuffer) []const u8 {
        return identityName(function.identity, facts.digests, buffer);
    }
};

pub const FunctionNameBuffer = [64]u8;

/// The function's name in the reference reader: the lowercase hex id of a
/// defined function, or `unsupported:LINE`. `digests` resolves `DigestId`s.
/// Borrows `buffer`.
pub fn identityName(identity: Identity, digests: []const Sha256, buffer: *FunctionNameBuffer) []const u8 {
    return switch (identity) {
        .defined => |defined| {
            buffer.* = std.fmt.bytesToHex(digests[@intFromEnum(defined.id)], .lower);
            return buffer;
        },
        .unsupported_identity => |line| std.fmt.bufPrint(buffer, "unsupported:{d}", .{line}) catch unreachable,
    };
}
