const std = @import("std");
const Io = std.Io;
const Allocator = std.mem.Allocator;
const Sha256 = std.crypto.hash.sha2.Sha256;

const checker = @import("ownership_checker");
const facts = checker.facts;
const jsonl = checker.jsonl;
const canonical = checker.canonical;

const usage =
    \\usage: ownership-facts [-h | --help] [--canonical | --functions | --function=NAME] EXPORT
    \\
    \\Reads an ownership export and prints its facts digest as `facts HEX`.
    \\  --canonical      print the canonical facts serialization instead
    \\  --functions      also print `function NAME HEX` for every function
    \\  --function=NAME  print the canonical block of one function
    \\Example: ownership-facts --functions .work/tmp/exports/case/facts.jsonl
    \\Exit status: 0 accepted, 1 rejected export, 2 usage or I/O failure.
    \\
;

const Mode = union(enum) {
    digest,
    functions,
    canonical,
    function: []const u8,
};

pub fn main(init: std.process.Init) !u8 {
    const gpa = init.gpa;
    const io = init.io;
    const args = try init.minimal.args.toSlice(init.arena.allocator());

    var stderr_buffer: [1024]u8 = undefined;
    var stderr_writer = Io.File.stderr().writer(io, &stderr_buffer);
    const stderr = &stderr_writer.interface;
    defer stderr.flush() catch {};

    var mode: Mode = .digest;
    var path: ?[]const u8 = null;
    for (args[1..]) |arg| {
        if (std.mem.eql(u8, arg, "-h") or std.mem.eql(u8, arg, "--help")) {
            try Io.File.stdout().writeStreamingAll(io, usage);
            return 0;
        } else if (std.mem.eql(u8, arg, "--canonical")) {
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

    const file = Io.Dir.cwd().openFile(io, export_path, .{}) catch |err| {
        try stderr.print("ownership-facts: {s}: {t}\n", .{ export_path, err });
        return 2;
    };
    defer file.close(io);
    var read_buffer: [1 << 16]u8 = undefined;
    var file_reader = file.reader(io, &read_buffer);
    var diagnostic: jsonl.Diagnostic = .{};
    var export_facts = jsonl.read(gpa, &file_reader.interface, &diagnostic) catch |err| switch (err) {
        error.InvalidExport => {
            try stderr.print("rejected: {s}:{d}: {t}", .{ export_path, diagnostic.line, diagnostic.reason });
            if (diagnostic.field.len != 0) try stderr.print(" ({s})", .{diagnostic.field});
            try stderr.writeAll("\n");
            return 1;
        },
        error.ReadFailed => {
            try stderr.print("ownership-facts: {s}: {t}\n", .{ export_path, file_reader.err.? });
            return 2;
        },
        error.OutOfMemory => return error.OutOfMemory,
    };
    defer export_facts.deinit();

    var stdout_buffer: [1 << 16]u8 = undefined;
    var stdout_writer = Io.File.stdout().writer(io, &stdout_buffer);
    const stdout = &stdout_writer.interface;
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
                try stderr.print("ownership-facts: no function {s}\n", .{name});
                return 2;
            }
        },
        .digest, .functions => try writeDigests(gpa, &export_facts, mode == .functions, stdout),
    }
    try stdout.flush();
    return 0;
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
