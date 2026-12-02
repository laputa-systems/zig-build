const std = @import("std");

const Resource = struct {
    allocator: std.mem.Allocator,
    current: *u8,

    noinline fn view(self: *const Resource) *u8 {
        return self.current;
    }

    noinline fn advance(self: *const Resource) void {
        self.allocator.destroy(self.current);
    }
};

noinline fn read(p: *const u8) u8 {
    return p.*;
}

noinline fn apply(resource: *const Resource, p: *const u8, out: *u8, comptime before: bool, comptime fails: bool, comptime action: *const fn (*const Resource) void) error{Stop}!void {
    if (before) out.* = read(p);
    action(resource);
    if (!before) out.* = read(p);
    if (fails) return error.Stop;
}

noinline fn wrapper(resource: *const Resource, p: *const u8, out: *u8, comptime before: bool, comptime fails: bool) error{Stop}!void {
    return apply(resource, p, out, before, fails, &Resource.advance);
}

pub inline fn exercise(comptime shared: bool, comptime before: bool, comptime wrapped: bool, comptime fails: bool) u8 {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const slot = a.create(u8) catch return 0;
    const other = a.create(u8) catch {
        a.destroy(slot);
        return 0;
    };
    defer a.destroy(other);
    const first = Resource{ .allocator = a, .current = slot };
    const second = Resource{ .allocator = a, .current = other };
    slot.* = 1;
    other.* = 2;
    const p = if (shared) first.view() else second.view();
    var out: u8 = 0;
    if (wrapped) {
        wrapper(&first, p, &out, before, fails) catch return out;
    } else {
        apply(&first, p, &out, before, fails, &Resource.advance) catch return out;
    }
    return out;
}

noinline fn tryAdvance(resource: *const Resource, keep: bool) error{Preserved}!void {
    if (keep) return error.Preserved;
    resource.advance();
}

pub inline fn observeExit(comptime read_error: bool, keep: bool) u8 {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const slot = a.create(u8) catch return 0;
    slot.* = 7;
    const resource = Resource{ .allocator = a, .current = slot };
    const p = resource.view();
    tryAdvance(&resource, keep) catch {
        defer a.destroy(slot);
        return if (read_error) read(p) else 0;
    };
    return if (read_error) 0 else read(p);
}
