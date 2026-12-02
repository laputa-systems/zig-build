import hashlib
import json
import re
import sys
from pathlib import Path
from string import Template

HERE = Path(__file__).resolve().parent
SPIKE = HERE.parents[1]
CLIENTS = SPIKE / 'bpoz'
INDENT = ' ' * 4

MODULES = {
    'stdx': ['stdx', 'bpoz', 'libs/stdx/src/root.zig'],
    'sqlite': ['sqlite', 'bpoz', 'libs/sqlite/src/root.zig'],
}

BTREE = '''const std = @import("std");
const stdx = @import("stdx");

@decls
pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    var tree: stdx.btree.Auto($key, $value) = .init;
    @fill
    defer tree.clearAndFree(gpa);
    @mid
    @lock
    const view: *const @TypeOf(tree) = &tree;
    @use
}
'''

BTREE_DEFAULTS = {
    'key': 'u32',
    'value': 'u32',
    'decls': [],
    'fill': ['try tree.put(gpa, 1, 2);'],
    'mid': [],
    'lock': ['tree.lockPointers();', 'defer tree.unlockPointers();'],
    'use': ['const value = view.getPtr(1) orelse unreachable;', 'value.* = 3;'],
}

PAIR = ['const Pair = struct { a: u32, b: u32 };', '']

BTREE_VARIANTS = [
    ('key_u64', 'type', {'key': 'u64'}),
    ('key_u16', 'type', {'key': 'u16'}),
    ('key_i64', 'type', {'key': 'i64'}),
    ('value_u64', 'type', {'value': 'u64'}),
    ('value_pair', 'type', {
        'decls': PAIR, 'value': 'Pair',
        'fill': ['try tree.put(gpa, 1, .{ .a = 2, .b = 4 });'],
        'use': ['const value = view.getPtr(1) orelse unreachable;', 'value.a = 3;']}),
    ('keys_2', 'count', {
        'fill': ['try tree.put(gpa, 1, 2);', 'try tree.put(gpa, 2, 4);'],
        'use': ['const value = view.getPtr(2) orelse unreachable;', 'value.* = 3;']}),
    ('keys_40', 'count', {
        'fill': ['for (0..40) |i| try tree.put(gpa, @intCast(i), @intCast(i * 2));'],
        'use': ['const value = view.getPtr(20) orelse unreachable;', 'value.* = 3;']}),
    ('keys_1000', 'count', {
        'fill': ['for (0..1000) |i| try tree.put(gpa, @intCast(i), @intCast(i * 2));'],
        'use': ['const value = view.getPtr(777) orelse unreachable;', 'value.* = 3;']}),
    ('extra_put_before_borrow', 'order', {'mid': ['try tree.put(gpa, 9, 18);']}),
    ('lookup_while_borrowed', 'order', {
        'fill': ['try tree.put(gpa, 1, 2);', 'try tree.put(gpa, 2, 4);'],
        'use': ['const value = view.getPtr(1) orelse unreachable;',
                'const other = view.get(2) orelse unreachable;',
                'value.* = other;']}),
    ('nested_lock', 'order', {
        'lock': ['tree.lockPointers();', 'defer tree.unlockPointers();',
                 'tree.lockPointers();', 'defer tree.unlockPointers();']}),
    ('unlock_early_then_put', 'order', {
        'lock': ['tree.lockPointers();'],
        'use': ['const value = view.getPtr(1) orelse unreachable;', 'value.* = 3;',
                'tree.unlockPointers();', 'try tree.put(gpa, 2, 4);']}),
    ('get_or_put_fill', 'api', {
        'fill': ['const slot = try tree.getOrPut(gpa, 1);', 'slot.value_ptr.* = 2;']}),
    ('first_entry', 'api', {
        'use': ['const entry = view.first() orelse unreachable;', 'entry.value_ptr.* = 3;']}),
    ('two_pointers', 'extra', {
        'fill': ['try tree.put(gpa, 1, 2);', 'try tree.put(gpa, 2, 4);'],
        'use': ['const first = view.getPtr(1) orelse unreachable;',
                'const second = view.getPtr(2) orelse unreachable;',
                'first.* = 3;', 'second.* = first.*;']}),
]

INTERN = '''const std = @import("std");
const stdx = @import("stdx");
fn show(name: []const u8) void { std.debug.print("{s}\\n", .{name}); }
pub fn main() !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    var pool: stdx.intern.Pool = .init;
    defer pool.deinit(gpa);
    @name
    var buffer: [$size]u8 = @splat('x');
    @before
    for (0..$count) |i| {
        buffer[0] = @truncate(i);
        buffer[1] = @truncate(i >> 8);
        @body
        _ = try pool.intern(gpa, &buffer);
    }
    @after
    @tail
}
'''

INTERN_NAME = ['const name = pool.get(try pool.intern(gpa, "retained"));']

INTERN_DEFAULTS = {
    'size': '16',
    'count': '600',
    'name': INTERN_NAME,
    'before': [],
    'body': [],
    'after': [],
    'tail': ['show(name);'],
}

INTERN_VARIANTS = [
    ('loop_1', 'count', {'count': '1'}),
    ('loop_40', 'count', {'count': '40'}),
    ('loop_257', 'count', {'count': '257'}),
    ('loop_5000', 'count', {'count': '5000'}),
    ('buffer_2', 'type', {'size': '2'}),
    ('buffer_4097', 'type', {'size': '4097'}),
    ('retained_empty', 'content', {'name': ['const name = pool.get(try pool.intern(gpa, ""));']}),
    ('retained_one_byte', 'content', {'name': ['const name = pool.get(try pool.intern(gpa, "r"));']}),
    ('retained_long', 'content', {
        'name': ["const long: [5000]u8 = @splat('r');", 'const name = pool.get(try pool.intern(gpa, &long));']}),
    ('retained_twice', 'order', {'before': ['_ = try pool.intern(gpa, "retained");']}),
    ('two_names', 'extra', {
        'name': INTERN_NAME + ['const second = pool.get(try pool.intern(gpa, "second"));'],
        'tail': ['show(name);', 'show(second);']}),
    ('lookup_in_loop', 'order', {
        'body': ['_ = pool.lookup("retained");'],
        'after': ['_ = pool.count();']}),
    ('show_before_loop', 'order', {'before': ['show(name);']}),
    ('name_after_loop', 'order', {'name': [], 'after': INTERN_NAME}),
    ('name_by_id', 'api', {
        'name': ['const id = try pool.intern(gpa, "retained");', 'const name = pool.get(id);'],
        'after': ['std.debug.assert(pool.get(id).ptr == name.ptr);']}),
]

SQLITE_MAIN = '''const std = @import("std");
const sqlite = @import("sqlite");

pub fn main() !void {
    var db = try sqlite.Connection.openMemory(.{});
    exercise(&db) catch |err| {
        try db.close();
        return err;
    };
    try db.close();
}

'''

DUPE = SQLITE_MAIN + '''fn exercise(db: *sqlite.Connection) !void {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const gpa = debug.allocator();
    var owned = copied: {
        var stmt = try db.prepare($sql);
        defer stmt.finalize();
        @setup
        const row = (try stmt.step()) orelse return;
        var copy = try row.dupe(gpa, $column);
        errdefer copy.deinit(gpa);
        @more
        @advance
        break :copied copy;
    };
    defer owned.deinit(gpa);
    @report
}
'''

DUPE_TEXT = [
    'switch (owned.value) {',
    '    .text => |text| std.debug.print("{s}\\n", .{text}),',
    '    else => {},',
    '}',
]

DUPE_ANY = [
    'switch (owned.value) {',
    '    .text => |text| std.debug.print("{s}\\n", .{text}),',
    '    .integer => |number| std.debug.print("{d}\\n", .{number}),',
    '    .real => |number| std.debug.print("{d}\\n", .{number}),',
    '    .blob => |bytes| std.debug.print("{d}\\n", .{bytes.len}),',
    '    .null => {},',
    '}',
]

DUPE_DEFAULTS = {
    'sql': '"SELECT \'first\' UNION ALL SELECT \'second\'"',
    'column': '0',
    'setup': [],
    'more': [],
    'advance': ['_ = try stmt.step();'],
    'report': DUPE_TEXT,
}

DUPE_VARIANTS = [
    ('value_integer', 'type', {'sql': '"SELECT 1 UNION ALL SELECT 2"', 'report': DUPE_ANY}),
    ('value_real', 'type', {'sql': '"SELECT 1.5 UNION ALL SELECT 2.5"', 'report': DUPE_ANY}),
    ('value_blob', 'type', {'sql': '"SELECT x\'0102\' UNION ALL SELECT x\'03\'"', 'report': DUPE_ANY}),
    ('value_null', 'type', {'sql': '"SELECT NULL UNION ALL SELECT NULL"', 'report': DUPE_ANY}),
    ('rows_1', 'count', {'sql': '"SELECT \'first\'"'}),
    ('rows_3', 'count', {
        'sql': '"SELECT \'first\' UNION ALL SELECT \'second\' UNION ALL SELECT \'third\'"',
        'advance': ['while (try stmt.step()) |_| {}']}),
    ('text_empty', 'content', {'sql': '"SELECT \'\' UNION ALL SELECT \'second\'"'}),
    ('text_long', 'content', {'sql': '"SELECT hex(zeroblob(2500)) UNION ALL SELECT \'second\'"'}),
    ('column_1', 'content', {
        'sql': '"SELECT \'a\', \'first\' UNION ALL SELECT \'b\', \'second\'"', 'column': '1'}),
    ('reset_before_break', 'order', {'advance': ['stmt.reset();']}),
    ('extra_statement', 'extra', {
        'advance': ['_ = try stmt.step();', 'var other = try db.prepare("SELECT 2");',
                    'defer other.finalize();', '_ = try other.step();']}),
    ('dupe_second_column', 'extra', {
        'sql': '"SELECT \'first\', \'x\' UNION ALL SELECT \'second\', \'y\'"',
        'more': ['var other = try row.dupe(gpa, 1);', 'defer other.deinit(gpa);']}),
    ('bound_parameter', 'extra', {
        'sql': '"SELECT ?1 UNION ALL SELECT ?1"',
        'setup': ['try stmt.bind(1, .{ .text = "bound" });']}),
]

PARAMETER = SQLITE_MAIN + '''fn exercise(db: *sqlite.Connection) !void {
    var stmt = try db.prepare($sql);
    defer stmt.finalize();
    @setup
    @name
    @names
    @mid
    _ = try stmt.step();
    @step
    stmt.reset();
    @reset
    @tail
}
'''

PARAMETER_NAME = ['const name = stmt.parameterName($index) orelse return;']

PARAMETER_DEFAULTS = {
    'sql': '"SELECT :name"',
    'index': '1',
    'setup': [],
    'name': PARAMETER_NAME,
    'names': [],
    'mid': [],
    'step': [],
    'reset': [],
    'tail': ['std.debug.print("{s}\\n", .{name});'],
}

PARAMETER_VARIANTS = [
    ('prefix_at', 'content', {'sql': '"SELECT @name"'}),
    ('prefix_dollar', 'content', {'sql': '"SELECT $name"'}),
    ('name_long', 'content', {'sql': '"SELECT :a_parameter_name_with_many_characters_in_it_for_length"'}),
    ('param_2', 'count', {'sql': '"SELECT :first, :second"', 'index': '2'}),
    ('param_3', 'count', {'sql': '"SELECT :a, :b, :c"', 'index': '3'}),
    ('rows_3', 'count', {
        'sql': '"SELECT :name UNION ALL SELECT :name UNION ALL SELECT :name"',
        'step': ['while (try stmt.step()) |_| {}']}),
    ('bound_integer', 'type', {'setup': ['try stmt.bind(1, .{ .integer = 7 });']}),
    ('bound_text', 'type', {'setup': ['try stmt.bind(1, .{ .text = "value" });']}),
    ('step_twice', 'order', {'step': ['_ = try stmt.step();']}),
    ('clear_bindings', 'order', {'reset': ['stmt.clearBindings();']}),
    ('name_after_reset', 'order', {
        'name': [],
        'tail': ['const name = stmt.parameterName(1) orelse return;', 'std.debug.print("{s}\\n", .{name});']}),
    ('two_names', 'extra', {
        'sql': '"SELECT :first, :second"',
        'names': ['const second = stmt.parameterName(2) orelse return;'],
        'tail': ['std.debug.print("{s}\\n", .{name});', 'std.debug.print("{s}\\n", .{second});']}),
    ('column_name_borrow', 'extra', {
        'names': ['const column = stmt.columnName(0) orelse return;'],
        'tail': ['std.debug.print("{s}\\n", .{name});', 'std.debug.print("{s}\\n", .{column});']}),
    ('extra_statement', 'extra', {
        'mid': ['var other = try db.prepare("SELECT 1");', 'defer other.finalize();', '_ = try other.step();']}),
]

FAMILIES = {
    'btree_mutable_valid': (BTREE, BTREE_DEFAULTS, BTREE_VARIANTS, ('stdx',)),
    'intern_growth_valid': (INTERN, INTERN_DEFAULTS, INTERN_VARIANTS, ('stdx',)),
    'sqlite_dupe_valid': (DUPE, DUPE_DEFAULTS, DUPE_VARIANTS, ('sqlite',)),
    'sqlite_parameter_name_valid': (PARAMETER, PARAMETER_DEFAULTS, PARAMETER_VARIANTS, ('sqlite',)),
}


def render(template: str, values: dict[str, str | list[str]]) -> str:
    scalars = {name: value for name, value in values.items() if isinstance(value, str)}
    lines = []
    for line in template.splitlines():
        slot = line.strip()
        if slot.startswith('@') and slot[1:] in values:
            indent = line[:len(line) - len(line.lstrip())]
            lines.extend((indent + Template(item).substitute(scalars) if item else '') for item in values[slot[1:]])
        else:
            lines.append(Template(line).substitute(scalars))
    return '\n'.join(lines) + '\n'


def header_of(source: str) -> str:
    lines = source.splitlines(keepends=True)[:4]
    if [re.match(r'// (\w+): ', line).group(1) for line in lines] != ['expect', 'pair', 'property', 'runtime']:
        raise ValueError('client header is not the four standard lines')
    return ''.join(lines)


def variants() -> dict[str, tuple[str, str, tuple[str, ...]]]:
    produced = {}
    for client, (template, defaults, edits, modules) in FAMILIES.items():
        original = (CLIENTS / f'{client}.zig').read_text()
        header = header_of(original)
        if header + render(template, defaults) != original:
            raise ValueError(f'{client}: template with defaults differs from the client')
        for edit, kind, overrides in edits:
            unknown = set(overrides) - set(defaults)
            if unknown:
                raise ValueError(f'{client}__{edit}: unknown slots {sorted(unknown)}')
            text = header + render(template, defaults | overrides)
            if text.count('pub fn main(') != 1:
                raise ValueError(f'{client}__{edit}: main must occur exactly once')
            produced[f'{client}__{edit}'] = (text, kind, modules)
    texts = [text for text, _, _ in produced.values()]
    if len(set(texts)) != len(texts) or any((CLIENTS / f'{client}.zig').read_text() in texts for client in FAMILIES):
        raise ValueError('a variant duplicates another variant or its client')
    return produced


def main() -> int:
    produced = variants()
    for stale in HERE.glob('*__*.zig'):
        if stale.stem not in produced:
            stale.unlink()
    manifest = []
    for stem, (text, _, modules) in sorted(produced.items()):
        (HERE / f'{stem}.zig').write_text(text)
        manifest.append(json.dumps({
            'id': stem, 'base': 'repo', 'source': f'corpora/variants/{stem}.zig',
            'sha256': hashlib.sha256(text.encode()).hexdigest(), 'build': 'exe',
            'entry': 'pub fn main(', 'expect': 'valid', 'modules': [MODULES[name] for name in modules]},
            sort_keys=True))
    (HERE / 'cases.jsonl').write_text(''.join(line + '\n' for line in manifest))
    return 0


if __name__ == '__main__':
    sys.exit(main())
