import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def verdict(source: Path, out_dir: Path) -> str:
    run = subprocess.run(['rustc', '--edition', '2024', '--emit=metadata', '--out-dir', str(out_dir),
                          '--error-format=json', str(source)], capture_output=True, text=True)
    codes = set()
    for line in run.stderr.splitlines():
        if not line.startswith('{'):
            continue
        diagnostic = json.loads(line)
        if diagnostic.get('level') != 'error' or diagnostic.get('message', '').startswith('aborting due to'):
            continue
        codes.add((diagnostic.get('code') or {}).get('code', 'uncoded'))
    if run.returncode == 0 and not codes:
        return 'accepted'
    return ','.join(sorted(codes)) or f'exit-{run.returncode}'


def main() -> int:
    expected = json.loads((HERE / 'rustc.json').read_text())
    stems = sorted(path.stem for path in HERE.glob('*.rs'))
    failures = [f'{stem}: no entry in rustc.json' for stem in stems if stem not in expected]
    failures += [f'{stem}: rustc.json entry has no .rs file' for stem in expected if stem not in stems]
    failures += [f'{stem}: no Zig file' for stem in stems if not (HERE / f'{stem}.zig').is_file()]
    scratch_root = ROOT / '.work' / 'tmp'
    scratch_root.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix='rust-parity-', dir=scratch_root))
    try:
        for stem in stems:
            if stem not in expected:
                continue
            got = verdict(HERE / f'{stem}.rs', scratch)
            if got != expected[stem]:
                failures.append(f'{stem}: expected {expected[stem]}, rustc gave {got}')
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    for failure in failures:
        print(failure, file=sys.stderr)
    print(f'check_rust: {len(stems)} twins, {len(failures)} mismatches')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
