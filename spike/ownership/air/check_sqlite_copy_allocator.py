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


def check_reviewed_copy(stream: Path, source: Path) -> None:
    functions, digest = read_export(stream)
    root, = select_roots(functions, source, b'pub fn main(')
    expected = {'root.Row.dupe', 'mem.Allocator.dupe', 'root.OwnedValue.deinit'}
    for strict in (False, True):
        checker = Checker(functions, [], lambda _: '', strict, 200000, 4,
                          corpus=CorpusCapability(digest, sqlite=True, default_panic=True, print_safe=True))
        report = checker.check(root)
        bodies = {functions[key][0].binding.qualified_name for key in checker.interpreted_instances
                  if functions[key][0].binding is not None}
        if report['verdict'] != 'accepted' or not expected <= bodies:
            raise ValueError(f'owned SQLite copy or release body failed: {report["unproven"]}, {expected - bodies}')
        reached = {functions[key][0].declaration for key in checker.reached_instances}
        if (checker.contracts & {'dep/sqlite:root.zig::@22272', 'dep/sqlite:root.zig::@17109'}
                or reached & {'std:debug.zig::@8186', 'std:debug.zig::@8814'}):
            raise ValueError('copy or release required a wrapper contract or reached a corrupt-tag or length-mismatch panic')


def main(compiler: Path, bpoz: Path) -> None:
    validate_bpoz_checkout(bpoz)
    source = Path(__file__).with_name('regressions').resolve() / 'sqlite_copy_allocator.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, client_modules(source, bpoz),
                                          Path(directory), strip)
            check(stream, source)
        client = source.parents[2] / 'bpoz/sqlite_dupe_valid.zig'
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, client, client_modules(client, bpoz), Path(directory), strip, client=True)
            check_reviewed_copy(stream, client)
        print(f'strip={strip}: reviewed copy and release bodies and refusing allocator checked', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True))
