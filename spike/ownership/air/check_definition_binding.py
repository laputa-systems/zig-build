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
    source = work / 'definitions.zig'
    helper = 'noinline fn value(comptime T: type, x: T) T { ' + body + ' }'
    source.write_text(prefix + 'const Box = struct { ' + helper + ' };\n'
                      'export fn narrow(x: u8) u8 { return Box.value(u8, x); }\n'
                      'export fn wide(x: u64) u64 { return Box.value(u64, x); }\n')
    stream, errors = work / 'facts', work / 'errors'
    status, _, _ = run_measured(command(compiler, source, work / 'cache', strip=strip), stream, errors, work)
    if status:
        raise ValueError(errors.read_text(errors='replace'))
    functions, _ = read_export(stream)
    roots = select_roots(functions, source, helper.encode())
    bindings = {}
    for root in roots:
        binding = functions[root][0].binding
        if binding is None or binding.qualified_name != 'definitions.Box.value':
            raise ValueError(f'expected a binding for Box.value, got {binding!r}')
        if binding.declaration_sha256 != hashlib.sha256(helper.encode()).hexdigest():
            raise ValueError('binding digest does not cover the complete definition')
        bindings[binding.signature] = binding
    if len(roots) != 2 or set(bindings) != {'noinline fn (u8) u8', 'noinline fn (u64) u64'}:
        raise ValueError(f'unexpected generic specializations: {bindings}')
    return bindings


def main(compiler: Path) -> None:
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as scratch:
        work = Path(scratch)
        original = observe(compiler, work / 'original', '', 'return x;', False)
        moved = observe(compiler, work / 'moved', '\n\n', 'return x;', True)
        if original != moved:
            raise ValueError('moving a definition changed its binding')
        edited = observe(compiler, work / 'edited', '', 'return x +% 1;', False)
        if any(edited[signature] == binding for signature, binding in original.items()):
            raise ValueError('editing the body preserved its binding')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
