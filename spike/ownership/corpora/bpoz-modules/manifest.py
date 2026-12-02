import argparse
import base64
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


def fixture_identifier(path: str) -> str:
    name = Path(path).name.removesuffix('.base64')
    return name.replace('-', '_').replace('.', '_')


def fixtures_source(bpoz: Path, paths: list[str], owner: str) -> str:
    lines = ['fn zeros(comptime length: usize) *const [length:0]u8 {',
             '    const bytes: [length:0]u8 = @splat(0);',
             '    return &bytes;',
             '}']
    for path in sorted(paths):
        decoded = base64.b64decode(require_file(bpoz, path, owner).read_bytes())
        lines.append(f'pub const {fixture_identifier(path)} = zeros({len(decoded)});')
    return '\n'.join(lines) + '\n'


def import_target(spec: str) -> str:
    return spec.rpartition('=')[2]


def closure(registry: dict, imports: list[str], owner: str) -> list[str]:
    seen: set[str] = set()
    pending = [import_target(spec) for spec in imports]
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        if name not in registry:
            raise ValueError(f'{owner}: import {name} is not in the module registry')
        seen.add(name)
        pending.extend(import_target(spec) for spec in registry[name]['imports'])
    return sorted(seen)


def module_entry(bpoz: Path, name: str, spec: dict) -> dict:
    entry = {'name': name, 'imports': spec['imports']}
    if 'generated' in spec:
        entry['generated_source'] = spec['generated']
    elif 'fixtures_from' in spec:
        entry['generated_source'] = fixtures_source(bpoz, spec['fixtures_from'], f'module {name}')
    else:
        require_file(bpoz, spec['path'], f'module {name}')
        entry.update(base=spec['base'], path=spec['path'])
    return entry


def cases(bpoz: Path, table: dict) -> list[dict]:
    present = sorted(path.name for path in (bpoz / 'libs').iterdir() if path.is_dir())
    libraries, excluded, registry = table['libraries'], table['excluded'], table['modules']
    accounted = sorted(set(libraries) | set(excluded))
    if set(libraries) & set(excluded) or accounted != present:
        raise ValueError(f'modules.json does not cover libs/ exactly once: {sorted(set(present) ^ set(accounted))}')
    result = []
    used: set[str] = set()
    for library, entry in sorted(libraries.items()):
        source = require_file(bpoz, entry['root'], library)
        names = closure(registry, entry['imports'], library)
        used.update(names)
        result.append({
            'id': library, 'base': 'bpoz', 'source': entry['root'],
            'sha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'build': 'test', 'entry': 'all',
            'judge': 'root', 'expect': 'valid', 'libc': entry['libc'],
            'modules': [module_entry(bpoz, name, registry[name]) for name in names],
            'root_imports': entry['imports']})
    if unused := sorted(set(registry) - used):
        raise ValueError(f'modules.json registers modules no case reaches: {unused}')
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
