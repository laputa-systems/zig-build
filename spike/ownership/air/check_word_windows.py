from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, State, Value
from structured import read_export, select_roots
from structured_corpus import compile_export


def check(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    root, = select_roots(functions, source, b'export fn windowSum(')
    for strict in (False, True):
        for fill in (0, 1, 2, 65535):
            words = [5, 1] + [fill] * 30
            words[16] = 9
            for start in (0, 1, 8, 16, 24):
                checker = Checker(functions, [], lambda _: '', strict)
                checker.active = [root]
                arguments = [Value(constant=start), Value(constant=fill)]
                normal, errors = checker.function(functions[root][0], State(), arguments, root)
                expected = sum(words[start:start + 8]) % 65536
                if ([value.constant for _, value in normal] != [expected] or any(value.poison for _, value in normal)
                        or errors or checker.unproven or checker.violations):
                    raise ValueError(f'windowSum({start}, {fill}) expected {expected}, got {normal!r}')


def main(compiler: Path) -> None:
    source = Path(__file__).resolve().with_name('regressions') / 'word_windows.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, {}, Path(directory), strip)
            check(stream, source)
        print(f'strip={strip}: 20 word windows matched in both checker modes', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
