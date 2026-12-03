from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, State
from structured import read_export, select_roots
from structured_corpus import compile_export


def main(compiler: Path) -> None:
    source = Path(__file__).resolve().with_name('regressions') / 'null_loads.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, {}, Path(directory), strip)
            functions, _ = read_export(stream)
            for name, expected in (('emptySlot', 3), ('occupiedSlot', 7)):
                root, = select_roots(functions, source, f'export fn {name}('.encode())
                for strict in (False, True):
                    checker = Checker(functions, [], lambda _: '', strict)
                    checker.active = [root]
                    normal, errors = checker.function(functions[root][0], State(), [], root)
                    if ([v.constant for _, v in normal] != [expected] or any(v.poison for _, v in normal)
                            or errors or checker.violations or checker.unproven):
                        raise ValueError(f'{name}: expected {expected}, got {[v.constant for _, v in normal]}, '
                                         f'{checker.unproven}')
        print(f'strip={strip}: null and occupied slots passed in both checker modes', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
