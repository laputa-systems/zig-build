"""Compares the contract loaders: declared_contracts.py, through contract_digest.py, and `ownership-checker
contracts DIR`. Each mutant changes one node of one contract file (a deleted or unknown key, a value of another
type, an empty or repeated list, an uppercase digest, a smaller integer) and both loaders must accept or reject it
alike, with equal digests when they accept. The name contracts file is not mutated: it serves only the textual
checker, and the port skips it. Exit status: 0 when the loaders agree on every mutant, 1 otherwise."""

import argparse
import concurrent.futures
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'air'))

from contract_digest import digest
from declared_contracts import CONTRACT_DIRECTORY

REPLACEMENTS = (None, True, 0, -1, '', 'x', [], {}, 2.5)


def mutants(document: object) -> list[tuple[str, object]]:
    found: list[tuple[str, object]] = []

    def visit(node: object, path: tuple, replace) -> None:
        label = '/'.join(str(step) for step in path)
        for value in REPLACEMENTS:
            if value != node or type(value) is not type(node):
                found.append((f'{label}={json.dumps(value)}', replace(value)))
        if isinstance(node, str) and node != node.upper():
            found.append((f'{label} upper', replace(node.upper())))
        if type(node) is int:
            found.append((f'{label}-1', replace(node - 1)))
        if isinstance(node, list) and node:
            found.append((f'{label} repeat', replace(node + node[:1])))
            for index, item in enumerate(node):
                visit(item, path + (index,), lambda value, index=index: replace(node[:index] + [value] + node[index + 1:]))
        if isinstance(node, dict):
            found.append((f'{label} +unknown', replace({**node, 'unknown': 'x'})))
            for key, item in node.items():
                found.append((f'{label} -{key}', replace({k: v for k, v in node.items() if k != key})))
                visit(item, path + (key,), lambda value, key=key: replace({**node, key: value}))

    visit(document, (), lambda value: value)
    return found


def python_digest(directory: Path) -> str | None:
    try:
        return digest(directory)
    except ValueError:
        return None


def zig_digest(checker: str, directory: Path) -> str | None:
    run = subprocess.run([checker, 'contracts', str(directory)], capture_output=True, text=True)
    if run.returncode == 1:
        return None
    if run.returncode != 0:
        raise RuntimeError(f'{checker} exited {run.returncode}: {run.stderr.strip()}')
    return run.stdout.strip().removeprefix('contracts ')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checker', required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=8)
    args = parser.parse_args()
    sources = sorted(CONTRACT_DIRECTORY.glob('*.json'))
    cases: list[tuple[str, Path]] = []
    shutil.rmtree(args.work, ignore_errors=True)
    for source in sources:
        document = json.loads(source.read_text())
        if set(document) == {'name_contracts'}:
            continue
        for label, mutated in mutants(document):
            directory = args.work / str(len(cases))
            directory.mkdir(parents=True)
            for other in sources:
                shutil.copyfile(other, directory / other.name)
            (directory / source.name).write_text(json.dumps(mutated, indent=2))
            cases.append((f'{source.name} {label}', directory))
    expected = [python_digest(directory) for _, directory in cases]
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        found = list(pool.map(lambda case: zig_digest(args.checker, case[1]), cases))
    differing = [(label, want, got) for (label, _), want, got in zip(cases, expected, found) if want != got]
    rejected = sum(want is None for want in expected)
    print(f'mutants {len(cases)}  rejected by the reference {rejected}  differing {len(differing)}')
    for label, want, got in differing[:20]:
        print(f'differs {label}: reference {want or "rejects"}, port {got or "rejects"}')
    if not differing:
        shutil.rmtree(args.work)
    return 1 if differing else 0


if __name__ == '__main__':
    sys.exit(main())
