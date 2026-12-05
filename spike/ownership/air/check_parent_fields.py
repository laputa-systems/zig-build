from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker, State
from structured import read_export, select_roots


def check(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    for name, value in (('roundTrip', 7), ('highIndex', 9), ('otherRoundTrip', 11),
                        ('differentContainer', None),
                        ('differentField', None), ('unknown', None)):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        for strict in (False, True):
            checker = Checker(functions, [], lambda _: '', strict)
            result = checker.check(root)
            if value is None:
                if result['verdict'] != 'unproven' or 'field-parent-provenance' not in result['unproven']:
                    raise ValueError(f'{name}: expected unresolved parent provenance: {result}')
                continue
            if result['verdict'] != 'accepted' or result['contracts']:
                raise ValueError(f'{name}: expected the visible body to prove the round trip: {result}')
            normal, errors = checker.function(functions[root][0], State(), [], root)
            if errors or not normal or any(out.poison or type(out.constant) is not int or out.constant != value for _, out in normal):
                raise ValueError(f'{name}: write through recovered parent did not store {value}')


def main(compiler: Path) -> None:
    source = Path(__file__).resolve().with_name('regressions') / 'parent_fields.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            work = Path(directory)
            previous = None
            for cache in ('first', 'second'):
                stream = work / 'export.jsonl'
                err = work / 'stderr'
                status, _, _ = run_measured(command(compiler, source, work / cache, strip=strip), stream, err, work)
                if status:
                    raise RuntimeError(err.read_text(errors='replace'))
                check(stream, source)
                data = stream.read_bytes()
                if previous is not None and data != previous:
                    raise ValueError('field origins changed across fresh caches')
                previous = data
        print(f'strip={strip}: parent recovery, wrong field and container controls passed', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
