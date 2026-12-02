import argparse
import hashlib
import json
import sys
from pathlib import Path

SPIKE = Path(__file__).resolve().parents[1]
CORPORA = SPIKE / 'corpora'
LOCK = CORPORA / 'corpora.lock.json'


BPOZ_REVISION = '391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa'
EXPECTATIONS = {'accepted': 'valid', 'unproven': 'valid', 'rejected': 'invalid'}


def header(path: Path) -> dict[str, str]:
    fields = {}
    for line in path.read_text().splitlines()[:4]:
        name, separator, value = line.removeprefix('// ').partition(': ')
        if not line.startswith('// ') or not separator:
            raise ValueError(f'{path}: malformed header line: {line}')
        fields[name] = value
    if fields.get('expect') not in EXPECTATIONS or 'property' not in fields:
        raise ValueError(f'{path}: header needs expect (accepted, rejected or unproven) and property')
    return fields


def entry(path: Path, **fields: object) -> dict[str, object]:
    return {'id': str(path.relative_to(SPIKE).with_suffix('')), 'base': 'repo', 'source': str(path.relative_to(SPIKE)),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), **fields}


def fixtures() -> list[dict[str, object]]:
    return [entry(path, build='obj', entry='all', expect=EXPECTATIONS[header(path)['expect']],
                  mode='strict' if header(path)['property'].startswith('strict mode') else 'default')
            for path in sorted((SPIKE / 'fixtures').glob('*/*.zig'))]


def clients() -> list[dict[str, object]]:
    return [entry(path, build='exe', entry='pub fn main(', expect=EXPECTATIONS[header(path)['expect']],
                  rule='R1' if header(path)['expect'] == 'rejected' else None,
                  modules=[[name, 'bpoz', f'libs/{name}/src/root.zig'] for name in ('sqlite', 'stdx')
                           if f'@import("{name}")' in path.read_text()])
            for path in sorted((SPIKE / 'bpoz').glob('*.zig'))]


GENERATED = {'fixtures': fixtures, 'clients': clients}


def main() -> int:
    parser = argparse.ArgumentParser(description='Pin ownership corpora. Regenerates the fixtures and clients manifests from their file headers, then records the SHA-256 of each named cases.jsonl in corpora.lock.json.',
                                     epilog='Example: pin.py fixtures clients rust-parity')
    parser.add_argument('corpus', nargs='+', help='corpus directory name under spike/ownership/corpora')
    args = parser.parse_args()
    lock = json.loads(LOCK.read_text()) if LOCK.exists() else {'corpora': {}}
    lock['inputs'] = {'bpoz': {'revision': BPOZ_REVISION}}
    for corpus in args.corpus:
        manifest = CORPORA / corpus / 'cases.jsonl'
        if corpus in GENERATED:
            manifest.parent.mkdir(exist_ok=True)
            manifest.write_text(''.join(json.dumps(case, sort_keys=True) + '\n' for case in GENERATED[corpus]()))
        if not manifest.is_file():
            print(f'pin: {manifest} does not exist', file=sys.stderr)
            return 1
        lock['corpora'].setdefault(corpus, {})['manifest_sha256'] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    LOCK.write_text(json.dumps(lock, indent=1, sort_keys=True) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
