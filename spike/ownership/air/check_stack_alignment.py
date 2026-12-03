from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, State, Value
from structured import read_export, select_roots
from structured_corpus import compile_export


def check(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    for name, mask, expected in (('natural', 7, 0), ('natural', 8, None), ('overAligned', 31, 0),
                                 ('overAligned', 32, None), ('interior', 1, None)):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        for strict in (False, True):
            checker = Checker(functions, [], lambda _: '', strict)
            checker.active = [root]
            normal, errors = checker.function(functions[root][0], State(), [Value(constant=mask)], root)
            results = [(value.constant, value.poison) for _, value in normal]
            if errors or checker.unproven or checker.violations or results != [(expected, False)]:
                raise ValueError(f'{name}({mask}), strict={strict}: expected {expected}, got {results!r}, '
                                 f'unproven={checker.unproven}, violations={checker.violations}, errors={len(errors)}')


def main(compiler: Path) -> None:
    source = Path(__file__).with_name('regressions').resolve() / 'stack_alignment.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, {}, Path(directory), strip)
            check(stream, source)
        print(f'strip={strip}: checked natural, over-aligned, and interior stack addresses', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
