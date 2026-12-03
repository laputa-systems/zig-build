from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, State, Value
from structured import read_export, select_roots
from structured_corpus import compile_export


def check(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    root, = select_roots(functions, source, b'export fn storeThroughPair(')
    helper, = select_roots(functions, source, b'noinline fn choose(')
    pending = list(functions[helper][0].body)
    setters = []
    while pending:
        node = pending.pop()
        if node.tag == 'errunion_payload_ptr_set':
            setters.append(node)
        for arm in node.arms:
            pending.extend(arm)
    if len(setters) != 1 or setters[0].payload_fields != 3:
        raise ValueError('expected one three-field error union payload slot')
    for strict in (False, True):
        for failure, expected in ((False, 7), (True, 11)):
            checker = Checker(functions, [], lambda _: '', strict)
            checker.active = [root]
            normal, errors = checker.function(functions[root][0], State(), [Value(constant=failure)], root)
            if ([v.constant for _, v in normal] != [expected] or any(v.poison for _, v in normal)
                    or errors or checker.violations or checker.unproven):
                raise ValueError(f'failure={failure}: expected {expected}, got {[v.constant for _, v in normal]}, '
                                 f'{checker.unproven}, {checker.violations}')


def main(compiler: Path) -> None:
    source = Path(__file__).resolve().with_name('regressions') / 'payload_slots.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, {}, Path(directory), strip)
            check(stream, source)
        print(f'strip={strip}: successful pointer return and error exit passed in both checker modes', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
