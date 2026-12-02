import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker
from parser import DefinitionBinding
from structured import read_export, select_roots


def observe(compiler: Path, work: Path, helper: str, enabled: bool, expected: str) -> tuple[DefinitionBinding, DefinitionBinding]:
    source = work / 'consumer.zig'
    dependency = work / 'dependency.zig'
    dependency.write_text('const std = @import("std");\n'
                          'const config = @import("config.zig");\n'
                          'pub noinline fn update(a: std.mem.Allocator, p: *u8) bool { ' + helper + ' }\n')
    (work / 'config.zig').write_text(f'pub const enabled = {str(enabled).lower()};\n')
    stream, errors = work / 'facts', work / 'errors'
    status, _, _ = run_measured(command(compiler, source, work / 'cache', strip=True), stream, errors, work)
    if status:
        raise ValueError(errors.read_text(errors='replace'))
    functions, _ = read_export(stream)
    root, = select_roots(functions, source, b'export fn consumer(')
    result = Checker(functions, [], lambda _: '').check(root)
    rules = [v[0] for v in result['violations']]
    if result['verdict'] != expected or result['unproven'] or rules != (['R1'] if expected == 'rejected' else []):
        raise ValueError(f"{expected}: {result['verdict']}, {rules}, {result['unproven']}")
    bindings = []
    for path, marker in ((source, b'noinline fn wrapper('), (dependency, b'pub noinline fn update(')):
        identity, = select_roots(functions, path, marker)
        binding = functions[identity][0].binding
        if binding is None:
            raise ValueError(f'missing definition binding in {path.name}')
        bindings.append(binding)
    return bindings[0], bindings[1]


def main(compiler: Path) -> None:
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
        work = Path(directory)
        (work / 'consumer.zig').write_text('''const std = @import("std");
const dep = @import("dependency.zig");
noinline fn wrapper(a: std.mem.Allocator, p: *u8) bool { return dep.update(a, p); }
export fn consumer() u8 {
    var debug: std.heap.DebugAllocator(.{}) = .init;
    defer _ = debug.deinit();
    const a = debug.allocator();
    const p = a.create(u8) catch return 0;
    p.* = 1;
    const released = wrapper(a, p);
    const value = p.*;
    if (!released) a.destroy(p);
    return value;
}
''')
        conditional = 'if (config.enabled) { a.destroy(p); return true; } return false;'
        first = observe(compiler, work, '_ = a; p.* = 2; return false;', True, 'accepted')
        second = observe(compiler, work, conditional, True, 'rejected')
        third = observe(compiler, work, conditional, False, 'accepted')
        if not first[0] == second[0] == third[0] or first[1] == second[1] or second[1] != third[1]:
            raise ValueError('unexpected change to wrapper or helper declaration binding')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
