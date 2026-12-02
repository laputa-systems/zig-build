import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate

COMPILE_SECONDS = 180
RUN_SECONDS = 20
OUTPUT_LIMIT = 4000
REMOTE_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
MAX_OPERATOR_SHARE = 0.4
ADDRESS = re.compile(r'0x[0-9a-f]+')
FAULTS = ('segfault', 'general-protection', 'double-free', 'invalid-free', 'wrong-extent', 'panic', 'allocator-report')

SIGNATURES = (
    ('segfault', re.compile(r'Segmentation fault at address')),
    ('general-protection', re.compile(r'General protection exception')),
    ('double-free', re.compile(r'Double free detected|Unrecoverable double free')),
    ('invalid-free', re.compile(r'panic: Invalid free')),
    ('wrong-extent', re.compile(r'does not match free size|alignment \d+ does not match free alignment')),
    ('panic', re.compile(r'panic: ')),
)


def classify(returncode: int, output: str) -> tuple[str, str]:
    if 'fixture-start\n' not in output:
        return 'not-started', ''
    for name, pattern in SIGNATURES:
        found = pattern.search(output)
        if found:
            lines = output[found.start():].splitlines()
            frame = next((ln for ln in lines[1:] if re.match(r'/.*:\d+:\d+: 0x', ln)), '')
            return name, (lines[0][:120] + ' @ ' + Path(frame.split(':')[0]).name + frame[len(frame.split(':')[0]):].split(': 0x')[0])[:200] if frame else lines[0][:160]
    if 'error(' in output and 'leaked' not in output:
        return 'allocator-report', ''
    if 'leaked' in output or 'leak' in output.lower():
        return 'leak', ''
    if returncode == 124 or returncode == -9:
        return 'timeout', ''
    if returncode != 0:
        return 'abnormal-exit', f'exit {returncode}'
    return 'clean', ''


def execute(binary: Path) -> tuple[int, str]:
    try:
        result = subprocess.run([str(binary)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=RUN_SECONDS)
    except subprocess.TimeoutExpired:
        return 124, ''
    return result.returncode, result.stdout.decode('utf-8', errors='replace')


def evaluate(row: dict, gen: Path, zig: str, work: Path) -> dict:
    stem = row['id']
    source = gen / f'{stem}.zig'
    binary = work / 'bin' / stem
    binary.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env['ZIG_GLOBAL_CACHE_DIR'] = str(work / 'global')
    argv = [zig, 'build-exe', '-O', 'Debug', f'-femit-bin={binary}', '--cache-dir', str(work / 'cache'),
            '--global-cache-dir', str(work / 'global'), str(source)]
    try:
        built = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=COMPILE_SECONDS, cwd=work)
    except subprocess.TimeoutExpired:
        return {'id': stem, 'class': 'compile-timeout', 'detail': ''}
    if built.returncode != 0:
        text = built.stdout.decode('utf-8', errors='replace')
        return {'id': stem, 'class': 'compile-error', 'detail': text[:OUTPUT_LIMIT]}
    first_code, first_out = execute(binary)
    first = classify(first_code, first_out)
    result = {'id': stem, 'class': first[0], 'detail': first[1], 'exit': first_code}
    if first[0] not in ('clean',):
        second_code, second_out = execute(binary)
        second = classify(second_code, second_out)
        result['repeat'] = second[0]
        if second[0] not in FAULTS:
            result['class'] = 'irreproducible'
    if first[0] != 'clean':
        result['output'] = first_out[:OUTPUT_LIMIT]
    binary.unlink(missing_ok=True)
    return result


def load_index(gen: Path) -> list[dict]:
    return [json.loads(line) for line in (gen / 'index.jsonl').read_text().splitlines()]


def load_results(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    return {entry['id']: entry for entry in (json.loads(line) for line in path.read_text().splitlines() if line)}


def run_all(gen: Path, zig: str, work: Path, results: Path, jobs: int) -> int:
    gen = gen.resolve()
    work = work.resolve()
    index = load_index(gen)
    done = load_results(results)
    work.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()

    def one(row: dict) -> dict:
        outcome = evaluate(row, gen, zig, work)
        with lock:
            with results.open('a') as handle:
                handle.write(json.dumps(outcome, sort_keys=True) + '\n')
        return outcome

    valid = [row for row in index if row['parent'] is None and row['id'] not in done]
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        for outcome in pool.map(one, valid):
            done[outcome['id']] = outcome
    broken = sorted(i for i, r in done.items() if i.endswith('_valid') and r['class'] != 'clean')
    if broken:
        for stem in broken:
            print(f'oracle: valid program {stem} is {done[stem]["class"]}: {done[stem]["detail"][:200]}', file=sys.stderr)
    mutants = [row for row in index if row['parent'] is not None and row['id'] not in done
               and done.get(row['parent'], {}).get('class') == 'clean']
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        for outcome in pool.map(one, mutants):
            done[outcome['id']] = outcome
    return 1 if broken else 0


def remote(args: argparse.Namespace) -> int:
    base = args.scratch
    quoted = shlex.quote
    prefix = f'PATH={REMOTE_PATH}; ulimit -v 8000000; '
    pack = subprocess.Popen(['tar', '--no-xattrs', '-C', str(args.gen), '-cf', '-', '.'], stdout=subprocess.PIPE)
    setup = f'{prefix}mkdir -p {base}/gen && tar -C {base}/gen -xf - && '
    subprocess.run(['ssh', '-o', 'BatchMode=yes', args.host, setup + 'true'], stdin=pack.stdout, check=True)
    pack.wait()
    for name in ('generate.py', 'oracle.py'):
        data = (HERE / name).read_bytes()
        subprocess.run(['ssh', '-o', 'BatchMode=yes', args.host, f'{prefix}cat > {base}/{name}'], input=data, check=True)
    command = (f'{prefix}cd {base} && python3 -B oracle.py run --gen gen --zig {quoted(args.zig)} --work work '
               f'--results results.jsonl --jobs {args.jobs}')
    status = subprocess.run(['ssh', '-o', 'BatchMode=yes', args.host, command]).returncode
    fetched = subprocess.run(['ssh', '-o', 'BatchMode=yes', args.host, f'cat {base}/results.jsonl'],
                             stdout=subprocess.PIPE, check=True).stdout
    args.results.write_bytes(fetched)
    return status


def finalize(args: argparse.Namespace) -> int:
    index = load_index(args.gen)
    results = load_results(args.results)
    digest = lambda stem: hashlib.sha256((args.gen / f'{stem}.zig').read_bytes()).hexdigest()
    ops = list(generate.OPERATORS)
    stats = {op: {'generated': 0, 'kept': 0, 'discarded-clean': 0, 'other': 0} for op in ops}
    kept_mutants = []
    for row in index:
        if row['parent'] is None:
            continue
        stats[row['op']]['generated'] += 1
        outcome = results.get(row['id'])
        if outcome is None:
            stats[row['op']]['other'] += 1
        elif outcome['class'] == 'clean':
            stats[row['op']]['discarded-clean'] += 1
        elif outcome['class'] in FAULTS:
            kept_mutants.append((row, outcome))
        else:
            stats[row['op']]['other'] += 1
    kept_mutants = cap_shares(kept_mutants)
    for row, _ in kept_mutants:
        stats[row['op']]['kept'] += 1
    parents = {row['parent'] for row, _ in kept_mutants}
    valid_rows = [row for row in index if row['parent'] is None and row['id'] in parents
                  and results.get(row['id'], {}).get('class') == 'clean']
    keep_ids = {row['id'] for row in valid_rows}
    kept_mutants = [(row, outcome) for row, outcome in kept_mutants if row['parent'] in keep_ids]
    cases = []
    for row in index:
        stem = row['id']
        if row['parent'] is None and stem in keep_ids:
            cases.append({'id': stem, 'base': 'mutants', 'source': f'{stem}.zig', 'sha256': digest(stem),
                          'build': 'exe', 'entry': 'pub fn main(', 'expect': 'valid'})
    for row, _ in kept_mutants:
        stem = row['id']
        cases.append({'id': stem, 'base': 'mutants', 'source': f'{stem}.zig', 'sha256': digest(stem),
                      'build': 'exe', 'entry': 'pub fn main(', 'expect': 'invalid', 'rule': row['rule']})
    order = {row['id']: n for n, row in enumerate(index)}
    cases.sort(key=lambda c: order[c['id']])
    for case in cases:
        text = (args.gen / case['source']).read_text()
        if text.count('pub fn main(') != 1:
            raise ValueError(f'{case["id"]}: pub fn main( must occur once')
    (args.out / 'cases.jsonl').write_text(''.join(json.dumps(c, sort_keys=True) + '\n' for c in cases))
    ground = []
    for row, outcome in kept_mutants:
        ground.append({'id': row['id'], 'parent': row['parent'], 'operator': row['op'], 'rule': row['rule'],
                       'fault': outcome['class'], 'repeat': outcome.get('repeat', outcome['class']), 'detail': ADDRESS.sub('0x', outcome['detail']), 'allocator': row['cfg']})
    ground.sort(key=lambda g: order[g['id']])
    (args.out / 'oracle.jsonl').write_text(''.join(json.dumps(g, sort_keys=True) + '\n' for g in ground))
    zig_sha = args.zig_sha256
    lock = {'seed': args.seed, 'count': args.count, 'compiler': {'version': args.zig_version, 'sha256': zig_sha},
            'run_seconds': RUN_SECONDS, 'valid_programs': len(valid_rows), 'mutants': len(kept_mutants)}
    (args.out / 'mutants.lock.json').write_text(json.dumps(lock, indent=1, sort_keys=True) + '\n')
    report = {'stats': stats, 'valid_kept': len(valid_rows), 'valid_generated': sum(1 for r in index if r['parent'] is None),
              'kept': len(kept_mutants),
              'faults': dict(sorted(count_by(ground, 'fault').items())),
              'kept_by_operator': dict(sorted(count_by(ground, 'operator').items()))}
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0


def count_by(rows: list[dict], key: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows:
        out[row[key]] = out.get(row[key], 0) + 1
    return out


def cap_shares(kept: list[tuple[dict, dict]]) -> list[tuple[dict, dict]]:
    total = len(kept)
    limit = int(total * MAX_OPERATOR_SHARE)
    by_op: dict[str, list] = {}
    for item in kept:
        by_op.setdefault(item[0]['op'], []).append(item)
    for op, items in by_op.items():
        if len(items) > limit:
            ranked = sorted(items, key=lambda it: hashlib.sha256(it[0]['id'].encode()).hexdigest())
            drop = {it[0]['id'] for it in ranked[limit:]}
            kept = [it for it in kept if it[0]['id'] not in drop]
    return kept


def maccheck(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(args.repo / 'spike/ownership/score'))
    import score
    if args.cases:
        ids = [json.loads(line)['id'] for line in args.cases.read_text().splitlines()]
    else:
        ids = [row['id'] for row in load_index(args.gen)]
    if args.sample and len(ids) > args.sample:
        step = len(ids) / args.sample
        ids = [ids[int(n * step)] for n in range(args.sample)]
    scratch = args.scratch
    failures = []
    for stem in ids:
        work = scratch / 'check'
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        argv = [str(args.zig), 'build-exe', '-target', 'x86_64-linux', '-O', 'Debug', '-fno-llvm', '-fno-emit-bin',
                '-fno-incremental', '--cache-dir', str(scratch / 'cache'), '--global-cache-dir', str(scratch / 'global'),
                str(args.gen / f'{stem}.zig')]
        code, _ = score.run_capped(argv, work / 'out.txt', work / 'err.txt')
        if code != 0:
            failures.append((stem, (work / 'err.txt').read_text(errors='replace')[:300]))
    print(json.dumps({'checked': len(ids), 'failed': len(failures)}))
    for stem, text in failures:
        print(stem, text, file=sys.stderr)
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='command', required=True)
    run = sub.add_parser('run')
    run.add_argument('--gen', type=Path, required=True)
    run.add_argument('--zig', required=True)
    run.add_argument('--work', type=Path, required=True)
    run.add_argument('--results', type=Path, required=True)
    run.add_argument('--jobs', type=int, default=3)
    rem = sub.add_parser('remote')
    rem.add_argument('--gen', type=Path, required=True)
    rem.add_argument('--host', default='lisa')
    rem.add_argument('--scratch', required=True)
    rem.add_argument('--zig', required=True)
    rem.add_argument('--results', type=Path, required=True)
    rem.add_argument('--jobs', type=int, default=3)
    fin = sub.add_parser('finalize')
    fin.add_argument('--gen', type=Path, required=True)
    fin.add_argument('--results', type=Path, required=True)
    fin.add_argument('--out', type=Path, required=True)
    fin.add_argument('--seed', type=int, required=True)
    fin.add_argument('--count', type=int, required=True)
    fin.add_argument('--zig-sha256', required=True)
    fin.add_argument('--zig-version', required=True)
    mac = sub.add_parser('maccheck')
    mac.add_argument('--gen', type=Path, required=True)
    mac.add_argument('--zig', type=Path, required=True)
    mac.add_argument('--repo', type=Path, required=True)
    mac.add_argument('--scratch', type=Path, required=True)
    mac.add_argument('--cases', type=Path)
    mac.add_argument('--sample', type=int, default=0)
    args = ap.parse_args()
    if args.command == 'run':
        return run_all(args.gen, args.zig, args.work, args.results, args.jobs)
    if args.command == 'remote':
        return remote(args)
    if args.command == 'finalize':
        return finalize(args)
    return maccheck(args)


if __name__ == '__main__':
    raise SystemExit(main())
