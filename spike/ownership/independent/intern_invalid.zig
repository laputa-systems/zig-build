//! Symbol table for a tiny language: intern keywords and identifiers in a
//! stdx.intern.Pool, look them up, and report one name.
const std = @import("std");
const stdx = @import("stdx");

const Pool = stdx.intern.Pool;

const keywords = [_][]const u8{ "fn", "const", "var", "return", "if", "else", "while", "for" };

pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer std.debug.assert(debug.deinit() == .ok);
    const gpa = debug.allocator();

    var pool: Pool = .init;
    errdefer pool.deinit(gpa);

    var keyword_ids: [keywords.len]u32 = undefined;
    for (keywords, &keyword_ids) |word, *id| id.* = try pool.intern(gpa, word);

    // Grow the pool well past one chunk and past the first table sizes.
    var buf: [32]u8 = undefined;
    for (0..3000) |i| {
        const name = try std.fmt.bufPrint(&buf, "ident_{d}", .{i});
        _ = try pool.intern(gpa, name);
    }

    // Interning an existing name returns its id; unknown names are absent.
    for (keywords, keyword_ids) |word, id| {
        if ((try pool.intern(gpa, word)) != id) return error.Mismatch;
        if (pool.lookup(word) != id) return error.Mismatch;
    }
    if (pool.lookup("ident_3000") != null) return error.Mismatch;
    if (pool.count() != keywords.len + 3000) return error.Mismatch;

    const return_id = pool.lookup("return") orelse return error.Missing;
    const return_name = pool.get(return_id);
    const total = pool.count();

    pool.deinit(gpa);

    const intact = std.mem.eql(u8, return_name, "return");
    if (!intact) @panic("interned name changed");
    std.debug.print("interned={d} name={s}\n", .{ total, return_name });
}
