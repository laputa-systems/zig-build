import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from check_compiler_export import command
from structured import read_export


def main() -> None:
    compiler = Path(sys.argv[1]).resolve(strict=True)
    source = (Path(__file__).parent / 'regressions/export_byte_slices.zig').resolve(strict=True)
    scratch = Path('.work/tmp').resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch, prefix='ownership-byte-slices-') as directory:
        work = Path(directory)
        for strip in (False, True):
            stream = work / f'{strip}.jsonl'
            with stream.open('wb') as out:
                subprocess.run(command(compiler, source, work / str(strip), strip=strip),
                               cwd=work, stdout=out, check=True, timeout=120)
            functions, _ = read_export(stream)
            for name, expected in (('literal', ('byte_slice', 8)), ('emptyLiteral', ('byte_slice', 0)),
                                   ('projectedLiteral', ('unsupported', None)),
                                   ('mutableLiteral', ('unsupported', None)),
                                   ('projectedMutable', ('unsupported', None)),
                                   ('emptyMutable', ('empty_mutable_slice', None)),
                                   ('emptyMutableWords', ('empty_mutable_slice', None))):
                offset = source.read_bytes().index(f'export fn {name}('.encode())
                (function,) = (bodies[0] for bodies in functions.values()
                               if bodies[0].declaration == f'root:{source.name}::@{offset}')
                (call,) = (node for node in function.body if node.tag == 'call')
                assert call.operands is not None
                argument = call.operands[1]
                if argument.kind != expected[0] or (expected[1] is not None and argument.value != expected[1]):
                    raise ValueError(f'{name} strip={strip}: got {argument}, expected {expected}')
                if name in ('emptyMutable', 'emptyMutableWords'):
                    expected_type = '[]u8' if name == 'emptyMutable' else '[]u32'
                    if argument.type_name != expected_type:
                        raise ValueError(f'{name} strip={strip}: got {argument.type_name}, expected {expected_type}')
                print(f'{name} strip={strip}: {argument.kind}')


if __name__ == '__main__':
    main()
