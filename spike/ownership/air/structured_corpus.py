import argparse
import dataclasses
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from compression import zstd
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from capped_process import run_measured, wait_capped
from checker import Checker, CorpusCapability
from contracts import contract_set_digest
from runner import BPOZ_REVISION, ROOT, SPIKE, client_modules, describe, header, validate_bpoz_checkout, verdict
from structured import read_export, select_roots as select_export_roots


BUDGET = 2_000_000
ALTERNATIVES = 4
TARGET = 'x86_64-linux.5.10...7.2-musl'
TARGET_ARGUMENT = 'x86_64-linux'
PRINT_FIXTURE_INVENTORY = '13d0b748a78b988f37fa7898062ea8a68f8fc8181254b136fe51e27249388d2c'
PRINT_CLIENT_INVENTORY = '6977d3a5f584f5eb29c59cfdebf9bb8d33cd9c6f031d11983e55114765cc845d'
MANIFEST = 'manifest.json'
MANIFEST_FIELDS = {'corpus', 'case', 'compiler_sha256', 'bpoz_revision', 'source_inventory_sha256', 'target', 'optimize', 'exports'}
ENTRY_FIELDS = {'case', 'strip', 'source_sha256', 'modules', 'export_sha256', 'export_bytes',
                'captured_export_seconds', 'captured_export_peak_rss_bytes'}
CHUNK = 1 << 20


def fixture_inventory(paths: list[Path], root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(root)).encode() + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def corpus_cases(kind: str) -> tuple[list[Path], Path, str]:
    root = SPIKE / ('bpoz' if kind == 'clients' else 'fixtures')
    paths = sorted(root.glob('*.zig' if kind == 'clients' else '*/*.zig'))
    count = 8 if kind == 'clients' else 48
    if len(paths) != count:
        raise ValueError(f'expected {count} {kind}, found {len(paths)}')
    return paths, root, PRINT_CLIENT_INVENTORY if kind == 'clients' else PRINT_FIXTURE_INVENTORY


def case_label(path: Path, root: Path) -> str:
    return str(path.relative_to(root).with_suffix(''))


def select_case(paths: list[Path], root: Path, kind: str, case: str | None) -> list[Path]:
    if case is None:
        return paths
    selected = [path for path in paths if case_label(path, root) == case]
    if len(selected) != 1:
        raise ValueError(f'unknown {kind} case: {case}')
    return selected


def corpus_capability(export_digest: str, kind: str, label: str, modules, print_safe: bool) -> CorpusCapability | None:
    sqlite = 'sqlite' in modules
    if not (sqlite or print_safe):
        return None
    return CorpusCapability(export_digest, sqlite, print_safe=print_safe, default_panic=print_safe,
                            reviewed_fixtures=print_safe and kind == 'fixtures',
                            intern_pool=print_safe and kind == 'clients' and 'stdx' in modules
                            and label in ('intern_growth_valid', 'intern_destroy_invalid'))


def implementation_digests() -> tuple[str, str]:
    implementation = hashlib.sha256()
    for filename in ('checker.py', 'contracts.py', 'container_bindings.py', 'liveness.py', 'ordered_effects.py', 'table_dispatch.py', 'parser.py', 'runner.py', 'structured.py', 'structured_corpus.py'):
        data = Path(__file__).with_name(filename).read_bytes()
        implementation.update(filename.encode() + b'\0' + hashlib.sha256(data).digest())
    return implementation.hexdigest(), contract_set_digest()


def case_record(kind: str, label: str, path: Path, strip: bool, digest: str, roots: list[str], modes: dict,
                exported_instance_count: int, failures: list[str], fields: dict) -> dict:
    for mode, result in modes.items():
        expected = None if kind == 'clients' and mode == 'strict' else header(path)['expect']
        if kind == 'fixtures' and mode == 'default' and label == 'disjoint/overlap_invalid':
            expected = 'accepted'
        if expected is not None and result['verdict'] != expected:
            failures.append(f"{label} strip={strip} {mode}: expected {expected}, observed {result['verdict']}")
        result['expected'] = expected
        result['reason'], result['contracts'] = describe(result['records'])
    return {'case': label, 'strip': strip, 'bpoz_revision': BPOZ_REVISION if kind == 'clients' else None,
            'export_sha256': digest, 'exported_instance_count': exported_instance_count,
            'target': TARGET, 'optimize': 'debug', 'roots': roots,
            'alternative_bound': ALTERNATIVES, 'visit_budget': BUDGET, 'modes': modes} | fields


def report(check: bool, failures: list[str]) -> int:
    if check:
        for failure in failures:
            print('check failed: ' + failure, file=sys.stderr)
    return int(check and bool(failures))


def capture_export(export: Path, capture: Path, export_digest: str) -> None:
    target = capture / f'{export_digest}.jsonl.zst'
    if target.exists():
        return
    partial = target.with_name(target.name + '.partial')
    digest = hashlib.sha256()
    with export.open('rb') as source, zstd.open(partial, 'wb') as sink:
        while chunk := source.read(CHUNK):
            digest.update(chunk)
            sink.write(chunk)
    if digest.hexdigest() != export_digest:
        raise ValueError(f'{export}: export changed while it was captured')
    partial.replace(target)


def select_roots(functions, source: Path, client: bool) -> list[str]:
    roots = select_export_roots(functions, source, b'pub fn main(' if client else None)
    if client and len(roots) != 1:
        raise ValueError(f'{source}: expected one main instance, got {len(roots)}')
    if not roots:
        raise ValueError(f'{source}: no root-file instances in export')
    return roots


class Interrupted(BaseException):
    def __init__(self, signum: int):
        self.signum = signum


def interrupt(signum, _frame):
    signal.signal(signum, signal.SIG_DFL)
    raise Interrupted(signum)


def measured_process(argv: list[str], output: Path, errors: Path) -> tuple[float, int]:
    status, elapsed, peak = run_measured(argv, output, errors, ROOT)
    if status:
        diagnostic = errors.read_text(errors='replace')
        raise RuntimeError(f'{argv[0]} exit {status}; stderr:\n{diagnostic}')
    return elapsed, peak


def compile_export(compiler: Path, source: Path, modules: dict[str, Path], work: Path, strip: bool, *, client: bool = False) -> tuple[Path, float, int]:
    work.mkdir(parents=True, exist_ok=True)
    output = work / 'facts.jsonl'
    errors = work / 'compiler.stderr'
    argv = [str(compiler), 'build-exe' if client else 'build-obj', '-target', TARGET_ARGUMENT,
            '-O', 'Debug', '-fno-llvm', '-fno-emit-bin', '-fno-incremental', '--ownership-export',
            '-fstrip' if strip else '-fno-strip', '--cache-dir', str(work / 'cache'),
            '--global-cache-dir', str(work / 'global')]
    if modules:
        for name in modules:
            argv.extend(('--dep', name))
        argv.append('-Mroot=' + str(source))
        argv.extend(f'-M{name}={path}' for name, path in modules.items())
    else:
        argv.append(str(source))
    elapsed, rss_bytes = measured_process(argv, output, errors)
    return output, elapsed, rss_bytes


def check_export(export: Path, compiler_digest: str, source: Path, client: bool, strip: bool, corpus: CorpusCapability | None = None):
    functions, digest = read_export(export)
    if corpus is not None and (not isinstance(corpus, CorpusCapability) or corpus.export_digest != digest):
        raise ValueError('corpus capability does not match export')
    with export.open('rb') as stream:
        metadata = json.loads(stream.readline())
    if (metadata['compiler_build_id'] != compiler_digest or metadata['strip'] != strip
            or metadata['target'] != TARGET or metadata['optimize'] != 'debug'):
        raise ValueError(f'{source}: export compiler, target, optimize or strip identity mismatch')
    roots = select_roots(functions, source, client)
    modes = {}
    for strict in (True, False):
        start = time.monotonic()
        results = [Checker(functions, [], lambda _: '', strict, BUDGET, ALTERNATIVES,
                           corpus=corpus).check(root) for root in roots]
        modes['strict' if strict else 'default'] = {
            'verdict': verdict(results), 'records': results, 'check_seconds': time.monotonic() - start,
        }
    return digest, roots, modes, len(functions)



def measured_corpus_check(export: Path, compiler_digest: str, source: Path, client: bool, strip: bool,
                          capability: CorpusCapability, output: Path, errors: Path) -> tuple[float, int]:
    start = time.monotonic()
    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            with output.open('w') as out, errors.open('w') as err:
                try:
                    json.dump(check_export(export, compiler_digest, source, client, strip, capability), out)
                except BaseException as error:
                    print(f'structured corpus: {error}', file=err, flush=True)
                    os._exit(1)
            os._exit(0)
        except BaseException:
            os._exit(1)
    status, peak = wait_capped(pid)
    if status:
        raise RuntimeError(f'checker failed; stderr:\n{errors.read_text(errors="replace")}')
    return time.monotonic() - start, peak


def run(compiler: Path, kind: str, bpoz: Path | None, case: str | None, check: bool, capture: Path | None) -> int:
    if capture is None:
        return run_corpus(compiler, kind, bpoz, case, check, None)
    try:
        capture.mkdir(parents=True)
    except FileExistsError as error:
        raise ValueError(f'capture directory already exists: {capture}') from error
    try:
        return run_corpus(compiler, kind, bpoz, case, check, capture)
    except BaseException:
        try:
            shutil.rmtree(capture)
        except OSError as error:
            print(f'structured corpus: could not remove the unfinished capture {capture}: {error}', file=sys.stderr)
        raise


def run_corpus(compiler: Path, kind: str, bpoz: Path | None, case: str | None, check: bool, capture: Path | None) -> int:
    compiler = compiler.resolve(strict=True)
    if not compiler.is_file():
        raise ValueError(f'compiler is not a file: {compiler}')
    if kind == 'clients':
        if bpoz is None:
            raise ValueError('clients require --bpoz')
        bpoz = bpoz.resolve(strict=True)
        validate_bpoz_checkout(bpoz)
    inventory_paths, inventory_root, reviewed_inventory = corpus_cases(kind)
    paths = select_case(inventory_paths, inventory_root, kind, case)
    entries = []
    if capture is not None:
        captured_inventory = fixture_inventory(inventory_paths, inventory_root)
    with compiler.open('rb') as binary:
        compiler_digest = hashlib.file_digest(binary, 'sha256').hexdigest()
    checker_digest, contracts_digest = implementation_digests()
    failures = []
    scratch = ROOT / '.work/tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    for path in paths:
        label = case_label(path, inventory_root)
        modules = client_modules(path, bpoz) if bpoz is not None and kind == 'clients' else {}
        for strip in (False, True):
            inventory = fixture_inventory(inventory_paths, inventory_root)
            if capture is not None and inventory != captured_inventory:
                raise ValueError(f'{kind} sources changed during capture')
            with tempfile.TemporaryDirectory(prefix='structured-corpus-', dir=scratch) as directory:
                export, export_seconds, export_rss = compile_export(compiler, path, modules, Path(directory), strip, client=kind == 'clients')
                result_file = Path(directory) / 'checker.json'
                sqlite = 'sqlite' in modules
                if sqlite:
                    assert bpoz is not None
                    if modules['sqlite'].resolve() != (bpoz / 'libs/sqlite/src/root.zig').resolve():
                        raise ValueError('SQLite module is outside the pinned checkout')
                if bpoz is not None and kind == 'clients':
                    validate_bpoz_checkout(bpoz)
                print_safe = (inventory == reviewed_inventory
                              and fixture_inventory(inventory_paths, inventory_root) == inventory)
                with export.open('rb') as stream:
                    export_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                capability = corpus_capability(export_digest, kind, label, modules, print_safe)
                if capability is not None:
                    checker_seconds, checker_rss = measured_corpus_check(
                        export, compiler_digest, path, kind == 'clients', strip, capability, result_file, Path(directory) / 'checker.stderr')
                else:
                    checker_args = [sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(export), compiler_digest, str(path),
                                    str(int(kind == 'clients')), str(int(strip)), 'null']
                    checker_seconds, checker_rss = measured_process(checker_args, result_file, Path(directory) / 'checker.stderr')
                digest, roots, modes, exported_instance_count = json.loads(result_file.read_text())
                export_bytes = export.stat().st_size
                if capture is not None:
                    if digest != export_digest:
                        raise ValueError(f'{label} strip={strip}: checked export digest differs from the exported file')
                    capture_export(export, capture, export_digest)
                    entries.append({'case': label, 'strip': strip, 'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                                    'modules': list(modules), 'export_sha256': export_digest, 'export_bytes': export_bytes,
                                    'captured_export_seconds': export_seconds, 'captured_export_peak_rss_bytes': export_rss})
            print(json.dumps(case_record(kind, label, path, strip, digest, roots, modes, exported_instance_count, failures, {
                'compiler_sha256': compiler_digest, 'export_bytes': export_bytes,
                'checker_sha256': checker_digest, 'contracts_sha256': contracts_digest,
                'export_seconds': export_seconds, 'export_peak_rss_bytes': export_rss,
                'checker_seconds': checker_seconds, 'checker_peak_rss_bytes': checker_rss}), sort_keys=True), flush=True)
    if capture is not None:
        manifest = {'corpus': kind, 'case': case, 'compiler_sha256': compiler_digest,
                    'bpoz_revision': BPOZ_REVISION if kind == 'clients' else None,
                    'source_inventory_sha256': captured_inventory, 'target': TARGET, 'optimize': 'debug', 'exports': entries}
        partial = capture / (MANIFEST + '.partial')
        partial.write_text(json.dumps(manifest, indent=1, sort_keys=True) + '\n')
        partial.replace(capture / MANIFEST)
    return report(check, failures)


def load_manifest(bundle: Path, kind: str) -> dict:
    path = bundle / MANIFEST
    if not path.is_file():
        raise ValueError(f'{bundle}: no {MANIFEST}; the capture is missing or incomplete')
    manifest = json.loads(path.read_text())
    if not isinstance(manifest, dict) or set(manifest) != MANIFEST_FIELDS:
        raise ValueError(f'{path}: manifest fields differ from {sorted(MANIFEST_FIELDS)}')
    if manifest['corpus'] != kind:
        raise ValueError(f'{path}: captured corpus is {manifest["corpus"]!r}, not {kind!r}')
    if manifest['bpoz_revision'] != (BPOZ_REVISION if kind == 'clients' else None):
        raise ValueError(f'{path}: captured BPOZ revision {manifest["bpoz_revision"]} is not the pinned {BPOZ_REVISION}')
    if manifest['target'] != TARGET or manifest['optimize'] != 'debug':
        raise ValueError(f'{path}: captured target or optimize mode differs from {TARGET} debug')
    for entry in manifest['exports']:
        if not isinstance(entry, dict) or set(entry) != ENTRY_FIELDS:
            raise ValueError(f'{path}: export entry fields differ from {sorted(ENTRY_FIELDS)}')
        sha = entry['export_sha256']
        if not (isinstance(sha, str) and len(sha) == 64 and all(c in '0123456789abcdef' for c in sha)):
            raise ValueError(f'{path}: {entry["case"]} strip={entry["strip"]}: malformed export SHA-256')
    return manifest


def restore_export(compressed: Path, export: Path, entry: dict, stop: threading.Event) -> None:
    digest = hashlib.sha256()
    try:
        with zstd.open(compressed, 'rb') as source, export.open('wb') as sink:
            while chunk := source.read(CHUNK):
                if stop.is_set():
                    raise RuntimeError('replay cancelled')
                digest.update(chunk)
                sink.write(chunk)
    except zstd.ZstdError as error:
        raise ValueError(f'{compressed}: {entry["case"]} strip={entry["strip"]}: corrupt export: {error}') from error
    if digest.hexdigest() != entry['export_sha256']:
        raise ValueError(f'{compressed}: {entry["case"]} strip={entry["strip"]}: export digest mismatch: '
                         f'manifest {entry["export_sha256"]}, restored {digest.hexdigest()}')


def replay_check(export: Path, compiler_digest: str, source: Path, client: bool, strip: bool,
                 capability: CorpusCapability | None, output: Path, errors: Path, stop: threading.Event) -> tuple[float, int]:
    def cancelled():
        if stop.is_set():
            raise RuntimeError('replay cancelled')
    fields = None if capability is None else dataclasses.asdict(capability)
    argv = [sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(export), compiler_digest, str(source),
            str(int(client)), str(int(strip)), json.dumps(fields)]
    status, elapsed, peak = run_measured(argv, output, errors, ROOT, check_interrupted=cancelled)
    if status:
        raise RuntimeError(f'checker failed; stderr:\n{errors.read_text(errors="replace")}')
    return elapsed, peak


def replay_case(bundle: Path, manifest: dict, entry: dict, path: Path, kind: str, print_safe: bool, scratch: Path,
                stop: threading.Event) -> tuple:
    with tempfile.TemporaryDirectory(prefix='structured-replay-', dir=scratch) as directory:
        export = Path(directory) / 'facts.jsonl'
        restore_export(bundle / f'{entry["export_sha256"]}.jsonl.zst', export, entry, stop)
        capability = corpus_capability(entry['export_sha256'], kind, entry['case'], entry['modules'], print_safe)
        result_file = Path(directory) / 'checker.json'
        checker_seconds, checker_rss = replay_check(export, manifest['compiler_sha256'], path, kind == 'clients', entry['strip'],
                                                    capability, result_file, Path(directory) / 'checker.stderr', stop)
        digest, roots, modes, exported_instance_count = json.loads(result_file.read_text())
    if digest != entry['export_sha256']:
        raise ValueError(f'{entry["case"]} strip={entry["strip"]}: checker read export {digest}, manifest {entry["export_sha256"]}')
    return digest, roots, modes, exported_instance_count, checker_seconds, checker_rss


def replay(bundle: Path, kind: str, case: str | None, check: bool, jobs: int) -> int:
    if jobs < 1:
        raise ValueError('--jobs must be at least 1')
    bundle = bundle.resolve(strict=True)
    manifest = load_manifest(bundle, kind)
    manifest_digest = hashlib.sha256((bundle / MANIFEST).read_bytes()).hexdigest()
    inventory_paths, inventory_root, reviewed_inventory = corpus_cases(kind)
    captured_paths = select_case(inventory_paths, inventory_root, kind, manifest['case'])
    expected = [(case_label(path, inventory_root), strip) for path in captured_paths for strip in (False, True)]
    entries = {}
    for entry in manifest['exports']:
        key = (entry['case'], entry['strip'])
        if key in entries:
            raise ValueError(f'{bundle}: {key[0]} strip={key[1]} is captured twice')
        entries[key] = entry
    absent = [f'{label} strip={strip}' for label, strip in expected if (label, strip) not in entries]
    if absent:
        raise ValueError(f'{bundle}: current {kind} cases absent from the capture: {", ".join(absent)}')
    extra = [f'{label} strip={strip}' for label, strip in entries if (label, strip) not in expected]
    if extra:
        raise ValueError(f'{bundle}: captured cases not in the current {kind} corpus: {", ".join(extra)}')
    for path in captured_paths:
        source_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        label = case_label(path, inventory_root)
        for strip in (False, True):
            if entries[(label, strip)]['source_sha256'] != source_digest:
                raise ValueError(f'{bundle}: {label} source changed since capture')
    inventory = fixture_inventory(inventory_paths, inventory_root)
    if inventory != manifest['source_inventory_sha256']:
        raise ValueError(f'{bundle}: {kind} sources changed since capture')
    for label, strip in expected:
        compressed = bundle / f'{entries[(label, strip)]["export_sha256"]}.jsonl.zst'
        if not compressed.is_file():
            raise ValueError(f'{bundle}: missing export for {label} strip={strip}: {compressed.name}')
    print_safe = inventory == reviewed_inventory
    checker_digest, contracts_digest = implementation_digests()
    scratch = ROOT / '.work/tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    paths = select_case(captured_paths, inventory_root, kind, case)
    jobs_in_order = [(path, entries[(case_label(path, inventory_root), strip)]) for path in paths for strip in (False, True)]
    failures = []
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        try:
            futures = [pool.submit(replay_case, bundle, manifest, entry, path, kind, print_safe, scratch, stop)
                       for path, entry in jobs_in_order]
            for (path, entry), future in zip(jobs_in_order, futures):
                digest, roots, modes, exported_instance_count, checker_seconds, checker_rss = future.result()
                print(json.dumps(case_record(kind, entry['case'], path, entry['strip'], digest, roots, modes, exported_instance_count, failures, {
                    'compiler_sha256': manifest['compiler_sha256'], 'export_bytes': entry['export_bytes'],
                    'checker_sha256': checker_digest, 'contracts_sha256': contracts_digest,
                    'capture_manifest_sha256': manifest_digest,
                    'checker_seconds': checker_seconds, 'checker_peak_rss_bytes': checker_rss}), sort_keys=True), flush=True)
        except BaseException:
            stop.set()
            pool.shutdown(cancel_futures=True)
            raise
    return report(check, failures)


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Export and check the ownership corpus, or check a captured set of exports again without a compiler. '
                    'Each case runs in both strip and checker modes. The first compiler, export or capture error stops the run. '
                    'Ctrl-C or SIGTERM kills the running checker processes, removes an unfinished capture directory, '
                    'and ends the process by that signal.',
        epilog='Examples:\n'
               '  structured_corpus.py fixtures --compiler /path/to/zig --case escape/stack_valid --check\n'
               '  structured_corpus.py fixtures --compiler /path/to/zig --capture .work/capture/fixtures --check\n'
               '  structured_corpus.py fixtures --replay .work/capture/fixtures --jobs 8 --check',
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('kind', choices=('fixtures', 'clients'), help='corpus to check')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--compiler', type=Path, help='explicit ownership-export compiler')
    source.add_argument('--replay', type=Path, metavar='DIR',
                        help='check the exports a --capture run kept in DIR instead of compiling; every export must match '
                             'its manifest SHA-256 and the current corpus sources; records omit export_seconds and '
                             'export_peak_rss_bytes (the manifest keeps them as captured_*)')
    parser.add_argument('--capture', type=Path, metavar='DIR',
                        help='with --compiler: also keep each export zstd-compressed in DIR, which must not exist, '
                             'and write DIR/manifest.json when the run completes')
    parser.add_argument('--jobs', type=int, metavar='N',
                        help='with --replay: run N checker processes at once (default 1); output order is unchanged')
    parser.add_argument('--bpoz', type=Path, help='pinned big-pile-of-zig checkout, required for clients with --compiler')
    parser.add_argument('--case', help='one corpus-relative case without .zig')
    parser.add_argument('--check', action='store_true', help='exit 1 on a verdict disagreement')
    args = parser.parse_args()
    if args.replay is not None:
        if args.capture is not None or args.bpoz is not None:
            parser.error('--replay takes neither --capture nor --bpoz')
        return replay(args.replay, args.kind, args.case, args.check, 1 if args.jobs is None else args.jobs)
    if args.jobs is not None:
        parser.error('--jobs requires --replay')
    return run(args.compiler, args.kind, args.bpoz, args.case, args.check, args.capture)


if __name__ == '__main__':
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(signum, interrupt)
    try:
        if sys.argv[1:2] == ['--worker']:
            export, compiler_digest, source, client, strip, capability = sys.argv[2:]
            fields = json.loads(capability)
            corpus = None if fields is None else CorpusCapability(**fields)
            print(json.dumps(check_export(Path(export), compiler_digest, Path(source), bool(int(client)), bool(int(strip)), corpus)))
        else:
            raise SystemExit(main())
    except Interrupted as error:
        print('structured corpus: interrupted', file=sys.stderr)
        signal.signal(error.signum, signal.SIG_DFL)
        os.kill(os.getpid(), error.signum)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('structured corpus: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
