from itertools import product
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker
from structured import read_export, select_roots


def main(compiler: Path) -> None:
    fixture = Path(__file__).with_name('regressions') / 'ordered_views.zig'
    cases = {}
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as scratch:
        work = Path(scratch)
        source = work / 'views.zig'
        lines = [fixture.read_text()]
        for shared, before, wrapped, fails in product((False, True), repeat=4):
            name = '_'.join(('same' if shared else 'other', 'before' if before else 'after',
                             'wrapped' if wrapped else 'direct', 'error' if fails else 'normal'))
            args = ', '.join(str(value).lower() for value in (shared, before, wrapped, fails))
            lines.append(f'export fn {name}() u8 {{ return exercise({args}); }}')
            cases[name] = 'rejected' if shared and not before else 'accepted'
        for name, read_error, expected in (('preserved_exit', 'true', 'accepted'), ('advanced_exit', 'false', 'rejected')):
            lines.append(f'export fn {name}(keep: bool) u8 {{ return observeExit({read_error}, keep); }}')
            cases[name] = expected
        source.write_text('\n'.join(lines) + '\n')
        stream, errors = work / 'facts', work / 'errors'
        status, _, _ = run_measured(command(compiler, source, work / 'cache', strip=True), stream, errors, work)
        if status:
            raise ValueError(errors.read_text(errors='replace'))
        functions, _ = read_export(stream)
        for name, expected in cases.items():
            root, = select_roots(functions, source, f'export fn {name}('.encode())
            result = Checker(functions, [], lambda _: '').check(root)
            violations = result['violations']
            if result['verdict'] != expected or result['unproven']:
                raise ValueError(f"{name}: {result['verdict']}, {violations}, {result['unproven']}")
            if expected == 'rejected':
                violation, = violations
                free_line = next(i for i, line in enumerate(lines[0].splitlines(), 1) if 'destroy(self.current)' in line)
                read_line = next(i for i, line in enumerate(lines[0].splitlines(), 1) if 'return p.*' in line)
                if violation[0] != 'R1' or violation[2][0] != free_line or violation[3][0] != read_line:
                    raise ValueError(f'{name}: {violation}')
            print(name, expected, flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
