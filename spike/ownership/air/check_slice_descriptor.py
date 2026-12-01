import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from check_compiler_export import command
from structured import read_export


def main() -> None:
    compiler = Path(sys.argv[1]).resolve(strict=True)
    source = (Path(__file__).parent / 'regressions/export_slice_descriptor.zig').resolve(strict=True)
    scratch = Path('.work/tmp').resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch, prefix='ownership-slice-descriptor-') as directory:
        work = Path(directory)
        for strip in (False, True):
            stream = work / f'{strip}.jsonl'
            with stream.open('wb') as out:
                subprocess.run(command(compiler, source, work / str(strip), strip=strip),
                               cwd=work, stdout=out, check=True, timeout=120)
            functions, _ = read_export(stream)
            for name, tag, result_type in (('sliceLen', 'ptr_slice_len_ptr', '*const usize'),
                                           ('slicePointer', 'ptr_slice_ptr_ptr', '*const [*]u8')):
                offset = source.read_bytes().index(f'noinline fn {name}('.encode())
                (function,) = (bodies[0] for bodies in functions.values()
                               if bodies[0].declaration == f'root:{source.name}::@{offset}')
                definitions = {node.number: node for node in function.body}
                (pointer,) = (node for node in function.body if node.tag == tag)
                if pointer.result_type != result_type or pointer.operands is None or len(pointer.operands) != 1:
                    raise ValueError(f'{name} strip={strip}: unexpected pointer {pointer}')
                operand = pointer.operands[0]
                if (operand.kind != 'ref' or operand.value not in definitions
                        or definitions[operand.value].result_type != '*const []u8'):
                    raise ValueError(f'{name} strip={strip}: unexpected operand {operand}')
                if not any(node.tag == 'load' and node.operands is not None and len(node.operands) == 1
                           and node.operands[0].kind == 'ref' and node.operands[0].value == pointer.number
                           for node in function.body):
                    raise ValueError(f'{name} strip={strip}: missing projected load')
                print(f'{name} strip={strip}: {tag}')


if __name__ == '__main__':
    main()
