import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from structured import read_export, select_roots


def main(compiler: Path) -> None:
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as temp:
        work = Path(temp)
        source = work / 'pointers.zig'
        source.write_text('export fn clearC(out: *[*c]u8) void { out.* = null; }\n'
                          'export fn clearOptional(out: *?*anyopaque) void { out.* = null; }\n'
                          'export fn nonzero(out: *[*c]u8) void { out.* = @ptrFromInt(1); }\n')
        stream, errors = work / 'facts', work / 'errors'
        for strip in (False, True):
            argv = command(compiler, source, work / 'cache', strip=strip)
            status, _, _ = run_measured(argv, stream, errors, work)
            if status:
                raise ValueError(errors.read_text(errors='replace'))
            functions, _ = read_export(stream)
            for name, null_type in (('clearC', '[*c]u8'), ('clearOptional', '?*anyopaque'), ('nonzero', None)):
                (root,) = select_roots(functions, source, f'export fn {name}('.encode())
                (stored,) = (node.operands[1] for node in functions[root][0].body if node.tag in ('store', 'store_safe'))
                if null_type is None:
                    if stored.kind == 'constant' and stored.value is None:
                        raise ValueError('nonzero C pointer exported as null')
                elif (stored.kind, stored.value, stored.type_name) != ('constant', None, null_type):
                    raise ValueError(f'{name}, strip={strip}: {stored}')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
