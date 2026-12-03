from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, CorpusCapability, State
from runner import client_modules, validate_bpoz_checkout
from structured import read_export, select_roots
from structured_corpus import compile_export


def check(stream: Path, source: Path) -> None:
    functions, digest = read_export(stream)
    root, = select_roots(functions, source, b'export fn copyWithRefusingAllocator(')
    for strict in (False, True):
        checker = Checker(functions, [], lambda _: '', strict, 200000, 64,
                          corpus=CorpusCapability(digest, sqlite=True, default_panic=True))
        checker.active = [root]
        exits, _ = checker.function(functions[root][0], State(), [], root)
        if checker.contracts & {'dep/sqlite:root.zig::@22272', 'dep/sqlite:root.zig::@17109'}:
            raise ValueError('custom allocator acquired a trusted copy or release effect')
        if checker.violations:
            raise ValueError(f'refusing allocator produced a lifetime violation: {checker.violations}')
        if not checker.unproven and not any(value.constant == 1 and not value.poison for _, value in exits):
            raise ValueError('the checked exits omitted the native allocator callback result')


def main(compiler: Path, bpoz: Path) -> None:
    validate_bpoz_checkout(bpoz)
    source = Path(__file__).with_name('regressions').resolve() / 'sqlite_copy_allocator.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, client_modules(source, bpoz),
                                          Path(directory), strip)
            check(stream, source)
        print(f'strip={strip}: custom allocator copy and release checked', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True))
