import hashlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from parser import DefinitionBinding
from structured import read_export, select_roots


def observe(compiler: Path, work: Path, prefix: str, body: str, strip: bool) -> dict[str, DefinitionBinding]:
    work.mkdir()
    library = work / 'definitions.zig'
    helper = 'pub noinline fn value(comptime T: type, x: T) T { ' + body + ' }'
    library.write_text(prefix + 'pub const Box = struct { ' + helper + ' };\n')
    source = work / f'{work.name}.zig'
    alias = f'dep_{work.name}'
    module = f'lib_{work.name}'
    source.write_text(f'const Box = @import("{alias}").Box;\n'
                      'export fn narrow(x: u8) u8 { return Box.value(u8, x); }\n'
                      'export fn wide(x: u64) u64 { return Box.value(u64, x); }\n')
    stream, errors = work / 'facts', work / 'errors'
    argv = command(compiler, source, work / 'cache', strip=strip)
    argv[-1:] = ['--dep', f'{alias}={module}', f'-Mroot={source}', f'-M{module}={library}']
    status, _, _ = run_measured(argv, stream, errors, work)
    if status:
        raise ValueError(errors.read_text(errors='replace'))
    functions, _ = read_export(stream)
    bindings = {}
    for name, integer in (('narrow', 'u8'), ('wide', 'u64')):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        target, = (node.operands[0] for node in functions[root][0].body if node.tag == 'call' and node.operands)
        if target.kind != 'function' or not isinstance(target.value, str):
            raise ValueError(f'{name} lost its direct call to Box.value')
        binding = functions[target.value][0].binding
        if binding is None or binding.qualified_name != 'definitions.Box.value':
            raise ValueError(f'expected a binding for Box.value, got {binding!r}')
        if binding.declaration_sha256 != hashlib.sha256(helper.encode()).hexdigest():
            raise ValueError('binding digest does not cover the complete definition')
        if binding.signature != f'noinline fn ({integer}) {integer}':
            raise ValueError(f'{name} reached an unexpected specialization: {binding!r}')
        bindings[name] = binding
    return bindings


def main(compiler: Path) -> None:
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as scratch:
        work = Path(scratch)
        original = observe(compiler, work / 'original', '', 'return x;', False)
        moved = observe(compiler, work / 'moved', '\n\n', 'return x;', True)
        if original != moved:
            raise ValueError('moving a definition changed its binding')
        edited = observe(compiler, work / 'edited', '', 'return x +% 1;', False)
        if any(edited[name] == binding for name, binding in original.items()):
            raise ValueError('editing the body preserved its binding')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
