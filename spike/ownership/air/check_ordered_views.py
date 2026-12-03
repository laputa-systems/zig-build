import argparse
from itertools import product
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker
from structured import read_export, select_roots
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts'))
from process import check_interrupted, run_cli


def compare_summaries(reference: Path, stream: Path, names: dict[str, str], work: Path) -> None:
    worker = Path(__file__).resolve().with_name('summary_observations.py')
    if reference.samefile(worker.parent):
        raise ValueError('summary parity requires a separate body interpreter checkout')
    observations: list[dict[tuple[str, bool], dict[str, object]]] = []
    for label, air in (('reference', reference), ('candidate', worker.parent)):
        output, errors = work / label, work / (label + '.stderr')
        status, _, _ = run_measured([sys.executable, '-I', '-B', str(worker), str(air), str(stream), *names],
                                    output, errors, work, check_interrupted=check_interrupted)
        if status:
            raise ValueError(errors.read_text(errors='replace'))
        lines = output.read_text().splitlines()
        rows = {(root, strict): result for root, strict, result in map(json.loads, lines)}
        if len(rows) != len(lines) or rows.keys() != {(root, strict) for root in names for strict in (False, True)}:
            raise ValueError(f'{label} returned incomplete or duplicate ordered-view observations')
        observations.append(rows)
    before, after = observations
    for (root, strict), expected in before.items():
        actual = after[root, strict]
        for key, value in expected.items():
            if actual[key] != value:
                raise ValueError(f'{names[root]} strict={strict}: {key}: expected {value!r}, got {actual[key]!r}')
    print(f'{len(before)} ordered-view observations match', flush=True)


def main(compiler: Path, reference: Path | None = None) -> None:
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
        status, _, _ = run_measured(command(compiler, source, work / 'cache', strip=True), stream, errors, work,
                                    check_interrupted=check_interrupted)
        if status:
            raise ValueError(errors.read_text(errors='replace'))
        functions, _ = read_export(stream)
        names: dict[str, str] = {}
        for name, expected in cases.items():
            check_interrupted()
            root, = select_roots(functions, source, f'export fn {name}('.encode())
            names[root] = name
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
        if reference is not None:
            compare_summaries(reference.resolve(strict=True), stream, names, work)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Check the ordered ownership effects on a native AIR export.',
                                     epilog='Example: check_ordered_views.py /path/to/zig --reference-air /path/to/body/spike/ownership/air')
    parser.add_argument('compiler', type=Path, help='ownership-export compiler executable')
    parser.add_argument('--reference-air', type=Path, help='compare both modes against the body checker in this air directory')
    def run() -> int:
        args = parser.parse_args()
        try:
            main(args.compiler.resolve(strict=True), args.reference_air)
        except (OSError, RuntimeError, ValueError) as error:
            print(f'ordered views: {error}', file=sys.stderr)
            return 1
        return 0

    raise SystemExit(run_cli(run, usage=parser.format_help()))
