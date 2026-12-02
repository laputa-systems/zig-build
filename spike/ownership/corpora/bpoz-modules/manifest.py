import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PINNED_REVISION = '391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa'


def verify_checkout(bpoz: Path) -> None:
    result = subprocess.run(['git', '-C', str(bpoz), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True)
    if result.stdout.strip() != PINNED_REVISION:
        raise ValueError(f'{bpoz} is at {result.stdout.strip()}, expected {PINNED_REVISION}')
    dirty = subprocess.run(['git', '-C', str(bpoz), 'status', '--porcelain', '--untracked-files=all', '--', 'libs'],
                           capture_output=True, text=True, check=True).stdout
    if dirty:
        raise ValueError(f'{bpoz}: libs/ differs from the pinned revision')


def require_file(bpoz: Path, relative: str, owner: str) -> Path:
    path = bpoz / relative
    if not path.is_file():
        raise ValueError(f'{owner}: {relative} is not a file in the checkout')
    return path


def cases(bpoz: Path, table: dict) -> list[dict]:
    present = sorted(path.name for path in (bpoz / 'libs').iterdir() if path.is_dir())
    libraries, excluded = table['libraries'], table['excluded']
    accounted = sorted(set(libraries) | set(excluded))
    if set(libraries) & set(excluded) or accounted != present:
        raise ValueError(f'modules.json does not cover libs/ exactly once: {sorted(set(present) ^ set(accounted))}')
    result = []
    for library, entry in sorted(libraries.items()):
        source = require_file(bpoz, entry['root'], library)
        for name, path in entry['imports']:
            require_file(bpoz, path, f'{library} import {name}')
        result.append({
            'id': library, 'base': 'bpoz', 'source': entry['root'],
            'sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'build': 'test', 'entry': 'all',
            'judge': 'root', 'expect': 'valid', 'libc': entry['libc'],
            'modules': [[name, 'bpoz', path] for name, path in entry['imports']]})
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Regenerate bpoz-modules/cases.jsonl and excluded.jsonl from modules.json for a pinned big-pile-of-zig checkout.',
        epilog='Example: manifest.py /path/to/big-pile-of-zig')
    parser.add_argument('bpoz', type=Path, help='checkout at the pinned revision')
    args = parser.parse_args()
    bpoz = args.bpoz.resolve()
    table = json.loads((HERE / 'modules.json').read_text())
    verify_checkout(bpoz)
    produced = cases(bpoz, table)
    (HERE / 'cases.jsonl').write_text(''.join(json.dumps(case, sort_keys=True) + '\n' for case in produced))
    (HERE / 'excluded.jsonl').write_text(''.join(
        json.dumps({'library': library, 'cause': cause}, sort_keys=True) + '\n'
        for library, cause in sorted(table['excluded'].items())))
    print(f'{len(produced)} cases, {len(table["excluded"])} excluded')
    return 0


if __name__ == '__main__':
    sys.exit(main())
