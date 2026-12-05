//! The scalars family: the reference's scalar() folding of integer and
//! boolean operations at the result width, comparisons, the unsigned
//! folding of clz, shifts and checked arithmetic, the overflow forms, and
//! the copy alias check over pointer comparisons.

const std = @import("std");

const facts = @import("../facts.zig");
const value_ = @import("../domain/value.zig");
const Value = value_.Value;
const Int = value_.Int;
const Constant = value_.Constant;
const integer = @import("../domain/integer.zig");
const Bounds = integer.Bounds;
const State = @import("../domain/state.zig").State;
const control = @import("control.zig");
const Checker = control.Checker;
const Error = control.Error;
const Body = @import("Body.zig");
const operands_ = @import("operands.zig");
const Operand = operands_.Operand;
const Operands = operands_.Operands;
const casts = @import("casts.zig");
const fields = @import("fields.zig");

pub fn transfer(c: *Checker, state: *State, position: u32, node: Body.Node, ops: Operands, tag: facts.AirTag) Error!*const Value {
    const result_type = c.body.resultType(position);
    if (tag == .sub_wrap and std.mem.startsWith(u8, result_type orelse "", "@Vector(")) return @import("vectors.zig").transfer(c, state, position, node, ops, tag);
    switch (tag) {
        .add_with_overflow, .sub_with_overflow, .mul_with_overflow, .shl_with_overflow => return withOverflow(c, state, ops, tag, result_type orelse ""),
        else => {},
    }
    if (result_type) |name| {
        const unsigned = switch (tag) {
            .shl, .shr, .div_trunc, .mul_safe, .add_safe, .sub_safe => name.len != 0 and name[0] == 'u',
            else => false,
        };
        if (name.len != 0 and (tag == .clz or unsigned)) return unsignedFold(c, state, ops, tag, name);
    }
    const out = try scalar(c, state, ops, tag, result_type);
    if (tag == .cmp_gte or tag == .bit_or) return copyAliasCheck(c, state, position, node, out);
    return out;
}

fn intValue(c: *Checker, n: Int) Error!*const Value {
    return value_.make(c.arena, .{ .constant = .{ .integer = n } });
}

fn boolValue(c: *Checker, b: bool) Error!*const Value {
    return value_.make(c.arena, .{ .constant = .{ .boolean = b } });
}

/// type(v.constant) is int on a definite, plain value.
fn plainInteger(v: *const Value) ?Int {
    if (v.constant != .integer or v.initialization != .definite or v.poison or v.tokens.len != 0 or v.fields.len != 0) return null;
    return v.constant.integer;
}

fn sourceTypeName(c: *Checker, operand: Operand) ?[]const u8 {
    return casts.sourceType(c, operand);
}

fn unsignedFold(c: *Checker, state: *State, ops: Operands, tag: facts.AirTag, result_type: []const u8) Error!*const Value {
    const count = ops.len();
    var widths: [2]u16 = .{ 0, 0 };
    for (0..@min(count, 2)) |index| widths[index] = integer.unsignedWidth(sourceTypeName(c, ops.at(index)) orelse "");
    const width = if (count != 0) widths[0] else 0;
    const typed = if (tag == .clz) clz: {
        var name: [8]u8 = undefined;
        const expected = std.fmt.bufPrint(&name, "u{d}", .{@bitSizeOf(u16) - @clz(width)}) catch unreachable;
        break :clz count == 1 and std.mem.eql(u8, result_type, expected);
    } else count == 2 and width == integer.unsignedWidth(result_type) and
        (if (tag == .shl or tag == .shr) widths[1] > 0 else widths[1] == width);
    if (width == 0 or !typed) return &Value.empty;
    var numbers: [2]Int = undefined;
    var all = true;
    for (0..count) |index| {
        const v = try operands_.evaluate(c, state, ops.at(index));
        const number = plainInteger(v);
        const fits = if (number) |n| !n.isNegative() and try integer.bitLength(c.arena, n) <= widths[index] else false;
        if (fits) numbers[index] = number.? else all = false;
    }
    if (!all) return &Value.empty;
    const arena = c.arena;
    const left = numbers[0];
    if (tag == .clz) return intValue(c, .{ .small = @as(i64, width) - @as(i64, @intCast(try integer.bitLength(arena, left))) });
    const right = numbers[1];
    const limit: Bounds = .{ .signed = false, .bits = width };
    switch (tag) {
        .shl => if (right.order(.{ .small = width }) == .lt) return intValue(c, try integer.shiftLeftModulo(arena, left, @intCast(right.small), width)),
        .shr => if (right.order(.{ .small = width }) == .lt) return intValue(c, try integer.shiftRight(arena, left, @intCast(right.small))),
        .div_trunc => if (!right.eql(.zero)) return intValue(c, (try integer.divTrunc(arena, left, right)).quotient),
        .mul_safe => {
            const product = try integer.apply(arena, .mul, left, right);
            if (try limit.contains(arena, product)) return intValue(c, product);
        },
        .add_safe => {
            const sum = try integer.apply(arena, .add, left, right);
            if (try limit.contains(arena, sum)) return intValue(c, sum);
        },
        .sub_safe => if (left.order(right) != .lt) return intValue(c, try integer.apply(arena, .sub, left, right)),
        else => unreachable,
    }
    return &Value.empty;
}

fn withOverflow(c: *Checker, state: *State, ops: Operands, tag: facts.AirTag, result_type: []const u8) Error!*const Value {
    const arena = c.arena;
    const left = try operands_.get(c, state, ops, 0);
    const right = try operands_.get(c, state, ops, 1);
    const empty_pair = try arena.alloc(*const Value, 2);
    empty_pair[0] = &Value.empty;
    empty_pair[1] = &Value.empty;
    const fallback = try value_.make(arena, .{ .fields = empty_pair });
    const prefix = "struct { ";
    const suffix = ", u1 }";
    if (tag == .shl_with_overflow or !std.mem.startsWith(u8, result_type, prefix) or !std.mem.endsWith(u8, result_type, suffix) or
        result_type.len < prefix.len + suffix.len) return fallback;
    const element = result_type[prefix.len .. result_type.len - suffix.len];
    if (!elementType(element)) return fallback;
    const bounds = Bounds.ofType(element) orelse return fallback;
    if (ops.len() != 2) return fallback;
    for (0..2) |index| {
        const name = sourceTypeName(c, ops.at(index)) orelse return fallback;
        if (!std.mem.eql(u8, name, element)) return fallback;
    }
    const low = try bounds.low(arena);
    const high = try bounds.high(arena);
    var numbers: [2]Int = undefined;
    for ([_]*const Value{ left, right }, 0..) |v, index| {
        const number = plainInteger(v) orelse return fallback;
        if (low.order(number) == .gt or number.order(high) == .gt) return fallback;
        numbers[index] = number;
    }
    const operation: integer.Operation = switch (tag) {
        .add_with_overflow => .add,
        .sub_with_overflow => .sub,
        .mul_with_overflow => .mul,
        else => unreachable,
    };
    const exact = try integer.apply(arena, operation, numbers[0], numbers[1]);
    const overflowed = low.order(exact) == .gt or exact.order(high) == .gt;
    const pair = try arena.alloc(*const Value, 2);
    pair[0] = try intValue(c, try integer.wrap(arena, exact, low, high));
    pair[1] = try intValue(c, .{ .small = @intFromBool(overflowed) });
    return value_.aggregate(arena, pair);
}

/// re.fullmatch(r'[ui](?:size|[0-9]{1,5})', name)
fn elementType(name: []const u8) bool {
    if (name.len < 2 or (name[0] != 'u' and name[0] != 'i')) return false;
    if (std.mem.eql(u8, name[1..], "size")) return true;
    if (name.len > 6) return false;
    for (name[1..]) |d| if (d < '0' or d > '9') return false;
    return true;
}

/// re.fullmatch(r'[ui](?:size|[0-9]+)', name)
fn integerTypeName(name: []const u8) bool {
    if (name.len < 2 or (name[0] != 'u' and name[0] != 'i')) return false;
    if (std.mem.eql(u8, name[1..], "size")) return true;
    for (name[1..]) |d| if (d < '0' or d > '9') return false;
    return true;
}

/// The reference's scalar(): every operand is evaluated, then folded.
pub fn scalar(c: *Checker, state: *State, ops: Operands, tag: facts.AirTag, result_type: ?[]const u8) Error!*const Value {
    const arena = c.arena;
    const count = ops.len();
    const values = try arena.alloc(*const Value, count);
    for (values, 0..) |*slot, index| slot.* = try operands_.evaluate(c, state, ops.at(index));
    const constants = try arena.alloc(Constant, count);
    for (constants, values) |*slot, v| slot.* = if (!v.poison and v.initialization == .definite) v.constant else .none;
    const bounds = Bounds.ofType(result_type orelse "");
    var integers = false;
    if (bounds) |b| if (count == 2) {
        integers = true;
        for (constants) |constant| {
            integers = integers and constant == .integer and try b.contains(arena, constant.integer);
        }
    };
    if (tag == .not and count == 1 and constants[0] == .boolean) return boolValue(c, !constants[0].boolean);
    if ((tag == .is_non_null or tag == .is_null) and count != 0) {
        const v = values[count - 1];
        if (v.poison or v.initialization == .partial) return &Value.empty;
        const known = switch (v.constant) {
            .boolean => |b| if (!b) false else true,
            .null_pointer => false,
            .integer => true,
            else => if (v.tokens.len != 0) true else return &Value.empty,
        };
        return boolValue(c, if (tag == .is_non_null) known else !known);
    }
    if ((tag == .div_trunc or tag == .rem) and count == 2) {
        var literals = true;
        for (0..count) |index| {
            literals = literals and switch (ops.at(index)) {
                .real => |real| real.value == .constant and integerTypeName(operands_.typeName(c.tables.f, ops.at(index))),
                .type_prefix => false,
            };
        }
        if (literals and integers and !constants[1].integer.eql(.zero)) {
            const division = try integer.divTrunc(arena, constants[0].integer, constants[1].integer);
            const result = if (tag == .div_trunc) division.quotient else division.remainder;
            if (try bounds.?.contains(arena, result)) return intValue(c, result);
        }
        return &Value.empty;
    }
    if (tag == .bit_and and count == 2) {
        for ([_][2]usize{ .{ 0, 1 }, .{ 1, 0 } }) |pair| {
            const alignment = switch (constants[pair[0]]) {
                .alignment => |bytes| bytes,
                else => continue,
            };
            if (values[pair[0]].tokens.len != 0) continue;
            const bits = switch (constants[pair[1]]) {
                .integer => |n| n,
                else => continue,
            };
            if (!bits.isNegative() and bits.order(try Int.fromUnsigned(arena, alignment)) == .lt) return intValue(c, .zero);
        }
    }
    if (integers) {
        const a = constants[0].integer;
        const b = constants[1].integer;
        const binary: ?Int = switch (tag) {
            .add, .add_safe => try integer.apply(arena, .add, a, b),
            .sub, .sub_safe => try integer.apply(arena, .sub, a, b),
            .mul, .mul_safe => try integer.apply(arena, .mul, a, b),
            .bit_and => try integer.apply(arena, .bit_and, a, b),
            .bit_or => try integer.apply(arena, .bit_or, a, b),
            .xor => try integer.apply(arena, .bit_xor, a, b),
            .min => integer.min(a, b),
            .max => integer.max(a, b),
            else => null,
        };
        if (binary) |result| return if (try bounds.?.contains(arena, result)) intValue(c, result) else &Value.empty;
        const low = try bounds.?.low(arena);
        const high = try bounds.?.high(arena);
        const wrapping: ?integer.Operation = switch (tag) {
            .add_wrap => .add,
            .sub_wrap => .sub,
            .mul_wrap => .mul,
            else => null,
        };
        if (wrapping) |operation| return intValue(c, try integer.wrap(arena, try integer.apply(arena, operation, a, b), low, high));
        const saturating: ?integer.Operation = switch (tag) {
            .add_sat => .add,
            .sub_sat => .sub,
            else => null,
        };
        if (saturating) |operation| return intValue(c, integer.min(integer.max(try integer.apply(arena, operation, a, b), low), high));
    }
    if ((tag == .bit_and or tag == .bit_or or tag == .xor) and std.mem.eql(u8, result_type orelse "", "bool") and count == 2 and
        constants[0] == .boolean and constants[1] == .boolean)
    {
        const a = constants[0].boolean;
        const b = constants[1].boolean;
        return boolValue(c, switch (tag) {
            .bit_and => a and b,
            .bit_or => a or b,
            else => a != b,
        });
    }
    const comparison: ?std.math.CompareOperator = switch (tag) {
        .cmp_eq => .eq,
        .cmp_neq => .neq,
        .cmp_lt => .lt,
        .cmp_lte => .lte,
        .cmp_gt => .gt,
        .cmp_gte => .gte,
        else => null,
    };
    const operator = comparison orelse return &Value.empty;
    if (count != 2) return &Value.empty;
    if (constants[0] == .integer and constants[1] == .integer) {
        var operands_fit = true;
        for (0..2) |index| operands_fit = operands_fit and try integerOperand(c, ops.at(index), constants[index].integer);
        if (operands_fit) return boolValue(c, constants[0].integer.order(constants[1].integer).compare(operator));
    }
    if (operator != .eq and operator != .neq) return &Value.empty;
    if (constants[0] == .boolean and constants[1] == .boolean) {
        var both = true;
        for (0..2) |index| both = both and std.mem.eql(u8, sourceTypeName(c, ops.at(index)) orelse "", "bool");
        if (both) return boolValue(c, (constants[0].boolean == constants[1].boolean) == (operator == .eq));
    }
    if (constants[0] == .null_pointer and constants[1] == .null_pointer) return boolValue(c, operator == .eq);
    if (constants[0] == .error_name and constants[1] == .error_name) return boolValue(c, (constants[0].error_name == constants[1].error_name) == (operator == .eq));
    return &Value.empty;
}

/// integer_operand: the number fits the operand's integer type, or the type
/// is neither bool nor unknown.
fn integerOperand(c: *Checker, operand: Operand, number: Int) Error!bool {
    const name = sourceTypeName(c, operand) orelse return false;
    if (Bounds.ofType(name)) |bounds| return bounds.contains(c.arena, number);
    return !std.mem.eql(u8, name, "bool");
}

fn copyAliasCheck(c: *Checker, state: *State, position: u32, node: Body.Node, out: *const Value) Error!*const Value {
    const flow = try c.dataflow();
    if (fields.isTag(node, .cmp_gte)) {
        const users = flow.usesOf(node.number);
        if (users.len != 1 or copyAliasPattern(c, users[0].position) == null) return out;
        const real = c.body.operands(position);
        const sides = try c.arena.alloc(*const Value, real.len);
        for (sides, real) |*slot, operand| slot.* = try operands_.evaluate(c, state, .{ .real = operand });
        for (sides) |side| {
            if (side.tokens.len != 1 or side.poison or side.initialization != .definite) return out;
        }
        std.debug.assert(sides.len == 2);
        return value_.make(c.arena, .{ .constant = .{ .pointer_order = .{ .left = sides[0].tokens[0].region, .right = sides[1].tokens[0].region } } });
    }
    const pattern = copyAliasPattern(c, position) orelse return out;
    var orders: [2]value_.PointerOrder = undefined;
    for (pattern, 0..) |compare, index| {
        const known = state.env.get(c.body.at(compare).number) orelse return out;
        orders[index] = switch (known.constant) {
            .pointer_order => |order| order,
            else => return out,
        };
    }
    return if (try distinctStorage(c, state, orders[0].left, orders[0].right))
        value_.make(c.arena, .{ .constant = .{ .boolean = true } })
    else
        out;
}

/// copy_alias_pattern(check): the two cmp_gte instructions of a bit_or
/// that compares each pointer against the other's end.
fn copyAliasPattern(c: *Checker, check: u32) ?[2]u32 {
    if (!fields.isTag(c.body.at(check), .bit_or)) return null;
    const flow = c.flow orelse return null;
    var compares: [2]u32 = undefined;
    for (0..2) |index| {
        const compare = flow.source(&c.body, check, index) orelse return null;
        if (!fields.isTag(c.body.at(compare), .cmp_gte)) return null;
        compares[index] = compare;
    }
    var bounds: [2]u32 = undefined;
    for (compares, 0..) |compare, index| {
        const bound = flow.source(&c.body, compare, 1) orelse return null;
        if (!fields.isTag(c.body.at(bound), .ptr_add) or c.body.operands(bound).len != 2) return null;
        bounds[index] = bound;
    }
    const f = c.tables.f;
    const first = c.body.operands(compares[0]);
    const second = c.body.operands(compares[1]);
    const lower = c.body.operands(bounds[0]);
    const upper = c.body.operands(bounds[1]);
    if (second.len == 0 or first.len == 0) return null;
    if (!operandEql(f, lower[0], second[0]) or !operandEql(f, upper[0], first[0]) or !operandEql(f, lower[1], upper[1])) return null;
    return compares;
}

/// Operand equality as the reference's frozen dataclass compares it.
fn operandEql(f: *const facts.Facts, a: facts.Operand, b: facts.Operand) bool {
    if (!optionalStringEql(f, a.type_name, b.type_name)) return false;
    return switch (a.value) {
        .ref => |x| b.value == .ref and std.meta.eql(x, b.value.ref),
        .type => |x| b.value == .type and x == b.value.type,
        .constant => |x| b.value == .constant and constantEql(x, b.value.constant),
        .function => |x| b.value == .function and x == b.value.function,
        .unsupported => |x| b.value == .unsupported and x == b.value.unsupported,
        .external => |x| b.value == .external and std.meta.eql(x, b.value.external),
        .function_table => |x| b.value == .function_table and functionTableEql(f, x, b.value.function_table),
        .aggregate => |x| b.value == .aggregate and rangeEql(f, x, b.value.aggregate),
        .undefined => b.value == .undefined,
        .static_address => |x| b.value == .static_address and x == b.value.static_address,
        .@"error" => |x| b.value == .@"error" and x == b.value.@"error",
        .error_union_error => |x| b.value == .error_union_error and x == b.value.error_union_error,
        .error_union_payload => |x| b.value == .error_union_payload and operandEql(f, f.operand(x), f.operand(b.value.error_union_payload)),
        .void_variant => |x| b.value == .void_variant and operandEql(f, f.operand(x), f.operand(b.value.void_variant)),
        .byte_slice => |x| b.value == .byte_slice and x == b.value.byte_slice,
        .empty_mutable_slice => b.value == .empty_mutable_slice,
        .optional => |x| b.value == .optional and operandEql(f, f.operand(x), f.operand(b.value.optional)),
        .bitpack => |x| b.value == .bitpack and operandEql(f, f.operand(x), f.operand(b.value.bitpack)),
        .float => |x| b.value == .float and x == b.value.float,
        .integer => |x| b.value == .integer and x == b.value.integer,
        .bytes => |x| b.value == .bytes and x == b.value.bytes,
        .@"union" => |x| b.value == .@"union" and rangeEql(f, x, b.value.@"union"),
        .slice => |x| b.value == .slice and rangeEql(f, x, b.value.slice),
        .pointer => |x| b.value == .pointer and constantPointerEql(f, f.constant_pointers[x], f.constant_pointers[b.value.pointer]),
    };
}

fn constantPointerEql(f: *const facts.Facts, a: facts.ConstantPointer, b: facts.ConstantPointer) bool {
    if (a.base != b.base or !std.meta.eql(a.index, b.index) or a.offset != b.offset) return false;
    return switch (a.target) {
        .none => b.target == .none,
        .declaration => |x| b.target == .declaration and x == b.target.declaration,
        .operand => |x| b.target == .operand and operandEql(f, f.operand(x), f.operand(b.target.operand)),
    };
}

fn optionalStringEql(f: *const facts.Facts, a: ?facts.StringId, b: ?facts.StringId) bool {
    const x = a orelse return b == null;
    const y = b orelse return false;
    return std.mem.eql(u8, f.string(x), f.string(y));
}

/// Python equality of constants, where True == 1 and False == 0.
fn constantEql(a: facts.Constant, b: facts.Constant) bool {
    const Number = union(enum) { none, number: facts.Integer, string: facts.StringId };
    const normal = struct {
        fn of(x: facts.Constant) Number {
            return switch (x) {
                .null => .none,
                .bool => |v| .{ .number = .{ .small = @intFromBool(v) } },
                .integer => |n| .{ .number = n },
                .string => |s| .{ .string = s },
            };
        }
    };
    return std.meta.eql(normal.of(a), normal.of(b));
}

fn functionTableEql(f: *const facts.Facts, a: facts.FunctionTable, b: facts.FunctionTable) bool {
    if (a.pointer_type != b.pointer_type or !std.meta.eql(a.declaration, b.declaration) or a.fields.len != b.fields.len) return false;
    for (f.function_pointers[a.fields.start..a.fields.end()], f.function_pointers[b.fields.start..b.fields.end()]) |x, y| {
        if (!std.meta.eql(x, y)) return false;
    }
    return true;
}

fn rangeEql(f: *const facts.Facts, a: facts.Range, b: facts.Range) bool {
    if (a.len != b.len) return false;
    for (f.operands[a.start..a.end()], f.operands[b.start..b.end()]) |x, y| {
        if (!operandEql(f, x, y)) return false;
    }
    return true;
}

/// distinct_storage(state, left, right, frame) over the rendered region
/// names, as the reference compares them.
fn distinctStorage(c: *Checker, state: *const State, left: value_.RegionId, right: value_.RegionId) Error!bool {
    const arena = c.arena;
    const regions = [2]value_.RegionId{ left, right };
    var names: [2][]const u8 = undefined;
    for (regions, 0..) |region, index| names[index] = try c.tables.renderRegionAlloc(arena, region);
    if (std.mem.eql(u8, beforeLastHash(names[0]), beforeLastHash(names[1]))) return false;
    const Class = enum { stack, static };
    var classes: [2]?Class = undefined;
    for (regions, 0..) |region, index| {
        const kind = state.kind.get(region) orelse return false;
        classes[index] = switch (kind) {
            .stack => .stack,
            .global, .@"const" => .static,
            else => null,
        };
    }
    if (classes[0] != null and classes[1] != null and classes[0].? != classes[1].?) {
        for (names, classes) |name, class| {
            if (class.? != .static and std.mem.endsWith(u8, name, "#0")) return false;
        }
        return true;
    }
    for (regions, names) |region, name| {
        if (std.mem.endsWith(u8, name, "#0") or state.status.contains(region) or state.uncertain.contains(region)) return false;
    }
    if (classes[0] == .stack and classes[1] == .stack) {
        var buffer: facts.FunctionNameBuffer = undefined;
        const frame = c.tables.functionName(c.root, &buffer);
        for (names) |name| {
            const rest = if (std.mem.startsWith(u8, name, "stack:")) name["stack:".len..] else name;
            const owner = if (std.mem.lastIndexOfScalar(u8, rest, ':')) |colon| rest[0..colon] else rest;
            if (!std.mem.eql(u8, owner, frame) and !(std.mem.startsWith(u8, frame, owner) and frame.len > owner.len and frame[owner.len] == '/')) return false;
        }
        return true;
    }
    return false;
}

fn beforeLastHash(name: []const u8) []const u8 {
    const hash = std.mem.lastIndexOfScalar(u8, name, '#') orelse return name;
    return name[0..hash];
}
