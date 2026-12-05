import argparse
import concurrent.futures
import itertools
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'air'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import facts_digest
import malformed
from structured import InvalidExport, read_export

READER_SOURCE = Path(__file__).resolve().parents[1] / 'facts' / 'jsonl.zig'
MUTANT_BATCH = 200
# Zig rejection reasons and the text of the matching reference rejection: a
# mutant both readers reject must name the reason on both sides or on neither.
MATCHED_REASONS = {'operand_arity': 'requires at least', 'field_pointer_tag': 'no field pointer tag'}


@dataclass(frozen=True)
class Outcome:
    verdict: str
    detail: str


def python_side(path: str) -> tuple[Outcome, dict[str, list] | None, list[tuple[str, str]]]:
    try:
        functions, export_sha256 = read_export(path)
    except InvalidExport as error:
        return Outcome('reject', str(error)), None, []
    except Exception as error:
        return Outcome('reject', f'raises {type(error).__name__} instead of InvalidExport: {error}'), None, []
    digest, per_function = facts_digest.facts_digest(functions, export_sha256)
    return Outcome('accept', digest), functions, per_function


def zig_side(checker: str, path: str, *arguments: str) -> tuple[Outcome, list[tuple[str, str]]]:
    result = subprocess.run([checker, 'facts', *arguments, path], capture_output=True)
    stderr = result.stderr.decode(errors='replace').strip()
    if result.returncode == 1 and stderr.startswith('rejected: '):
        return Outcome('reject', stderr.removeprefix('rejected: ')), []
    if result.returncode != 0:
        return Outcome('error', f'exit {result.returncode}: {stderr[-400:]}'), []
    lines = result.stdout.decode().splitlines()
    if not lines or not lines[0].startswith('facts '):
        return Outcome('error', f'unexpected output: {lines[:1]}'), []
    per_function = [tuple(line.removeprefix('function ').split(' ')) for line in lines[1:]]
    return Outcome('accept', lines[0].removeprefix('facts ')), per_function


def first_difference(python_block: bytes, zig_block: bytes) -> str:
    python_lines = python_block.decode(errors='replace').splitlines()
    zig_lines = zig_block.decode(errors='replace').splitlines()
    for python_line, zig_line in itertools.zip_longest(python_lines, zig_lines):
        if python_line != zig_line:
            return f'python: {python_line!r}\n    zig:    {zig_line!r}'
    return 'blocks are equal; the header differs'


def compare_export(checker: str, path: str) -> tuple[bool, str]:
    python, functions, python_functions = python_side(path)
    zig, zig_functions = zig_side(checker, path, '--functions')
    if python.verdict != zig.verdict:
        return False, f'MISMATCH {path}: python {python.verdict} ({python.detail}), zig {zig.verdict} ({zig.detail})'
    if python.verdict != 'accept':
        return False, f'MISMATCH {path}: not accepted: python {python.detail}; zig {zig.detail}'
    if python.detail == zig.detail:
        return True, f'match {path}: facts {python.detail}'
    python_digests = dict(python_functions)
    zig_digests = dict(zig_functions)
    for name in sorted(python_digests.keys() | zig_digests.keys()):
        if python_digests.get(name) == zig_digests.get(name):
            continue
        if name not in python_digests or name not in zig_digests:
            side = 'python' if name in python_digests else 'zig'
            return False, f'MISMATCH {path}: function {name} only in {side}'
        zig_block = subprocess.run([checker, 'facts', f'--function={name}', path], capture_output=True, check=True).stdout
        python_block = facts_digest.function_block(name, functions[name])
        return False, f'MISMATCH {path}: function {name}, first differing line:\n    {first_difference(python_block, zig_block)}'
    return False, f'MISMATCH {path}: header differs: python {python.detail}, zig {zig.detail}'


def check_mutants(checker: str, directory: str, batch: list[tuple[str, bytes]]) -> list[tuple[str, Outcome, Outcome]]:
    results = []
    descriptor, path = tempfile.mkstemp(suffix='.jsonl', dir=directory)
    os.close(descriptor)
    try:
        for name, data in batch:
            Path(path).write_bytes(data)
            python, _, _ = python_side(path)
            zig, _ = zig_side(checker, path)
            results.append((name, python, zig))
    finally:
        os.unlink(path)
    return results


def batches(items: Iterable[tuple[str, bytes]], size: int) -> Iterator[list[tuple[str, bytes]]]:
    iterator = iter(items)
    while batch := list(itertools.islice(iterator, size)):
        yield batch


def reader_reasons() -> list[str]:
    source = READER_SOURCE.read_text()
    block = re.search(r'pub const Reason = enum \{(.*?)\n\};', source, re.DOTALL)
    if block is None:
        raise ValueError(f'{READER_SOURCE}: no Reason enum')
    return re.findall(r'^\s+(\w+),$', block[1], re.MULTILINE)


def zig_reason(outcome: Outcome) -> str | None:
    match = re.match(r'.*?:\d+: (\w+)', outcome.detail)
    return match[1] if outcome.verdict == 'reject' and match else None


def reasons_disagree(python: Outcome, zig: Outcome) -> bool:
    if python.verdict != 'reject' or zig.verdict != 'reject':
        return False
    reason = zig_reason(zig)
    return any((reason == name) != (text in python.detail) for name, text in MATCHED_REASONS.items())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description='Compare the Zig facts reader with the reference reader.')
    parser.add_argument('--exports', nargs='+', required=True, type=Path, help='directories searched for *.jsonl exports')
    parser.add_argument('--checker', required=True, help='the ownership-checker binary')
    parser.add_argument('--jobs', type=int, default=os.cpu_count() or 1)
    options = parser.parse_args(argv)
    checker = str(Path(options.checker).resolve())
    exports = sorted(str(path) for directory in options.exports for path in directory.rglob('*.jsonl'))
    if not exports:
        print('no exports found', file=sys.stderr)
        return 2

    failures = 0
    with concurrent.futures.ProcessPoolExecutor(options.jobs) as pool:
        for ok, report in pool.map(compare_export, itertools.repeat(checker), exports):
            failures += not ok
            print(report, flush=True)
        print(f'exports: {len(exports)} compared, {len(exports) - failures} match', flush=True)

        directory = tempfile.mkdtemp(prefix='compare-facts-', dir=os.environ.get('TMPDIR'))
        try:
            outcomes: list[tuple[str, Outcome, Outcome]] = []
            for results in pool.map(check_mutants, itertools.repeat(checker), itertools.repeat(directory),
                                    batches(malformed.mutants(), MUTANT_BATCH)):
                outcomes.extend(results)
        finally:
            shutil.rmtree(directory)

    disagreements = [(name, python, zig) for name, python, zig in outcomes
                     if python.verdict != zig.verdict or python.detail != zig.detail and python.verdict == 'accept'
                     or reasons_disagree(python, zig)]
    python_rejects = sum(python.verdict == 'reject' for _, python, _ in outcomes)
    python_crashes = [(name, python) for name, python, _ in outcomes if python.detail.startswith('raises ')]
    zig_rejects = sum(zig.verdict == 'reject' for _, _, zig in outcomes)
    reasons = Counter(reason for _, _, zig in outcomes if (reason := zig_reason(zig)))
    unexercised = [reason for reason in reader_reasons() if reason not in reasons]
    print(f'mutants: {len(outcomes)} checked; python rejects {python_rejects}, zig rejects {zig_rejects}, '
          f'both accept with equal facts {sum(python.verdict == zig.verdict == "accept" and python.detail == zig.detail for _, python, zig in outcomes)}, '
          f'disagreements {len(disagreements)}')
    print(f'python rejections raising another exception than InvalidExport: {len(python_crashes)}'
          + (f' (first: {python_crashes[0][0]}: {python_crashes[0][1].detail})' if python_crashes else ''))
    print(f'zig rejection reasons exercised: {len(reasons)} of {len(reasons) + len(unexercised)}'
          + (f'; not exercised: {", ".join(unexercised)}' if unexercised else ''))
    for name, python, zig in disagreements:
        print(f'DISAGREE {name}: python {python.verdict} ({python.detail[-200:]}), zig {zig.verdict} ({zig.detail[-200:]})')
    return 1 if failures or disagreements or unexercised else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
