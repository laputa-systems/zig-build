import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker
from structured import read_export, select_roots


def main(compiler: Path, library: Path) -> None:
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
        work = Path(directory)
        source = work / 'barrier.zig'
        source.write_text('const std = @import("std");\n'
                          'export fn pointer(p: **u8) void { std.mem.doNotOptimizeAway(p); }\n'
                          'export fn arena(p: *std.heap.ArenaAllocator) void { std.mem.doNotOptimizeAway(p); }\n')
        private = work / 'lib'
        shutil.copytree(library, private, symlinks=False)
        mem = private / 'std/mem.zig'
        original = mem.read_text()
        marker = 'pub fn doNotOptimizeAway(val: anytype) void {'
        if original.count(marker) != 1:
            raise ValueError('expected one pointer barrier declaration')
        for label, contents, strip in (
                ('original', original, True),
                ('shifted', original.replace(marker, '\n' + marker), False),
                ('edited', original.replace(marker, marker + '\n'), True)):
            mem.write_text(contents)
            declaration = f'std:mem.zig::@{contents.encode().index(marker.encode())}'
            argv = command(compiler, source, work / label, strip=strip)
            argv[-1:-1] = ['--zig-lib-dir', str(private)]
            stream, errors = work / 'facts', work / 'errors'
            status, _, _ = run_measured(argv, stream, errors, work)
            if status:
                raise ValueError(errors.read_text(errors='replace'))
            functions, _ = read_export(stream)
            for name in ('pointer', 'arena'):
                root, = select_roots(functions, source, f'export fn {name}('.encode())
                for strict in (False, True):
                    result = Checker(functions, [], lambda _: '', strict).check(root)
                    if label == 'edited':
                        passed = (result['verdict'] == 'unproven' and not result['contracts']
                                  and 'unsupported:assembly' in result['unproven'])
                    else:
                        passed = result['verdict'] == 'accepted' and result['contracts'] == [declaration]
                    if not passed:
                        raise ValueError(f'{label} {name} strict={strict}: {result}')
            print(f'{label}: both callers and checker modes passed', flush=True)


if __name__ == '__main__':
    compiler, library = sys.argv[1:]
    main(Path(compiler).resolve(strict=True), Path(library).resolve(strict=True))
