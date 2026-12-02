import argparse
import collections
import concurrent.futures
import dataclasses
import functools
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts'))
from process import check_interrupted, run_cli
SPIKE = ROOT / 'spike/ownership'
CORPORA = SPIKE / 'corpora'
LOCK = CORPORA / 'corpora.lock.json'
AUTHORED = frozenset({'fixtures', 'clients', 'rust-parity'})
VISIT_BUDGET = 200_000
ALTERNATIVES = 4
MEMORY_LIMIT_BYTES = 4 << 30
POLL_SECONDS = 0.1


class ScoreError(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Module:
    name: str
    path: Path | None
    imports: tuple[str, ...] = ()
    generated_source: str | None = None


@dataclasses.dataclass(frozen=True)
class Case:
    corpus: str
    id: str
    source: Path
    sha256: str
    build: str
    entry: str
    expect: str
    rule: str | None = None
    mode: str = 'default'
    modules: tuple[Module, ...] = ()
    root_imports: tuple[str, ...] | None = None
    libc: bool = False
    judge: str = 'case'

    @property
    def slice(self) -> str:
        if self.corpus in AUTHORED:
            return 'dev'
        bucket = int(hashlib.sha256(f'{self.corpus}/{self.id}'.encode()).hexdigest()[:8], 16) % 5
        return 'dev' if bucket == 0 else 'held-out'


@dataclasses.dataclass(frozen=True)
class Record:
    corpus: str
    id: str
    root: str
    slice: str
    expect: str
    rule: str | None
    verdict: str
    rules: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    contracts: tuple[str, ...] = ()
    interpreted_instances: int = 0
    trusted_instances: int = 0
    visits: int = 0
    export_seconds: float = 0.0
    plain_seconds: float = 0.0
    checker_seconds: float = 0.0
    export_bytes: int = 0

    @property
    def outcome(self) -> str:
        if self.expect == 'invalid':
            if self.verdict == 'accepted':
                return 'wrong-acceptance'
            if self.verdict == 'rejected' and (self.rule is None or self.rule in self.rules):
                return 'rejected-right'
            return 'invalid-missed'
        if self.verdict == 'accepted':
            return 'accepted-right'
        return 'false-rejection' if self.verdict == 'rejected' else 'valid-missed'


def load_cases(corpus: str, roots: dict[str, Path], corpora: Path = CORPORA, lock: Path = LOCK) -> list[Case]:
    manifest = corpora / corpus / 'cases.jsonl'
    pins = json.loads(lock.read_text())['corpora']
    if corpus not in pins:
        raise ScoreError(f'{corpus}: corpus is not pinned in {lock.name}')
    data = manifest.read_bytes()
    if hashlib.sha256(data).hexdigest() != pins[corpus]['manifest_sha256']:
        raise ScoreError(f'{corpus}: cases.jsonl does not match its pin')
    cases = []
    for line in data.decode().splitlines():
        entry = json.loads(line)
        base = entry.pop('base')
        if base not in roots:
            raise ScoreError(f'{corpus}: case {entry["id"]} needs the {base} input root')
        modules = tuple(decode_module(module, roots, corpus) for module in entry.pop('modules', []))
        root_imports = entry.pop('root_imports', None)
        cases.append(Case(corpus=corpus, source=roots[base] / entry.pop('source'), modules=modules,
                          root_imports=None if root_imports is None else tuple(root_imports), **entry))
    if not cases:
        raise ScoreError(f'{corpus}: corpus is empty')
    if len({case.id for case in cases}) != len(cases):
        raise ScoreError(f'{corpus}: duplicate case id')
    return cases


def decode_module(module: list | dict, roots: dict[str, Path], corpus: str) -> Module:
    if isinstance(module, list):
        name, base, path = module
        return Module(name, roots[base] / path)
    imports = tuple(module.get('imports', ()))
    if 'generated_source' in module:
        return Module(module['name'], None, imports, module['generated_source'])
    if module['base'] not in roots:
        raise ScoreError(f'{corpus}: module {module["name"]} needs the {module["base"]} input root')
    return Module(module['name'], roots[module['base']] / module['path'], imports)


def verify_inputs(roots: dict[str, Path], lock: Path = LOCK) -> None:
    for name, pin in json.loads(lock.read_text())['inputs'].items():
        if name not in roots:
            continue
        git = ['git', '-C', str(roots[name])]
        revision = subprocess.run([*git, 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
        if revision != pin['revision']:
            raise ScoreError(f'{name}: checkout is at {revision}, pinned {pin["revision"]}')
        if subprocess.run([*git, 'status', '--porcelain', '--untracked-files=no'], capture_output=True, text=True, check=True).stdout:
            raise ScoreError(f'{name}: checkout has changes to tracked files')


def verify_source(case: Case) -> None:
    if not case.source.is_file():
        raise ScoreError(f'{case.corpus}/{case.id}: missing source {case.source}')
    if hashlib.sha256(case.source.read_bytes()).hexdigest() != case.sha256:
        raise ScoreError(f'{case.corpus}/{case.id}: source does not match its pin')


class MemoryLimitExceeded(Exception):
    pass


def group_rss_bytes(group: int) -> int:
    if sys.platform == 'linux':
        total = 0
        page = os.sysconf('SC_PAGE_SIZE')
        for entry in os.scandir('/proc'):
            if not entry.name.isdigit():
                continue
            try:
                stat = Path(entry.path, 'stat').read_text()
                if int(stat.rsplit(') ', 1)[1].split()[2]) == group:
                    total += int(Path(entry.path, 'statm').read_text().split()[1]) * page
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
        return total
    if sys.platform != 'darwin':
        raise ScoreError(f'memory limits are implemented for Linux and macOS, not {sys.platform}')
    listing = subprocess.run(['ps', '-axo', 'pgid=,rss='], capture_output=True, text=True, check=True).stdout
    return sum(int(rss) * 1024 for pgid, rss in (line.split() for line in listing.splitlines()) if int(pgid) == group)


def run_capped(argv: list[str], output: Path, errors: Path, limit_bytes: int = MEMORY_LIMIT_BYTES) -> tuple[int, float]:
    check_interrupted()
    start = time.monotonic()
    with output.open('wb') as out, errors.open('wb') as err:
        process = subprocess.Popen(argv, cwd=ROOT, stdout=out, stderr=err, start_new_session=True)
        try:
            while process.poll() is None:
                check_interrupted()
                if group_rss_bytes(process.pid) > limit_bytes:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise MemoryLimitExceeded(argv[0])
                time.sleep(POLL_SECONDS)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise
    return process.returncode, time.monotonic() - start


def compile_argv(compiler: Path, case: Case, work: Path, export: bool) -> list[str]:
    command = {'exe': ['build-exe'], 'obj': ['build-obj'], 'test': ['test', '--test-no-exec']}[case.build]
    argv = [str(compiler), *command, '-target', 'x86_64-linux-musl' if case.libc else 'x86_64-linux', '-O', 'Debug',
            '-fno-llvm', '-fno-emit-bin', '-fno-incremental', '-fstrip',
            '--cache-dir', str(work / ('cache' if export else 'plain-cache')),
            '--global-cache-dir', str(work / ('global' if export else 'plain-global'))]
    if export:
        argv.append('--ownership-export')
    if case.libc:
        argv.append('-lc')
    if case.modules:
        root_imports = case.root_imports if case.root_imports is not None else tuple(module.name for module in case.modules)
        for name in root_imports:
            argv.extend(('--dep', name))
        argv.append(f'-Mroot={case.source}')
        for module in case.modules:
            for name in module.imports:
                argv.extend(('--dep', name))
            path = module.path
            if module.generated_source is not None:
                path = work / 'generated' / f'{module.name}.zig'
                path.parent.mkdir(exist_ok=True)
                path.write_text(module.generated_source)
            argv.append(f'-M{module.name}={path}')
    else:
        argv.append(str(case.source))
    return argv


def export_failure(errors: Path) -> str:
    text = errors.read_text(errors='replace')
    marker = 'unable to export ownership facts: '
    if marker in text:
        return 'export:' + text.split(marker, 1)[1].split()[0]
    if '--ownership-export requires' in text:
        return 'export:unsupported-build-mode'
    return 'export:compile-error'


def select_roots(functions, case: Case) -> list[str]:
    file_id = f'root:{case.source.name}'
    entries = [(identity, bodies[0]) for identity, bodies in functions.items()
               if len(bodies) == 1 and bodies[0].declaration.startswith(file_id + '::')]
    if case.entry != 'all':
        data = case.source.read_bytes()
        marker = case.entry.encode()
        if data.count(marker) != 1:
            raise ScoreError(f'{case.corpus}/{case.id}: entry marker must occur once')
        declaration = f'{file_id}::@{data.index(marker)}'
        entries = [(identity, function) for identity, function in entries if function.declaration == declaration]
    return sorted(identity for identity, _ in entries)


def check_export(export: Path, case: Case, budget: int) -> list[dict]:
    sys.path.insert(0, str(SPIKE / 'air'))
    from checker import Checker
    from structured import read_export

    functions, _ = read_export(export)
    results = []
    for root in select_roots(functions, case):
        start = time.monotonic()
        result = Checker(functions, [], lambda _: '', case.mode == 'strict', budget, ALTERNATIVES).check(root)
        results.append({
            'root': functions[root][0].declaration, 'verdict': result['verdict'],
            'rules': sorted({violation[0] for violation in result['violations']}),
            'reasons': sorted({reason.split('(')[0] for reason in result['unproven']}),
            'contracts': sorted(result['contracts']),
            'interpreted_instances': result.get('interpreted_instance_count', 0),
            'trusted_instances': result.get('trusted_instance_count', 0), 'visits': result['visits'],
            'checker_seconds': time.monotonic() - start})
    return results


def encode_case(case: Case) -> str:
    return json.dumps(dataclasses.asdict(case) | {'source': str(case.source), 'modules': []})


def decode_case(text: str) -> Case:
    fields = json.loads(text)
    return Case(**fields | {'source': Path(fields['source']), 'modules': ()})


def check_case(case: Case, compiler: Path, scratch: Path, budget: int) -> list[Record]:
    blank = functools.partial(Record, corpus=case.corpus, id=case.id, slice=case.slice, expect=case.expect, rule=case.rule)
    with tempfile.TemporaryDirectory(prefix='score-', dir=scratch) as directory:
        work = Path(directory)
        export = work / 'facts.jsonl'
        try:
            plain_status, plain_seconds = run_capped(compile_argv(compiler, case, work, False), work / 'plain.out', work / 'plain.err')
        except MemoryLimitExceeded:
            return [blank(root='-', verdict='unproven', reasons=('compile:memory-limit',))]
        if plain_status:
            raise ScoreError(f'{case.corpus}/{case.id}: source does not compile: {(work / "plain.err").read_text(errors="replace")[-400:]}')
        try:
            status, export_seconds = run_capped(compile_argv(compiler, case, work, True), export, work / 'export.err')
        except MemoryLimitExceeded:
            return [blank(root='-', verdict='unproven', reasons=('export:memory-limit',), plain_seconds=plain_seconds)]
        timing = {'export_seconds': export_seconds, 'plain_seconds': plain_seconds}
        if status or not export.stat().st_size:
            return [blank(root='-', verdict='unproven', reasons=(export_failure(work / 'export.err'),), **timing)]
        timing['export_bytes'] = export.stat().st_size
        try:
            worker_status, _ = run_capped([sys.executable, '-B', __file__, '--check-export', str(export), encode_case(case), str(budget)],
                                          work / 'checker.json', work / 'checker.err')
        except MemoryLimitExceeded:
            return [blank(root='-', verdict='unproven', reasons=('checker:memory-limit',), **timing)]
        if worker_status:
            raise ScoreError(f'{case.corpus}/{case.id}: checker failed: {(work / "checker.err").read_text(errors="replace")[-600:]}')
        results = json.loads((work / 'checker.json').read_text())
        if not results:
            return [blank(root='-', verdict='unproven', reasons=('export:no-root-instance',), **timing)]
        if case.judge == 'case':
            results = [fold(results)]
        records = []
        for result in results:
            records.append(blank(**result | {name: tuple(result[name]) for name in ('rules', 'reasons', 'contracts')}, **timing))
            timing = {}
        return records


def fold(results: list[dict]) -> dict:
    verdicts = {result['verdict'] for result in results}
    return {
        'root': '*' if len(results) > 1 else results[0]['root'],
        'verdict': next(verdict for verdict in ('rejected', 'unproven', 'accepted') if verdict in verdicts),
        **{name: sorted({item for result in results for item in result[name]}) for name in ('rules', 'reasons', 'contracts')},
        **{name: sum(result[name] for result in results)
           for name in ('interpreted_instances', 'trusted_instances', 'visits', 'checker_seconds')}}


def rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def summarize(records: Iterable[Record]) -> dict:
    groups: dict[tuple[str, str], list[Record]] = collections.defaultdict(list)
    for record in records:
        groups[(record.corpus, record.slice)].append(record)
    summary = {}
    for (corpus, part), group in sorted(groups.items()):
        outcomes = collections.Counter(record.outcome for record in group)
        valid = sum(record.expect == 'valid' for record in group)
        invalid = len(group) - valid
        interpreted = sum(record.interpreted_instances for record in group)
        trusted = sum(record.trusted_instances for record in group)
        plain = sum(record.plain_seconds for record in group)
        summary[f'{corpus}/{part}'] = {
            'records': len(group), 'valid': valid, 'invalid': invalid,
            'verdicts': dict(collections.Counter(record.verdict for record in group)),
            'wrong_acceptances': outcomes['wrong-acceptance'],
            'false_rejections': outcomes['false-rejection'],
            'rejection_rate': rate(outcomes['rejected-right'], invalid),
            'acceptance_rate': rate(outcomes['accepted-right'], valid),
            'trusted_share': rate(trusted, trusted + interpreted),
            'trusted_declarations': len({name for record in group for name in record.contracts}),
            'export_over_plain_compile': rate(round(sum(record.export_seconds for record in group) * 10_000), round(plain * 10_000)),
            'checker_seconds': round(sum(record.checker_seconds for record in group), 3),
            'unproven_reasons': dict(collections.Counter(reason for record in group for reason in record.reasons).most_common()),
        }
    return summary


def score(cases: list[Case], check: Callable[[Case], list[Record]], jobs: int) -> tuple[list[Record], dict]:
    if not cases:
        raise ScoreError('no cases selected')
    for case in cases:
        verify_source(case)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
    try:
        records = [record for group in pool.map(check, cases) for record in group]
    finally:
        pool.shutdown(cancel_futures=True)
    return records, summarize(records)


def failures(summary: dict) -> list[str]:
    return [f'{name}: {entry["wrong_acceptances"]} wrong acceptances' for name, entry in summary.items() if entry['wrong_acceptances']]


def write_atomically(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + '.tmp')
    try:
        temporary.write_text(text)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError('must be at least 1')
    return value


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description='Score one checker revision over the pinned ownership corpora. Exits 1 on a wrong acceptance, an empty selection, or an unpinned input. Every compiler and checker process is killed above 4 GiB resident memory and its case is recorded as unproven.',
        epilog='Example: score.py --compiler /path/to/zig --corpus clients --input bpoz=/path/to/big-pile-of-zig --out .work/tmp/score-out')
    result.add_argument('--compiler', required=True, type=Path, help='ownership-export compiler')
    result.add_argument('--corpus', action='append', help='corpus to run; repeat for several; default is every pinned corpus')
    result.add_argument('--slice', choices=('dev', 'held-out', 'all'), default='all', help='cases to run')
    result.add_argument('--input', action='append', default=[], metavar='NAME=PATH',
                        help='directory holding the sources of an external corpus base: bpoz, juliet, or mutants; repeat for several')
    result.add_argument('--jobs', type=positive, default=max(1, (os.cpu_count() or 2) // 2), help='parallel cases')
    result.add_argument('--budget', type=int, default=VISIT_BUDGET, help='instruction visits per root')
    result.add_argument('--out', required=True, type=Path, help='directory for records.jsonl and summary.json')
    return result


def main() -> int:
    if sys.argv[1:2] == ['--check-export']:
        export, case, budget = sys.argv[2:]
        json.dump(check_export(Path(export), decode_case(case), int(budget)), sys.stdout)
        return 0
    args = parser().parse_args()
    roots = {'repo': SPIKE}
    for item in args.input:
        name, separator, path = item.partition('=')
        if not separator or not Path(path).is_dir():
            print(f'score: --input needs NAME=DIRECTORY, got {item}', file=sys.stderr)
            return 2
        roots[name] = Path(path).resolve()
    compiler = args.compiler.resolve()
    try:
        verify_inputs(roots)
        corpora = args.corpus or sorted(json.loads(LOCK.read_text())['corpora'])
        cases = [case for corpus in corpora for case in load_cases(corpus, roots) if args.slice in ('all', case.slice)]
        with tempfile.TemporaryDirectory(prefix='score-run-', dir=scratch_directory()) as scratch:
            records, summary = score(cases, functools.partial(check_case, compiler=compiler, scratch=Path(scratch), budget=args.budget), args.jobs)
    except ScoreError as error:
        print(f'score: {error}', file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    write_atomically(args.out / 'records.jsonl', ''.join(
        json.dumps(dataclasses.asdict(record) | {'outcome': record.outcome}, sort_keys=True) + '\n' for record in records))
    with compiler.open('rb') as binary:
        identity = {'compiler_sha256': hashlib.file_digest(binary, 'sha256').hexdigest(), 'visit_budget': args.budget,
                    'alternative_bound': ALTERNATIVES, 'slice': args.slice, 'corpora': corpora}
    write_atomically(args.out / 'summary.json', json.dumps({'run': identity, 'summary': summary}, indent=1, sort_keys=True) + '\n')
    print(json.dumps(summary, indent=1, sort_keys=True))
    failed = failures(summary)
    for failure in failed:
        print(f'score: {failure}', file=sys.stderr)
    return int(bool(failed))


def scratch_directory() -> Path:
    scratch = ROOT / '.work/tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    return scratch


if __name__ == '__main__':
    raise SystemExit(run_cli(main, usage=parser().format_help()))
