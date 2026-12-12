//! The lane map: every AIR tag belongs to one family of the transfer
//! function, and a family is either ported or ends the root with the reason
//! port-missing:FAMILY. The parity harness reads this table through the
//! families command, so it is the only list of what is ported.

const std = @import("std");
const AirTag = @import("../facts/tags.zig").AirTag;

pub const Family = enum {
    bookkeeping,
    memory,
    control,
    branches,
    loops,
    calls,
    errors,
    optionals,
    casts,
    scalars,
    fields,
    slices,
    vectors,
    memops,
    atomics,
    unions,
    unsupported,
    /// Tags the export carries that are not AIR tags of the pinned compiler.
    @"other-tags",
    /// Merging more than the alternative bound of states at a join.
    joins,
    /// The ParameterReturn and OrderedEffects shortcuts of function().
    summaries,
    /// Loads of function pointers that may resolve through a table.
    dispatch,
    /// Loads that may produce an EmptySlicePointer.
    @"empty-slices",
    /// Function table operands.
    @"function-tables",
    /// Region collection beyond REGION_LIMIT regions.
    @"region-limit",
    /// State fields that only library effect interpreters populate.
    @"library-state",
    /// Integers the reference holds that do not fit the facts integer form.
    integers,
    /// Calls that return a mem.Allocator, calls a contract binds with an
    /// allocator or arena effect, and loops whose teardown analysis reads a
    /// call a free contract binds.
    allocators,
    /// Calls a key-table contract binds.
    @"key-tables",
    /// Calls an sqlite contract binds.
    sqlite,
    /// Calls a list or intern-pool contract binds.
    lists,
    /// Calls that would enter a body below Checker.call_depth active
    /// functions.
    @"call-depth",

    pub fn ported(family: Family) bool {
        return switch (family) {
            .bookkeeping, .memory, .control, .casts, .fields, .scalars, .slices, .optionals, .unions, .errors, .branches, .joins, .loops, .memops, .vectors, .atomics, .@"function-tables", .calls => true,
            else => false,
        };
    }
};

pub fn ofTag(tag: AirTag) Family {
    return switch (tag) {
        .arg, .dbg_stmt, .dbg_var_ptr, .dbg_var_val, .dbg_arg_inline, .dbg_empty_stmt, .save_err_return_trace_index, .set_err_return_trace, .err_return_trace => .bookkeeping,
        .alloc, .ret_ptr, .store, .store_safe, .load => .memory,
        .block, .dbg_inline_block, .br, .ret, .ret_safe, .ret_load, .unreach, .trap => .control,
        .cond_br, .switch_br => .branches,
        .loop, .loop_switch_br, .repeat => .loops,
        .call, .call_always_tail, .call_never_inline, .call_never_tail => .calls,
        .@"try", .try_cold, .try_ptr, .wrap_errunion_err, .wrap_errunion_payload, .unwrap_errunion_err, .unwrap_errunion_err_ptr, .unwrap_errunion_payload, .unwrap_errunion_payload_ptr, .is_non_err, .is_non_err_ptr, .errunion_payload_ptr_set, .error_cast, .int_from_error, .error_from_int, .error_name, .error_set_has_value, .cmp_lte_errors_len => .errors,
        .wrap_optional, .optional_payload, .optional_payload_ptr, .optional_payload_ptr_set, .is_null, .is_non_null, .is_non_null_ptr => .optionals,
        .int_cast, .int_cast_safe, .trunc, .bit_cast, .bit_cast_safe, .ptr_cast, .int_from_ptr => .casts,
        .abs, .add, .add_safe, .add_sat, .add_wrap, .sub, .sub_safe, .sub_sat, .sub_wrap, .mul, .mul_safe, .mul_wrap, .div_exact, .div_floor, .div_trunc, .rem, .mod, .min, .max, .bit_and, .bit_or, .xor, .not, .shl, .shl_sat, .shr, .clz, .ctz, .byte_swap, .bit_reverse, .cmp_eq, .cmp_neq, .cmp_lt, .cmp_lte, .cmp_gt, .cmp_gte, .ret_addr, .add_with_overflow, .sub_with_overflow, .mul_with_overflow, .shl_with_overflow => .scalars,
        .struct_field_ptr, .struct_field_ptr_index_0, .struct_field_ptr_index_1, .struct_field_ptr_index_2, .struct_field_ptr_index_3, .agg_field_val, .aggregate_init, .field_parent_ptr => .fields,
        .slice, .slice_ptr, .slice_len, .slice_elem_ptr, .slice_elem_val, .ptr_slice_len_ptr, .ptr_slice_ptr_ptr, .array_to_slice, .ptr_add, .ptr_sub, .ptr_elem_ptr, .array_elem_val => .slices,
        .cmp_vector, .select, .reduce, .array_to_vector, .splat, .shuffle_one => .vectors,
        .memset, .memset_safe, .memcpy, .memmove => .memops,
        .atomic_load, .atomic_rmw, .atomic_store_monotonic, .atomic_store_release, .atomic_store_unordered, .cmpxchg_strong, .cmpxchg_weak => .atomics,
        .set_union_tag, .get_union_tag, .union_init, .is_named_enum_value, .tag_name => .unions,
        .assembly, .ptr_from_int, .runtime_nav_ptr => .unsupported,
    };
}

/// The table as JSON: {"ported": [FAMILY...], "tags": {TAG: FAMILY...}}.
pub fn writeJson(w: *std.Io.Writer) std.Io.Writer.Error!void {
    try w.writeAll("{\"ported\":[");
    var first = true;
    for (std.enums.values(Family)) |family| {
        if (!family.ported()) continue;
        if (!first) try w.writeByte(',');
        first = false;
        try w.print("\"{s}\"", .{@tagName(family)});
    }
    try w.writeAll("],\"tags\":{");
    for (std.enums.values(AirTag), 0..) |tag, index| {
        if (index != 0) try w.writeByte(',');
        try w.print("\"{s}\":\"{s}\"", .{ @tagName(tag), @tagName(ofTag(tag)) });
    }
    try w.writeAll("}}\n");
}
