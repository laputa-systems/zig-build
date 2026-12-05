//! Deduplicating tables that hand out dense ids. Id values follow insertion
//! order and carry no meaning; compare the stored values instead.

const std = @import("std");
const Allocator = std.mem.Allocator;

/// Byte strings, copied into `arena` on first insertion.
pub fn Strings(comptime Id: type) type {
    return struct {
        const Self = @This();

        map: std.StringArrayHashMapUnmanaged(void) = .empty,

        pub fn deinit(self: *Self, gpa: Allocator) void {
            self.map.deinit(gpa);
            self.* = undefined;
        }

        pub fn intern(self: *Self, gpa: Allocator, arena: Allocator, bytes: []const u8) Allocator.Error!Id {
            const entry = try self.map.getOrPut(gpa, bytes);
            if (!entry.found_existing) {
                entry.key_ptr.* = arena.dupe(u8, bytes) catch |err| {
                    self.map.swapRemoveAt(entry.index);
                    return err;
                };
            }
            return @enumFromInt(entry.index);
        }

        pub fn get(self: *const Self, id: Id) []const u8 {
            return self.map.keys()[@intFromEnum(id)];
        }

        /// The table's strings, indexed by id. Borrowed until the next `intern`.
        pub fn slice(self: *const Self) []const []const u8 {
            return self.map.keys();
        }
    };
}

/// Fixed-size values compared by bytes.
pub fn Values(comptime Id: type, comptime T: type) type {
    return struct {
        const Self = @This();

        map: std.AutoArrayHashMapUnmanaged(T, void) = .empty,

        pub fn deinit(self: *Self, gpa: Allocator) void {
            self.map.deinit(gpa);
            self.* = undefined;
        }

        pub fn intern(self: *Self, gpa: Allocator, value: T) Allocator.Error!Id {
            const entry = try self.map.getOrPut(gpa, value);
            return @enumFromInt(entry.index);
        }

        pub fn get(self: *const Self, id: Id) T {
            return self.map.keys()[@intFromEnum(id)];
        }

        /// Moves the values out, indexed by id, as a slice owned by `gpa`.
        pub fn toOwnedSlice(self: *Self, gpa: Allocator) Allocator.Error![]T {
            const values = try gpa.dupe(T, self.map.keys());
            self.deinit(gpa);
            self.* = .{};
            return values;
        }
    };
}

test "strings deduplicate by bytes and ids index the table" {
    const gpa = std.testing.allocator;
    var arena: std.heap.ArenaAllocator = .init(gpa);
    defer arena.deinit();
    const Id = enum(u32) { _ };
    var strings: Strings(Id) = .{};
    defer strings.deinit(gpa);

    var buffer = "abc".*;
    const first = try strings.intern(gpa, arena.allocator(), &buffer);
    buffer[0] = 'x';
    const second = try strings.intern(gpa, arena.allocator(), "abc");
    try std.testing.expectEqual(first, second);
    try std.testing.expectEqualStrings("abc", strings.get(first));
    try std.testing.expectEqual(@as(usize, 1), strings.slice().len);
}
