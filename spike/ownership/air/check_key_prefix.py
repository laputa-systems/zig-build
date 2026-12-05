from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, State, Value
from structured import read_export
from structured_corpus import SPIKE, client_modules, compile_export, validate_bpoz_checkout


def check(stream: Path) -> None:
    functions, _ = read_export(stream)
    prefix, = (fn for (fn,) in functions.values()
               if fn.binding and fn.binding.qualified_name == 'btree.map.commonPrefix')
    for strict in (False, True):
        for left, right, expected in (
            (0, 0, 4), (0xFFFFFFFF, 0xFFFFFFFF, 4), (0, 0x80000000, 0),
            (0x12FF0000, 0x12000000, 1), (0x12345678, 0x1234ABCD, 2),
            (0x12345678, 0x12345600, 3),
        ):
            checker = Checker(functions, [], lambda _: '', strict)
            checker.active = [prefix.name]
            outcomes, errors = checker.function(prefix, State(), [Value(constant=left), Value(constant=right)], prefix.name)
            if ([v.constant for _, v in outcomes] != [expected] or errors or checker.violations
                    or checker.unproven or any(v.poison for _, v in outcomes)):
                raise ValueError(f'commonPrefix({left:#x}, {right:#x}) expected {expected}, '
                                 f'got {[v.constant for _, v in outcomes]}, {checker.unproven}')


def main(compiler: Path, bpoz: Path) -> None:
    validate_bpoz_checkout(bpoz)
    source = SPIKE / 'bpoz' / 'btree_mutable_valid.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, client_modules(source, bpoz), Path(directory), strip, client=True)
            check(stream)
        print(f'strip={strip}: prefix lengths 0 through 4 passed in both checker modes', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True))
