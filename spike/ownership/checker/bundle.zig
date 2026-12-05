//! Capture bundles as the reference tools write them: a directory with
//! manifest.json and one SHA256.jsonl.zst file per export, named by the
//! SHA-256 of the uncompressed export. An export is accepted only when the
//! manifest names its digest in an "export_sha256" member and the
//! decompressed bytes hash to that digest, as the reference's restore_export
//! checks.

const std = @import("std");
const Allocator = std.mem.Allocator;
const Io = std.Io;

const facts = @import("facts.zig");
const jsonl = @import("facts/jsonl.zig");

pub const Error = error{
    /// The manifest is missing, malformed, or does not name the digest.
    BadManifest,
    /// The compressed export is corrupt, or its window exceeds the decoder's.
    BadCompression,
    /// The decompressed export hashes to another digest than its name.
    DigestMismatch,
} || jsonl.Error || Allocator.Error;

pub const Problem = struct {
    detail: []const u8 = "",
};

/// The digests of the exports the manifest lists.
pub fn manifestDigests(gpa: Allocator, io: Io, directory: []const u8, problem: *Problem) Error![]const []const u8 {
    var arena: std.heap.ArenaAllocator = .init(gpa);
    defer arena.deinit();
    const path = try std.fs.path.join(arena.allocator(), &.{ directory, "manifest.json" });
    const text = Io.Dir.cwd().readFileAlloc(io, path, arena.allocator(), .limited(1 << 28)) catch |err| {
        problem.detail = @errorName(err);
        return error.BadManifest;
    };
    const root = std.json.parseFromSliceLeaky(std.json.Value, arena.allocator(), text, .{}) catch |err| switch (err) {
        error.OutOfMemory => return error.OutOfMemory,
        else => {
            problem.detail = @errorName(err);
            return error.BadManifest;
        },
    };
    var digests: std.ArrayList([]const u8) = .empty;
    errdefer {
        for (digests.items) |digest| gpa.free(digest);
        digests.deinit(gpa);
    }
    try collect(gpa, root, &digests);
    return digests.toOwnedSlice(gpa);
}

fn collect(gpa: Allocator, value: std.json.Value, digests: *std.ArrayList([]const u8)) Allocator.Error!void {
    switch (value) {
        .array => |items| for (items.items) |item| try collect(gpa, item, digests),
        .object => |members| for (members.keys(), members.values()) |key, member| {
            if (std.mem.eql(u8, key, "export_sha256") and member == .string and isSha256(member.string)) {
                try digests.append(gpa, try gpa.dupe(u8, member.string));
            } else try collect(gpa, member, digests);
        },
        else => {},
    }
}

fn isSha256(text: []const u8) bool {
    if (text.len != 64) return false;
    for (text) |c| if (!std.ascii.isDigit(c) and !(c >= 'a' and c <= 'f')) return false;
    return true;
}

/// Reads the export digest from a bundle. The caller owns the facts.
pub fn read(gpa: Allocator, io: Io, directory: []const u8, digest: []const u8, diagnostic: *jsonl.Diagnostic, problem: *Problem) (Error || Io.File.OpenError)!facts.Facts {
    const listed = try manifestDigests(gpa, io, directory, problem);
    defer {
        for (listed) |item| gpa.free(item);
        gpa.free(listed);
    }
    for (listed) |item| {
        if (std.mem.eql(u8, item, digest)) break;
    } else {
        problem.detail = "the manifest does not list the export";
        return error.BadManifest;
    }
    var name_buffer: [80]u8 = undefined;
    const name = std.fmt.bufPrint(&name_buffer, "{s}.jsonl.zst", .{digest}) catch return error.BadManifest;
    const path = try std.fs.path.join(gpa, &.{ directory, name });
    defer gpa.free(path);
    const file = try Io.Dir.cwd().openFile(io, path, .{});
    defer file.close(io);

    var read_buffer: [1 << 16]u8 = undefined;
    var file_reader = file.reader(io, &read_buffer);
    const window = try gpa.alloc(u8, std.compress.zstd.default_window_len + std.compress.zstd.block_size_max);
    defer gpa.free(window);
    var decompress: std.compress.zstd.Decompress = .init(&file_reader.interface, window, .{});
    var export_facts = jsonl.read(gpa, &decompress.reader, diagnostic) catch |err| switch (err) {
        error.ReadFailed => {
            if (decompress.err) |cause| {
                problem.detail = @errorName(cause);
                return error.BadCompression;
            }
            return error.ReadFailed;
        },
        else => |other| return other,
    };
    errdefer export_facts.deinit();
    const actual = std.fmt.bytesToHex(export_facts.export_sha256, .lower);
    if (!std.mem.eql(u8, &actual, digest)) {
        problem.detail = "decompressed export digest differs from the manifest";
        return error.DigestMismatch;
    }
    return export_facts;
}
