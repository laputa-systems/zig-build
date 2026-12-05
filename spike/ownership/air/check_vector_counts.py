from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, State, Value
from structured import read_export, select_roots
from structured_corpus import compile_export


def check(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    for name, cases in (
        ('below', ((0, 0), (3, 3), (4, 5), (65535, 7))),
        ('matches', ((0, 1), (3, 2), (6, 0), (65535, 1))),
        ('sumCopies', ((0, 0), (8192, 0), (65535, 65528))),
    ):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        for strict in (False, True):
            for number, expected in cases:
                checker = Checker(functions, [], lambda _: '', strict)
                checker.active = [root]
                normal, errors = checker.function(functions[root][0], State(), [Value(constant=number)], root)
                if ([v.constant for _, v in normal] != [expected] or any(v.poison for _, v in normal)
                        or errors or checker.unproven or checker.violations):
                    raise ValueError(f'{name}({number}): expected {expected}, got {[v.constant for _, v in normal]}, '
                                     f'{checker.unproven}')


def main(compiler: Path) -> None:
    source = Path(__file__).resolve().with_name('regressions') / 'vector_counts.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, {}, Path(directory), strip)
            check(stream, source)
        print(f'strip={strip}: unsigned vector counts and wrapping sums passed in both checker modes', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
