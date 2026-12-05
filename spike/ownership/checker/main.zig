const std = @import("std");
const Io = std.Io;
const Allocator = std.mem.Allocator;
const Sha256 = std.crypto.hash.sha2.Sha256;

const checker = @import("ownership_checker");
const facts = checker.facts;
const jsonl = checker.jsonl;
const canonical = checker.canonical;

const usage =
    \\usage: ownership-checker facts [--canonical | --functions | --function=NAME] EXPORT
    \\       ownership-checker check (--export FILE | --bundle DIR --digest SHA256)
    \\                               (--root ID... | --all-roots) [--mode default|strict]
    \\                               [--budget N] [--alternatives K] [--trace 0|1|2]
    \\       ownership-checker families
    \\
    \\facts prints the export's facts digest as "facts HEX".
    \\  --canonical      print the canonical facts serialization instead
    \\  --functions      also print "function NAME HEX" for every function
    \\  --function=NAME  print the canonical block of one function
    \\check prints, for each root in export order, the reference's result as
    \\  canonical JSON on one line; --trace 1 precedes it with one JSON line per
    \\  unknown reason, violation, select and budget event, --trace 2 also with
    \\  the state digest after every instruction. --bundle reads the export
    \\  SHA256 of a capture bundle and verifies it against the manifest.
    \\  Defaults: --mode default --budget 2000000 --alternatives 4 --trace 0.
    \\families prints the tag to family table and the ported families as JSON.
    \\Example: ownership-checker check --export facts.jsonl --all-roots --trace 1
    \\Exit status: 0 done, 1 rejected export, 2 usage or I/O failure.
    \\
;

pub fn main(init: std.process.Init) !u8 {
    const gpa = init.gpa;
    const io = init.io;
    const args = try init.minimal.args.toSlice(init.arena.allocator());

    var stderr_buffer: [1024]u8 = undefined;
    var stderr_writer = Io.File.stderr().writer(io, &stderr_buffer);
    const stderr = &stderr_writer.interface;
    defer stderr.flush() catch {};

    var stdout_buffer: [1 << 16]u8 = undefined;
    var stdout_writer = Io.File.stdout().writer(io, &stdout_buffer);
    const stdout = &stdout_writer.interface;

    if (args.len < 2) {
        try stderr.writeAll(usage);
        return 2;
    }
    const command = args[1];
    const rest = args[2..];
    const status: u8 = if (std.mem.eql(u8, command, "-h") or std.mem.eql(u8, command, "--help")) blk: {
        try stdout.writeAll(usage);
        break :blk 0;
    } else if (std.mem.eql(u8, command, "facts"))
        try factsCommand(gpa, io, rest, stdout, stderr)
    else if (std.mem.eql(u8, command, "check"))
        try checkCommand(gpa, io, rest, stdout, stderr)
    else if (std.mem.eql(u8, command, "families") and rest.len == 0) blk: {
        try checker.families.writeJson(stdout);
        break :blk 0;
    } else blk: {
        try stderr.writeAll(usage);
        break :blk 2;
    };
    try stdout.flush();
    return status;
}

const FactsMode = union(enum) {
    digest,
    functions,
    canonical,
    function: []const u8,
};

fn factsCommand(gpa: Allocator, io: Io, args: []const [:0]const u8, stdout: *Io.Writer, stderr: *Io.Writer) !u8 {
    var mode: FactsMode = .digest;
    var path: ?[]const u8 = null;
    for (args) |arg| {
        if (std.mem.eql(u8, arg, "--canonical")) {
            mode = .canonical;
        } else if (std.mem.eql(u8, arg, "--functions")) {
            mode = .functions;
        } else if (std.mem.startsWith(u8, arg, "--function=")) {
            mode = .{ .function = arg["--function=".len..] };
        } else if (std.mem.startsWith(u8, arg, "-") or path != null) {
            try stderr.writeAll(usage);
            return 2;
        } else {
            path = arg;
        }
    }
    const export_path = path orelse {
        try stderr.writeAll(usage);
        return 2;
    };
    var export_facts = switch (try readExport(gpa, io, .{ .file = export_path }, stderr)) {
        .facts => |read| read,
        .failed => |status| return status,
    };
    defer export_facts.deinit();

    switch (mode) {
        .canonical => try canonical.write(gpa, &export_facts, stdout),
        .function => |name| {
            var buffer: facts.FunctionNameBuffer = undefined;
            for (export_facts.functions) |function| {
                if (std.mem.eql(u8, export_facts.functionName(function, &buffer), name)) {
                    try canonical.writeFunction(gpa, &export_facts, function, stdout);
                    break;
                }
            } else {
                try stderr.print("ownership-checker: no function {s}\n", .{name});
                return 2;
            }
        },
        .digest, .functions => try writeDigests(gpa, &export_facts, mode == .functions, stdout),
    }
    return 0;
}

const Source = union(enum) {
    file: []const u8,
    bundle: struct { directory: []const u8, digest: []const u8 },
};

const Loaded = union(enum) {
    facts: facts.Facts,
    /// The exit status after the reason was reported.
    failed: u8,
};

fn readExport(gpa: Allocator, io: Io, source: Source, stderr: *Io.Writer) !Loaded {
    var diagnostic: jsonl.Diagnostic = .{};
    const label = switch (source) {
        .file => |path| path,
        .bundle => |b| b.digest,
    };
    const result = switch (source) {
        .file => |path| readFile(gpa, io, path, &diagnostic),
        .bundle => |b| blk: {
            var problem: checker.bundle.Problem = .{};
            break :blk checker.bundle.read(gpa, io, b.directory, b.digest, &diagnostic, &problem) catch |err| switch (err) {
                error.BadManifest, error.BadCompression, error.DigestMismatch => {
                    try stderr.print("ownership-checker: {s}: {t}: {s}\n", .{ b.directory, err, problem.detail });
                    return .{ .failed = 2 };
                },
                else => |other| other,
            };
        },
    };
    return .{ .facts = result catch |err| switch (err) {
        error.InvalidExport => {
            try stderr.print("rejected: {s}:{d}: {t}", .{ label, diagnostic.line, diagnostic.reason });
            if (diagnostic.field.len != 0) try stderr.print(" ({s})", .{diagnostic.field});
            try stderr.writeAll("\n");
            return .{ .failed = 1 };
        },
        error.OutOfMemory => return error.OutOfMemory,
        else => {
            try stderr.print("ownership-checker: {s}: {t}\n", .{ label, err });
            return .{ .failed = 2 };
        },
    } };
}

fn readFile(gpa: Allocator, io: Io, path: []const u8, diagnostic: *jsonl.Diagnostic) !facts.Facts {
    const file = try Io.Dir.cwd().openFile(io, path, .{});
    defer file.close(io);
    var read_buffer: [1 << 16]u8 = undefined;
    var file_reader = file.reader(io, &read_buffer);
    return jsonl.read(gpa, &file_reader.interface, diagnostic) catch |err| switch (err) {
        error.ReadFailed => return file_reader.err.?,
        else => |other| return other,
    };
}

fn checkCommand(gpa: Allocator, io: Io, args: []const [:0]const u8, stdout: *Io.Writer, stderr: *Io.Writer) !u8 {
    var export_path: ?[]const u8 = null;
    var bundle_directory: ?[]const u8 = null;
    var digest: ?[]const u8 = null;
    var roots: std.ArrayList([]const u8) = .empty;
    defer roots.deinit(gpa);
    var all_roots = false;
    var options: checker.control.Options = .{};
    var i: usize = 0;
    while (i < args.len) : (i += 1) {
        const arg = args[i];
        if (std.mem.eql(u8, arg, "--all-roots")) {
            all_roots = true;
            continue;
        }
        if (i + 1 >= args.len) {
            try stderr.writeAll(usage);
            return 2;
        }
        const value = args[i + 1];
        i += 1;
        if (std.mem.eql(u8, arg, "--export")) {
            export_path = value;
        } else if (std.mem.eql(u8, arg, "--bundle")) {
            bundle_directory = value;
        } else if (std.mem.eql(u8, arg, "--digest")) {
            digest = value;
        } else if (std.mem.eql(u8, arg, "--root")) {
            try roots.append(gpa, value);
        } else if (std.mem.eql(u8, arg, "--mode")) {
            if (std.mem.eql(u8, value, "default")) {
                options.strict = false;
            } else if (std.mem.eql(u8, value, "strict")) {
                options.strict = true;
            } else return usageError(stderr);
        } else if (std.mem.eql(u8, arg, "--budget")) {
            options.visit_budget = std.fmt.parseInt(u64, value, 10) catch return usageError(stderr);
        } else if (std.mem.eql(u8, arg, "--alternatives")) {
            options.alternatives = std.fmt.parseInt(usize, value, 10) catch return usageError(stderr);
        } else if (std.mem.eql(u8, arg, "--trace")) {
            const level = std.fmt.parseInt(u2, value, 10) catch return usageError(stderr);
            options.trace = std.enums.fromInt(checker.control.Trace, level) orelse return usageError(stderr);
        } else return usageError(stderr);
    }
    const source: Source = if (export_path) |path| blk: {
        if (bundle_directory != null or digest != null) return usageError(stderr);
        break :blk .{ .file = path };
    } else if (bundle_directory) |directory| .{ .bundle = .{
        .directory = directory,
        .digest = digest orelse return usageError(stderr),
    } } else return usageError(stderr);
    if (all_roots == (roots.items.len != 0)) return usageError(stderr);

    var export_facts = switch (try readExport(gpa, io, source, stderr)) {
        .facts => |read| read,
        .failed => |status| return status,
    };
    defer export_facts.deinit();

    var selected: std.ArrayList(u32) = .empty;
    defer selected.deinit(gpa);
    var buffer: facts.FunctionNameBuffer = undefined;
    if (all_roots) {
        for (0..export_facts.functions.len) |index| try selected.append(gpa, @intCast(index));
    } else for (roots.items) |name| {
        for (export_facts.functions, 0..) |function, index| {
            if (std.mem.eql(u8, export_facts.functionName(function, &buffer), name)) {
                try selected.append(gpa, @intCast(index));
                break;
            }
        } else {
            try stderr.print("ownership-checker: no function {s}\n", .{name});
            return 2;
        }
    }

    var tables = try checker.value.Tables.init(gpa, &export_facts);
    defer tables.deinit();
    var run = checker.control.Checker.init(gpa, &tables, options, stdout);
    defer run.deinit();
    for (selected.items) |root| {
        const result = try run.check(root);
        try result.writeJson(&tables, stdout);
        try stdout.writeByte('\n');
    }
    return 0;
}

fn usageError(stderr: *Io.Writer) !u8 {
    try stderr.writeAll(usage);
    return 2;
}

fn writeDigests(gpa: Allocator, export_facts: *const facts.Facts, per_function: bool, out: *Io.Writer) !void {
    var total: Sha256 = .init(.{});
    var block: Io.Writer.Allocating = .init(gpa);
    defer block.deinit();
    try canonical.writeHeader(export_facts, &block.writer);
    total.update(block.written());

    var lines: Io.Writer.Allocating = .init(gpa);
    defer lines.deinit();
    var buffer: facts.FunctionNameBuffer = undefined;
    for (export_facts.functions) |function| {
        block.clearRetainingCapacity();
        try canonical.writeFunction(gpa, export_facts, function, &block.writer);
        total.update(block.written());
        if (per_function) {
            var function_digest: [Sha256.digest_length]u8 = undefined;
            Sha256.hash(block.written(), &function_digest, .{});
            try lines.writer.print("function {s} {s}\n", .{ export_facts.functionName(function, &buffer), std.fmt.bytesToHex(function_digest, .lower) });
        }
    }
    try out.print("facts {s}\n", .{std.fmt.bytesToHex(total.finalResult(), .lower)});
    try out.writeAll(lines.written());
}
