//! The declared contracts: the data of spike/ownership/contracts/*.json,
//! loaded with the validation of the reference's declared_contracts.py.
//! Contracts bind callee instances by identity, interfaces declare function
//! tables and their trusted implementations, and span anchors name library
//! files whose findings report the call that entered them. Name contracts
//! serve only the textual checker; their documents are skipped.

const std = @import("std");
const Allocator = std.mem.Allocator;
const Writer = std.Io.Writer;
const Sha256 = std.crypto.hash.sha2.Sha256;

const json = @import("../facts/json.zig");
const pyjson = @import("../pyjson.zig");
const types = @import("../transfer/types.zig");
pub const files = @import("files.zig");

pub const Effect = enum {
    observe,
    reads,
    print,
    panic,
    @"alignment-units",
    @"allocate-one",
    @"allocate-many",
    @"free-one",
    @"free-many",
    @"allocate-slice",
    @"free-slice",
    @"allocator-handle",
    @"arena-handle",
    @"allocator-deinit",
    @"arena-init",
    @"arena-reset",
    @"arena-deinit",
    @"list-grow",
    @"list-append",
    @"list-add",
    @"list-push",
    @"list-slot",
    @"list-pop",
    @"list-storage",
    @"list-deinit",
    @"list-byte-append",
    @"intern-names-grow",
    @"intern-names-push",
    @"intern-names-pop",
    @"intern-names-deinit",
    @"intern-chunks-append",
    @"intern-chunks-deinit",
    @"key-table-get",
    @"key-table-put",
    @"key-table-deinit",
    @"sqlite-open",
    @"sqlite-prepare",
    @"sqlite-close",
    @"sqlite-step",
    @"sqlite-reset",
    @"sqlite-finalize",
    @"sqlite-parameter-name",
    @"sqlite-column",
};

/// The corpus capabilities a structured contract may require.
pub const Capability = enum { reviewed_fixtures, intern_pool };

pub const Shape = enum { @"pointer-barrier" };

pub const InterfaceEffect = enum { @"allocator-alloc", @"allocator-resize", @"allocator-remap", @"allocator-free" };

pub const ImplementationContext = enum { @"reviewed-backing", any };

pub const Declaration = struct {
    source: []const u8,
    qualified_name: []const u8,
    /// Lowercase hex.
    declaration_sha256: []const u8,
    /// Lowercase hex; null when the contract binds any version of the file.
    source_sha256: ?[]const u8,

    fn eql(a: Declaration, b: Declaration) bool {
        const files_equal = if (a.source_sha256) |x| (if (b.source_sha256) |y| std.mem.eql(u8, x, y) else false) else b.source_sha256 == null;
        return std.mem.eql(u8, a.source, b.source) and std.mem.eql(u8, a.qualified_name, b.qualified_name) and
            std.mem.eql(u8, a.declaration_sha256, b.declaration_sha256) and files_equal;
    }
};

pub const CallSite = struct {
    tag: []const u8,
    origin: []const u8,
};

/// The bucket policy of a key table. The counts are the JSON integers as
/// written, which the reference holds unbounded.
pub const TablePolicy = struct {
    initial_buckets: json.Integer,
    load_numerator: json.Integer,
    load_denominator: json.Integer,
    growth_factor: json.Integer,
};

pub const Contract = struct {
    declaration: Declaration,
    target: []const u8,
    /// Sorted; null binds every instance.
    signatures: ?[]const []const u8,
    effect: Effect,
    reason: []const u8,
    capability: ?Capability,
    /// Sorted by canonical text.
    callers: []const Declaration,
    call: ?CallSite,
    shape: ?Shape,
    table_policy: ?TablePolicy,
};

pub const InterfaceField = struct {
    name: []const u8,
    /// "*const " and the field's function signature.
    pointer_type: []const u8,
    effect: InterfaceEffect,
};

pub const Implementation = struct {
    declaration: Declaration,
    target: []const u8,
    context: ImplementationContext,
    reason: []const u8,
};

pub const Interface = struct {
    declaration: Declaration,
    target: []const u8,
    handle: []const u8,
    fields: [interface_effects.len]InterfaceField,
    implementations: []const Implementation,
    reason: []const u8,
};

pub const SpanAnchor = struct {
    source: []const u8,
    source_sha256: []const u8,
    target: []const u8,
    reason: []const u8,
};

pub const Set = struct {
    /// In load order: files by name, entries in file order.
    contracts: []const Contract,
    interfaces: []const Interface,
    span_anchors: []const SpanAnchor,
};

pub const Diagnostic = struct {
    message: []const u8 = "",
};

pub const Error = error{ OutOfMemory, InvalidContract };

const interface_effects = std.enums.values(InterfaceEffect);

/// Loads the contract data compiled into the library.
pub fn embedded(arena: Allocator, diagnostic: *Diagnostic) Error!Set {
    return load(arena, &files.files, diagnostic);
}

/// Loads contract documents given in contract_files() order. Every string of
/// the result is allocated in arena or borrows the documents.
pub fn load(arena: Allocator, documents: []const files.File, diagnostic: *Diagnostic) Error!Set {
    var loader: Loader = .{ .arena = arena, .diagnostic = diagnostic };
    return loader.run(documents);
}

const Object = struct {
    members: []const json.Member,

    fn get(object: Object, key: []const u8) ?json.Value {
        for (object.members) |member| {
            if (std.mem.eql(u8, member.key, key)) return member.value;
        }
        return null;
    }

    fn has(object: Object, key: []const u8) bool {
        return object.get(key) != null;
    }
};

const Requirement = struct {
    capability: ?Capability = null,
    callers: bool = false,
    call: bool = false,
    shape: ?Shape = null,
    source_pinned: bool = true,
    every_instance: bool = false,
};

const plain: []const Requirement = &.{.{}};
const intern_pool: []const Requirement = &.{.{ .capability = .intern_pool, .callers = true }};

/// The reference's REQUIREMENTS: the conditions each effect admits. An
/// effect without an entry admits none.
fn requirements(effect: Effect) []const Requirement {
    return switch (effect) {
        .observe => &.{ .{ .shape = .@"pointer-barrier", .source_pinned = false }, .{ .call = true } },
        .panic => &.{ .{}, .{ .every_instance = true } },
        .print, .@"allocate-slice", .@"free-slice" => &.{.{ .every_instance = true }},
        .@"alignment-units", .@"allocate-one", .@"free-one", .@"arena-handle", .@"arena-init", .@"arena-deinit", .@"arena-reset", .@"allocator-deinit" => plain,
        .@"list-byte-append" => &.{.{ .capability = .reviewed_fixtures }},
        .@"intern-names-grow", .@"intern-names-push", .@"intern-names-pop", .@"intern-names-deinit", .@"intern-chunks-append", .@"intern-chunks-deinit" => intern_pool,
        .@"key-table-get", .@"key-table-put", .@"key-table-deinit" => plain,
        .@"sqlite-open", .@"sqlite-prepare", .@"sqlite-close", .@"sqlite-step", .@"sqlite-reset", .@"sqlite-finalize", .@"sqlite-parameter-name", .@"sqlite-column" => plain,
        .reads, .@"allocate-many", .@"free-many", .@"allocator-handle", .@"list-grow", .@"list-append", .@"list-add", .@"list-push", .@"list-slot", .@"list-pop", .@"list-storage", .@"list-deinit" => &.{},
    };
}

const Loader = struct {
    arena: Allocator,
    diagnostic: *Diagnostic,

    fn fail(loader: *Loader, comptime format: []const u8, args: anytype) Error {
        loader.diagnostic.message = try std.fmt.allocPrint(loader.arena, format, args);
        return error.InvalidContract;
    }

    fn run(loader: *Loader, documents: []const files.File) Error!Set {
        var contracts: std.ArrayList(Contract) = .empty;
        var interfaces: std.ArrayList(Interface) = .empty;
        var anchors: std.ArrayList(SpanAnchor) = .empty;
        for (documents) |document| {
            if (!std.unicode.utf8ValidateSlice(document.text)) return loader.fail("{s}: not UTF-8", .{document.name});
            const parsed = json.parse(loader.arena, document.text) catch |err| switch (err) {
                error.OutOfMemory => return error.OutOfMemory,
                else => return loader.fail("{s}: {s}", .{ document.name, @errorName(err) }),
            };
            const top = try loader.fields(parsed, document.name, &.{}, &.{ "contracts", "name_contracts", "interfaces", "span_anchors" });
            if (top.members.len != 1) return loader.fail("{s} must hold exactly one of contracts, name_contracts, interfaces or span_anchors", .{document.name});
            const kind = top.members[0].key;
            const entries = switch (top.members[0].value) {
                .array => |items| items,
                else => &.{},
            };
            if (entries.len == 0) return loader.fail("{s} {s} must be a non-empty list", .{ document.name, kind });
            for (entries, 0..) |entry, index| {
                const label = try std.fmt.allocPrint(loader.arena, "{s} {s}[{d}]", .{ document.name, kind, index });
                if (std.mem.eql(u8, kind, "contracts")) {
                    try contracts.append(loader.arena, try loader.contract(entry, label));
                } else if (std.mem.eql(u8, kind, "interfaces")) {
                    try interfaces.append(loader.arena, try loader.interface(entry, label));
                } else if (std.mem.eql(u8, kind, "span_anchors")) {
                    try anchors.append(loader.arena, try loader.spanAnchor(entry, label));
                }
            }
        }
        try loader.checkBindings(contracts.items);
        for (interfaces.items, 0..) |a, i| {
            for (interfaces.items[0..i]) |b| {
                if (std.mem.eql(u8, a.declaration.source, b.declaration.source) and
                    std.mem.eql(u8, a.declaration.qualified_name, b.declaration.qualified_name) and std.mem.eql(u8, a.target, b.target))
                    return loader.fail("two interfaces bind the same declaration", .{});
            }
        }
        for (anchors.items, 0..) |a, i| {
            for (anchors.items[0..i]) |b| {
                if (std.mem.eql(u8, a.source, b.source) and std.mem.eql(u8, a.target, b.target))
                    return loader.fail("two span anchors name the same file", .{});
            }
        }
        return .{ .contracts = contracts.items, .interfaces = interfaces.items, .span_anchors = anchors.items };
    }

    /// No two contracts bind one (declaration, target, signature), and no
    /// signature binding shares its declaration and target with an
    /// every_instance contract.
    fn checkBindings(loader: *Loader, contracts: []const Contract) Error!void {
        for (contracts, 0..) |a, i| {
            for (contracts[0 .. i + 1], 0..) |b, j| {
                if (!a.declaration.eql(b.declaration) or !std.mem.eql(u8, a.target, b.target)) continue;
                const a_signatures = a.signatures orelse {
                    if (j != i) return loader.fail("two contracts bind {s}", .{a.declaration.qualified_name});
                    continue;
                };
                const b_signatures = b.signatures orelse return loader.fail("two contracts bind {s}", .{a.declaration.qualified_name});
                if (j == i) continue;
                for (a_signatures) |signature| {
                    for (b_signatures) |other| {
                        if (std.mem.eql(u8, signature, other)) return loader.fail("two contracts bind {s} {s}", .{ a.declaration.qualified_name, signature });
                    }
                }
            }
        }
    }

    fn fields(loader: *Loader, value: json.Value, label: []const u8, required: []const []const u8, optional: []const []const u8) Error!Object {
        const members = switch (value) {
            .object => |members| members,
            else => return loader.fail("{s} must be an object", .{label}),
        };
        const object: Object = .{ .members = members };
        for (required) |key| {
            if (!object.has(key)) return loader.fail("{s}: missing field {s}", .{ label, key });
        }
        for (members) |member| {
            const known = for (required) |key| {
                if (std.mem.eql(u8, key, member.key)) break true;
            } else for (optional) |key| {
                if (std.mem.eql(u8, key, member.key)) break true;
            } else false;
            if (!known) return loader.fail("{s}: unknown field {s}", .{ label, member.key });
        }
        return object;
    }

    fn string(loader: *Loader, value: json.Value, label: []const u8) Error![]const u8 {
        return switch (value) {
            .string => |text| if (text.len != 0) text else loader.fail("{s} must be a non-empty string", .{label}),
            else => loader.fail("{s} must be a non-empty string", .{label}),
        };
    }

    fn choice(loader: *Loader, comptime E: type, value: json.Value, label: []const u8) Error!E {
        const text = try loader.string(value, label);
        return std.meta.stringToEnum(E, text) orelse loader.fail("{s} {s} is not a choice", .{ label, text });
    }

    fn digest(loader: *Loader, value: json.Value, label: []const u8) Error![]const u8 {
        const text = try loader.string(value, label);
        if (text.len != 64) return loader.fail("{s} must be a lowercase SHA-256 hex digest", .{label});
        for (text) |byte| switch (byte) {
            '0'...'9', 'a'...'f' => {},
            else => return loader.fail("{s} must be a lowercase SHA-256 hex digest", .{label}),
        };
        return text;
    }

    /// (?:root|std|dep(?:/[A-Za-z0-9_-]+)+):[^:]+ as a full match.
    fn moduleFile(loader: *Loader, value: json.Value, label: []const u8) Error![]const u8 {
        const text = try loader.string(value, label);
        if (!isModuleFile(text)) return loader.fail("{s} must name a module file", .{label});
        return text;
    }

    fn declaration(loader: *Loader, value: json.Value, label: []const u8, file_pinned: bool) Error!Declaration {
        const object = if (file_pinned)
            try loader.fields(value, label, &.{ "source", "qualified_name", "declaration_sha256", "source_sha256" }, &.{})
        else
            try loader.fields(value, label, &.{ "source", "qualified_name", "declaration_sha256" }, &.{"source_sha256"});
        return .{
            .source = try loader.moduleFile(object.get("source").?, try loader.join(label, " source")),
            .qualified_name = try loader.string(object.get("qualified_name").?, try loader.join(label, " qualified_name")),
            .declaration_sha256 = try loader.digest(object.get("declaration_sha256").?, try loader.join(label, " declaration_sha256")),
            .source_sha256 = if (object.get("source_sha256")) |pin| try loader.digest(pin, try loader.join(label, " source_sha256")) else null,
        };
    }

    fn join(loader: *Loader, label: []const u8, suffix: []const u8) Error![]const u8 {
        return std.mem.concat(loader.arena, u8, &.{ label, suffix });
    }

    fn signatureText(loader: *Loader, value: json.Value, label: []const u8) Error![]const u8 {
        const text = try loader.string(value, label);
        const parameters = try signatureParameters(loader.arena, text);
        if (parameters == null or signatureResult(text) == null) return loader.fail("{s} {s} is not a function signature", .{ label, text });
        return text;
    }

    fn contract(loader: *Loader, value: json.Value, label: []const u8) Error!Contract {
        const object = try loader.fields(value, label, &.{ "declaration", "target", "effect", "reason" }, &.{ "signatures", "every_instance", "capability", "callers", "call", "shape", "table_policy" });
        if (object.has("signatures") == object.has("every_instance")) return loader.fail("{s} needs exactly one of signatures or every_instance", .{label});
        if (object.get("every_instance")) |flag| {
            if (flag != .bool or !flag.bool) return loader.fail("{s} every_instance must be true", .{label});
        }
        var signatures: ?[]const []const u8 = null;
        if (object.get("signatures")) |listed| switch (listed) {
            .null => {},
            .array => |items| {
                if (items.len == 0) return loader.fail("{s} signatures must be a non-empty list", .{label});
                const texts = try loader.arena.alloc([]const u8, items.len);
                for (items, texts) |item, *slot| slot.* = try loader.signatureText(item, try loader.join(label, " signature"));
                std.mem.sort([]const u8, texts, {}, lessText);
                for (texts[1..], 0..) |text, index| {
                    if (std.mem.eql(u8, text, texts[index])) return loader.fail("{s} signatures repeat", .{label});
                }
                signatures = texts;
            },
            else => return loader.fail("{s} signatures must be a non-empty list", .{label}),
        };
        const effect = try loader.choice(Effect, object.get("effect").?, try loader.join(label, " effect"));
        const capability: ?Capability = if (object.get("capability")) |named| try loader.choice(Capability, named, try loader.join(label, " capability")) else null;
        var callers: []Declaration = &.{};
        if (object.get("callers")) |listed| switch (listed) {
            .null => {},
            .array => |items| {
                if (items.len == 0) return loader.fail("{s} callers must be a non-empty list", .{label});
                callers = try loader.arena.alloc(Declaration, items.len);
                for (items, callers, 0..) |item, *slot, index| {
                    slot.* = try loader.declaration(item, try std.fmt.allocPrint(loader.arena, "{s} caller {d}", .{ label, index }), true);
                }
                for (callers, 0..) |a, i| {
                    for (callers[0..i]) |b| {
                        if (a.eql(b)) return loader.fail("{s} callers repeat", .{label});
                    }
                }
                try sortDeclarations(loader.arena, callers);
            },
            else => return loader.fail("{s} callers must be a non-empty list", .{label}),
        };
        var call: ?CallSite = null;
        if (object.get("call")) |site_value| {
            const site = try loader.fields(site_value, try loader.join(label, " call"), &.{ "tag", "origin" }, &.{});
            call = .{
                .tag = try loader.string(site.get("tag").?, try loader.join(label, " call tag")),
                .origin = try loader.string(site.get("origin").?, try loader.join(label, " call origin")),
            };
        }
        const shape: ?Shape = if (object.get("shape")) |named| try loader.choice(Shape, named, try loader.join(label, " shape")) else null;
        const declared = try loader.declaration(object.get("declaration").?, try loader.join(label, " declaration"), false);
        const requirement: Requirement = .{
            .capability = capability,
            .callers = callers.len != 0,
            .call = call != null,
            .shape = shape,
            .source_pinned = declared.source_sha256 != null,
            .every_instance = signatures == null,
        };
        const allowed = for (requirements(effect)) |candidate| {
            if (std.meta.eql(candidate, requirement)) break true;
        } else false;
        if (!allowed) return loader.fail("{s} effect {s} does not allow its conditions", .{ label, @tagName(effect) });
        var policy: ?TablePolicy = null;
        if (object.get("table_policy")) |policy_value| {
            if (effect != .@"key-table-put") return loader.fail("{s} effect {s} takes no table_policy", .{ label, @tagName(effect) });
            policy = try loader.tablePolicy(policy_value, try loader.join(label, " table_policy"));
        }
        return .{
            .declaration = declared,
            .target = try loader.string(object.get("target").?, try loader.join(label, " target")),
            .signatures = signatures,
            .effect = effect,
            .reason = try loader.string(object.get("reason").?, try loader.join(label, " reason")),
            .capability = capability,
            .callers = callers,
            .call = call,
            .shape = shape,
            .table_policy = policy,
        };
    }

    fn count(loader: *Loader, value: json.Value, label: []const u8, minimum: json.Integer) Error!json.Integer {
        switch (value) {
            .integer => |integer| if (integer.order(minimum) != .lt) return integer,
            else => {},
        }
        return loader.fail("{s} must be an integer of at least {s}", .{ label, minimum.text });
    }

    fn tablePolicy(loader: *Loader, value: json.Value, label: []const u8) Error!TablePolicy {
        const object = try loader.fields(value, label, &.{ "initial_buckets", "load", "growth_factor" }, &.{});
        const load_items = switch (object.get("load").?) {
            .array => |items| items,
            else => &.{},
        };
        if (load_items.len != 2) return loader.fail("{s} load must be [numerator, denominator]", .{label});
        const one: json.Integer = .{ .negative = false, .text = "1" };
        const numerator = try loader.count(load_items[0], try loader.join(label, " load numerator"), one);
        const denominator = try loader.count(load_items[1], try loader.join(label, " load denominator"), one);
        if (numerator.order(denominator) != .lt) return loader.fail("{s} load must leave a bucket empty", .{label});
        const initial = try loader.count(object.get("initial_buckets").?, try loader.join(label, " initial_buckets"), denominator);
        const growth = try loader.count(object.get("growth_factor").?, try loader.join(label, " growth_factor"), .{ .negative = false, .text = "2" });
        return .{ .initial_buckets = initial, .load_numerator = numerator, .load_denominator = denominator, .growth_factor = growth };
    }

    fn interface(loader: *Loader, value: json.Value, label: []const u8) Error!Interface {
        const object = try loader.fields(value, label, &.{ "declaration", "target", "handle", "fields", "implementations", "reason" }, &.{});
        const declared = try loader.declaration(object.get("declaration").?, try loader.join(label, " declaration"), true);
        const entries = switch (object.get("fields").?) {
            .array => |items| items,
            else => return loader.fail("{s} fields must list {d} function pointer fields", .{ label, interface_effects.len }),
        };
        if (entries.len != interface_effects.len) return loader.fail("{s} fields must list {d} function pointer fields", .{ label, interface_effects.len });
        var members: [interface_effects.len]InterfaceField = undefined;
        for (entries, &members, interface_effects, 0..) |entry, *slot, expected, index| {
            const field_label = try std.fmt.allocPrint(loader.arena, "{s} field {d}", .{ label, index });
            const member = try loader.fields(entry, field_label, &.{ "name", "signature", "effect" }, &.{});
            const signature_text = try loader.signatureText(member.get("signature").?, try loader.join(field_label, " signature"));
            const effect = try loader.choice(InterfaceEffect, member.get("effect").?, try loader.join(field_label, " effect"));
            if (effect != expected) return loader.fail("{s} must have effect {s}", .{ field_label, @tagName(expected) });
            slot.* = .{
                .name = try loader.string(member.get("name").?, try loader.join(field_label, " name")),
                .pointer_type = try loader.join("*const ", signature_text),
                .effect = effect,
            };
        }
        const listed = switch (object.get("implementations").?) {
            .array => |items| items,
            else => &.{},
        };
        if (listed.len == 0) return loader.fail("{s} implementations must be a non-empty list", .{label});
        const implementations = try loader.arena.alloc(Implementation, listed.len);
        for (listed, implementations, 0..) |entry, *slot, index| {
            const item_label = try std.fmt.allocPrint(loader.arena, "{s} implementation {d}", .{ label, index });
            const item = try loader.fields(entry, item_label, &.{ "declaration", "target", "context", "reason" }, &.{});
            const pinned = try loader.declaration(item.get("declaration").?, try loader.join(item_label, " declaration"), true);
            if (std.mem.eql(u8, pinned.source, declared.source) and std.mem.eql(u8, pinned.qualified_name, declared.qualified_name))
                return loader.fail("{s} names the interface itself", .{item_label});
            slot.* = .{
                .declaration = pinned,
                .target = try loader.string(item.get("target").?, try loader.join(item_label, " target")),
                .context = try loader.choice(ImplementationContext, item.get("context").?, try loader.join(item_label, " context")),
                .reason = try loader.string(item.get("reason").?, try loader.join(item_label, " reason")),
            };
        }
        for (implementations, 0..) |a, i| {
            for (implementations[0..i]) |b| {
                if (a.declaration.eql(b.declaration) and std.mem.eql(u8, a.target, b.target))
                    return loader.fail("{s} declares an implementation twice", .{label});
            }
        }
        return .{
            .declaration = declared,
            .target = try loader.string(object.get("target").?, try loader.join(label, " target")),
            .handle = try loader.string(object.get("handle").?, try loader.join(label, " handle")),
            .fields = members,
            .implementations = implementations,
            .reason = try loader.string(object.get("reason").?, try loader.join(label, " reason")),
        };
    }

    fn spanAnchor(loader: *Loader, value: json.Value, label: []const u8) Error!SpanAnchor {
        const object = try loader.fields(value, label, &.{ "source", "source_sha256", "target", "reason" }, &.{});
        return .{
            .source = try loader.moduleFile(object.get("source").?, try loader.join(label, " source")),
            .source_sha256 = try loader.digest(object.get("source_sha256").?, try loader.join(label, " source_sha256")),
            .target = try loader.string(object.get("target").?, try loader.join(label, " target")),
            .reason = try loader.string(object.get("reason").?, try loader.join(label, " reason")),
        };
    }
};

fn lessText(_: void, a: []const u8, b: []const u8) bool {
    return std.mem.order(u8, a, b) == .lt;
}

fn isModuleFile(text: []const u8) bool {
    const colon = std.mem.indexOfScalar(u8, text, ':') orelse return false;
    if (colon + 1 == text.len or std.mem.indexOfScalar(u8, text[colon + 1 ..], ':') != null) return false;
    const module = text[0..colon];
    if (std.mem.eql(u8, module, "root") or std.mem.eql(u8, module, "std")) return true;
    if (!std.mem.startsWith(u8, module, "dep/")) return false;
    var parts = std.mem.splitScalar(u8, module["dep/".len..], '/');
    while (parts.next()) |part| {
        if (part.len == 0) return false;
        for (part) |byte| switch (byte) {
            'A'...'Z', 'a'...'z', '0'...'9', '_', '-' => {},
            else => return false,
        };
    }
    return true;
}

/// Python's str.strip() of WTF-8 text.
fn strip(text: []const u8) []const u8 {
    var start: usize = 0;
    while (start < text.len) {
        const point = decode(text[start..]);
        if (!types.isSpace(point.value)) break;
        start += point.len;
    }
    var end = text.len;
    while (end > start) {
        var begin = end - 1;
        while (begin > start and text[begin] & 0xc0 == 0x80) begin -= 1;
        if (!types.isSpace(decode(text[begin..end]).value)) break;
        end = begin;
    }
    return text[start..end];
}

const CodePoint = struct { value: u21, len: u3 };

fn decode(bytes: []const u8) CodePoint {
    const len = std.unicode.utf8ByteSequenceLength(bytes[0]) catch unreachable;
    const value: u21 = switch (len) {
        1 => bytes[0],
        2 => std.unicode.utf8Decode2(bytes[0..2].*) catch unreachable,
        3 => std.unicode.utf8Decode3AllowSurrogateHalf(bytes[0..3].*) catch unreachable,
        4 => std.unicode.utf8Decode4(bytes[0..4].*) catch unreachable,
        else => unreachable,
    };
    return .{ .value = value, .len = len };
}

fn removeNoinline(signature: []const u8) []const u8 {
    return if (std.mem.startsWith(u8, signature, "noinline ")) signature["noinline ".len..] else signature;
}

/// The reference's signature_result: the text after the parameter list and
/// one space, or null when the signature does not have that form.
pub fn signatureResult(signature: []const u8) ?[]const u8 {
    const text = removeNoinline(signature);
    if (!std.mem.startsWith(u8, text, "fn (")) return null;
    var depth: usize = 0;
    for (text[3..], 3..) |byte, index| {
        if (byte == '(') {
            depth += 1;
        } else if (byte == ')') {
            depth -= 1;
            if (depth == 0) return if (index + 1 < text.len and text[index + 1] == ' ') text[index + 2 ..] else null;
        }
    }
    return null;
}

/// The reference's signature_parameters: the stripped parameter types at
/// bracket depth zero, or null when the list does not parse.
pub fn signatureParameters(arena: Allocator, signature: []const u8) Allocator.Error!?[]const []const u8 {
    const text = removeNoinline(signature);
    if (!std.mem.startsWith(u8, text, "fn (")) return null;
    var parameters: std.ArrayList([]const u8) = .empty;
    var depth: usize = 0;
    var start: usize = 4;
    for (text[4..], 4..) |byte, index| switch (byte) {
        '(', '[', '{' => depth += 1,
        ')', ']', '}' => {
            if (depth == 0) {
                if (byte != ')') return null;
                const last = strip(text[start..index]);
                if (last.len != 0) {
                    try parameters.append(arena, last);
                } else if (parameters.items.len != 0) return null;
                return parameters.items;
            }
            depth -= 1;
        },
        ',' => if (depth == 0) {
            const parameter = strip(text[start..index]);
            if (parameter.len == 0) return null;
            try parameters.append(arena, parameter);
            start = index + 1;
        },
        else => {},
    };
    return null;
}

fn sortDeclarations(arena: Allocator, declarations: []Declaration) Allocator.Error!void {
    const Keyed = struct { text: []const u8, declaration: Declaration };
    const keyed = try arena.alloc(Keyed, declarations.len);
    for (keyed, declarations) |*slot, item| {
        var out: Writer.Allocating = .init(arena);
        writeDeclaration(&out.writer, item) catch return error.OutOfMemory;
        slot.* = .{ .text = out.written(), .declaration = item };
    }
    std.mem.sort(Keyed, keyed, {}, struct {
        fn less(_: void, a: Keyed, b: Keyed) bool {
            return std.mem.order(u8, a.text, b.text) == .lt;
        }
    }.less);
    for (declarations, keyed) |*slot, item| slot.* = item.declaration;
}

fn writeOptionalString(w: *Writer, text: ?[]const u8) Writer.Error!void {
    if (text) |present| try pyjson.writeString(w, present) else try w.writeAll("null");
}

fn writeDeclaration(w: *Writer, d: Declaration) Writer.Error!void {
    try w.writeAll("{\"declaration_sha256\":");
    try pyjson.writeString(w, d.declaration_sha256);
    try w.writeAll(",\"qualified_name\":");
    try pyjson.writeString(w, d.qualified_name);
    try w.writeAll(",\"source\":");
    try pyjson.writeString(w, d.source);
    try w.writeAll(",\"source_sha256\":");
    try writeOptionalString(w, d.source_sha256);
    try w.writeByte('}');
}

/// The canonical JSON of the set that parity/contract_digest.py writes for
/// the reference's loaded contracts: json.dumps with sorted keys, compact
/// separators and ASCII escapes.
pub fn writeCanonical(set: Set, w: *Writer) Writer.Error!void {
    try w.writeAll("{\"contracts\":[");
    for (set.contracts, 0..) |c, index| {
        if (index != 0) try w.writeByte(',');
        try w.writeAll("{\"call\":");
        if (c.call) |site| {
            try w.writeAll("{\"origin\":");
            try pyjson.writeString(w, site.origin);
            try w.writeAll(",\"tag\":");
            try pyjson.writeString(w, site.tag);
            try w.writeByte('}');
        } else try w.writeAll("null");
        try w.writeAll(",\"callers\":[");
        for (c.callers, 0..) |caller, i| {
            if (i != 0) try w.writeByte(',');
            try writeDeclaration(w, caller);
        }
        try w.writeAll("],\"capability\":");
        try writeOptionalString(w, if (c.capability) |named| @tagName(named) else null);
        try w.writeAll(",\"declaration\":");
        try writeDeclaration(w, c.declaration);
        try w.writeAll(",\"effect\":");
        try pyjson.writeString(w, @tagName(c.effect));
        try w.writeAll(",\"reason\":");
        try pyjson.writeString(w, c.reason);
        try w.writeAll(",\"shape\":");
        try writeOptionalString(w, if (c.shape) |named| @tagName(named) else null);
        try w.writeAll(",\"signatures\":");
        if (c.signatures) |signatures| {
            try w.writeByte('[');
            for (signatures, 0..) |signature, i| {
                if (i != 0) try w.writeByte(',');
                try pyjson.writeString(w, signature);
            }
            try w.writeByte(']');
        } else try w.writeAll("null");
        try w.writeAll(",\"table_policy\":");
        if (c.table_policy) |policy| {
            try w.print("{{\"growth_factor\":{s},\"initial_buckets\":{s},\"load\":[{s},{s}]}}", .{ policy.growth_factor.text, policy.initial_buckets.text, policy.load_numerator.text, policy.load_denominator.text });
        } else try w.writeAll("null");
        try w.writeAll(",\"target\":");
        try pyjson.writeString(w, c.target);
        try w.writeByte('}');
    }
    try w.writeAll("],\"interfaces\":[");
    for (set.interfaces, 0..) |interface, index| {
        if (index != 0) try w.writeByte(',');
        try w.writeAll("{\"declaration\":");
        try writeDeclaration(w, interface.declaration);
        try w.writeAll(",\"fields\":[");
        for (interface.fields, 0..) |field, i| {
            if (i != 0) try w.writeByte(',');
            try w.writeAll("{\"effect\":");
            try pyjson.writeString(w, @tagName(field.effect));
            try w.print(",\"index\":{d},\"name\":", .{i});
            try pyjson.writeString(w, field.name);
            try w.writeAll(",\"pointer_type\":");
            try pyjson.writeString(w, field.pointer_type);
            try w.writeByte('}');
        }
        try w.writeAll("],\"handle\":");
        try pyjson.writeString(w, interface.handle);
        try w.writeAll(",\"implementations\":[");
        for (interface.implementations, 0..) |implementation, i| {
            if (i != 0) try w.writeByte(',');
            try w.writeAll("{\"context\":");
            try pyjson.writeString(w, @tagName(implementation.context));
            try w.writeAll(",\"declaration\":");
            try writeDeclaration(w, implementation.declaration);
            try w.writeAll(",\"reason\":");
            try pyjson.writeString(w, implementation.reason);
            try w.writeAll(",\"target\":");
            try pyjson.writeString(w, implementation.target);
            try w.writeByte('}');
        }
        try w.writeAll("],\"reason\":");
        try pyjson.writeString(w, interface.reason);
        try w.writeAll(",\"target\":");
        try pyjson.writeString(w, interface.target);
        try w.writeByte('}');
    }
    try w.writeAll("],\"span_anchors\":[");
    for (set.span_anchors, 0..) |anchor, index| {
        if (index != 0) try w.writeByte(',');
        try w.writeAll("{\"reason\":");
        try pyjson.writeString(w, anchor.reason);
        try w.writeAll(",\"source\":");
        try pyjson.writeString(w, anchor.source);
        try w.writeAll(",\"source_sha256\":");
        try pyjson.writeString(w, anchor.source_sha256);
        try w.writeAll(",\"target\":");
        try pyjson.writeString(w, anchor.target);
        try w.writeByte('}');
    }
    try w.writeAll("]}");
}

/// SHA-256 of writeCanonical, in lowercase hex.
pub fn digest(set: Set, scratch: Allocator) Allocator.Error![Sha256.digest_length * 2]u8 {
    var out: Writer.Allocating = .init(scratch);
    defer out.deinit();
    writeCanonical(set, &out.writer) catch return error.OutOfMemory;
    var hash: [Sha256.digest_length]u8 = undefined;
    Sha256.hash(out.written(), &hash, .{});
    return std.fmt.bytesToHex(hash, .lower);
}

test "the embedded contracts load" {
    var arena: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena.deinit();
    var diagnostic: Diagnostic = .{};
    const set = embedded(arena.allocator(), &diagnostic) catch |err| {
        std.debug.print("{s}\n", .{diagnostic.message});
        return err;
    };
    try std.testing.expect(set.contracts.len != 0);
    try std.testing.expectEqual(@as(usize, 1), set.interfaces.len);
}

test "signatures parse as the reference parses them" {
    var arena: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena.deinit();
    const a = arena.allocator();
    try std.testing.expectEqualStrings("?u32", signatureResult("fn (*const T, []const u8) ?u32").?);
    try std.testing.expectEqualStrings("", signatureResult("fn () ").?);
    try std.testing.expectEqual(@as(?[]const u8, null), signatureResult("fn ()void"));
    const parameters = (try signatureParameters(a, "noinline fn ( a ,\u{3000}struct { x: u8, y: u8 } ) void")).?;
    try std.testing.expectEqual(@as(usize, 2), parameters.len);
    try std.testing.expectEqualStrings("struct { x: u8, y: u8 }", parameters[1]);
    try std.testing.expectEqual(@as(?[]const []const u8, null), try signatureParameters(a, "fn (a,) void"));
    try std.testing.expectEqual(@as(?[]const []const u8, null), try signatureParameters(a, "fn (a]) void"));
    try std.testing.expect(isModuleFile("dep/stdx:btree/map.zig"));
    try std.testing.expect(!isModuleFile("dep/:x.zig"));
    try std.testing.expect(!isModuleFile("std:a:b"));
}
