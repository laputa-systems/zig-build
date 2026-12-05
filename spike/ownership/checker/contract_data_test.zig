//! The contract data compiled into the library must be the JSON files under
//! spike/ownership/contracts byte for byte; regenerate contracts/files.zig
//! with checker/parity/gen_contract_data.py after editing them.

const std = @import("std");
const Io = std.Io;
const options = @import("contract_data_options");
const files = @import("ownership_checker").contracts.files.files;

test "the embedded contract files are the contract JSON files" {
    const io = std.testing.io;
    const gpa = std.testing.allocator;
    var directory = try Io.Dir.cwd().openDir(io, options.directory, .{ .iterate = true });
    defer directory.close(io);
    var names: std.ArrayList([]const u8) = .empty;
    defer {
        for (names.items) |name| gpa.free(name);
        names.deinit(gpa);
    }
    var entries = directory.iterate();
    while (try entries.next(io)) |entry| {
        if (entry.kind != .file or !std.mem.endsWith(u8, entry.name, ".json")) continue;
        try names.append(gpa, try gpa.dupe(u8, entry.name));
    }
    std.mem.sort([]const u8, names.items, {}, struct {
        fn less(_: void, a: []const u8, b: []const u8) bool {
            return std.mem.order(u8, a, b) == .lt;
        }
    }.less);
    try std.testing.expectEqual(names.items.len, files.len);
    for (names.items, files) |name, embedded| {
        try std.testing.expectEqualStrings(name, embedded.name);
        const text = try directory.readFileAlloc(io, name, gpa, .limited(1 << 24));
        defer gpa.free(text);
        try std.testing.expectEqualStrings(text, embedded.text);
    }
}
