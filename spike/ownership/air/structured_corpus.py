import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from checker import Checker, CorpusCapability
from contracts import contract_set_digest
from runner import BPOZ_REVISION, ROOT, SPIKE, client_modules, describe, header, validate_bpoz_checkout, verdict
from structured import read_export


BUDGET = 2_000_000
ALTERNATIVES = 4
TARGET = 'x86_64-linux.5.10...7.2-musl'
TARGET_ARGUMENT = 'x86_64-linux'
PRINT_FIXTURE_INVENTORY = '13d0b748a78b988f37fa7898062ea8a68f8fc8181254b136fe51e27249388d2c'
PRINT_CLIENT_INVENTORY = '6977d3a5f584f5eb29c59cfdebf9bb8d33cd9c6f031d11983e55114765cc845d'


def fixture_inventory(paths: list[Path], root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(root)).encode() + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def select_roots(functions, source: Path, client: bool) -> list[str]:
    file_id = f'root:{source.name}'
    entries = [(identity, bodies[0]) for identity, bodies in functions.items()
               if len(bodies) == 1 and bodies[0].declaration.startswith(file_id + '::')
               and bodies[0].source_file == source.name]
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if any(function.source_digest != source_digest for _, function in entries):
        raise ValueError(f'{source}: root source digest mismatch')
    if client:
        marker = b'pub fn main('
        data = source.read_bytes()
        if data.count(marker) != 1:
            raise ValueError(f'{source}: expected one main declaration')
        declaration = f'{file_id}::@{data.index(marker)}'
        entries = [(identity, function) for identity, function in entries if function.declaration == declaration]
        if len(entries) != 1:
            raise ValueError(f'{source}: expected one main instance, got {len(entries)}')
    if not entries:
        raise ValueError(f'{source}: no root-file instances in export')
    return sorted(identity for identity, _ in entries)


class Interrupted(BaseException):
    def __init__(self, signum: int):
        self.signum = signum


def interrupt(signum, _frame):
    signal.signal(signum, signal.SIG_DFL)
    raise Interrupted(signum)


def peak_rss_bytes(usage) -> int:
    return usage.ru_maxrss if sys.platform == 'darwin' else usage.ru_maxrss * 1024


def measured_process(argv: list[str], output: Path, errors: Path) -> tuple[float, int]:
    if sys.platform not in ('darwin', 'linux'):
        raise ValueError('RSS measurement requires macOS or Linux')
    start = time.monotonic()
    with output.open('wb') as out, errors.open('wb') as err:
        process = subprocess.Popen(argv, cwd=ROOT, stdout=out, stderr=err)
        try:
            _, status, usage = os.wait4(process.pid, 0)
            process.returncode = os.waitstatus_to_exitcode(status)
        except BaseException:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise
    elapsed = time.monotonic() - start
    if process.returncode:
        diagnostic = errors.read_text(errors='replace')
        raise RuntimeError(f'{argv[0]} exit {process.returncode}; stderr:\n{diagnostic}')
    return elapsed, peak_rss_bytes(usage)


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
    return digest, roots, modes



def measured_corpus_check(export: Path, compiler_digest: str, source: Path, client: bool, strip: bool,
                          capability: CorpusCapability, output: Path, errors: Path) -> tuple[float, int]:
    start = time.monotonic()
    pid = os.fork()
    if pid == 0:
        try:
            with output.open('w') as out, errors.open('w') as err:
                try:
                    json.dump(check_export(export, compiler_digest, source, client, strip, capability), out)
                except BaseException as error:
                    print(f'structured corpus: {error}', file=err, flush=True)
                    os._exit(1)
            os._exit(0)
        except BaseException:
            os._exit(1)
    try:
        _, status, usage = os.wait4(pid, 0)
    except BaseException:
        try:
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + 5
            while not os.waitpid(pid, os.WNOHANG)[0]:
                if time.monotonic() >= deadline:
                    os.kill(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)
                    break
                time.sleep(0.01)
        except ProcessLookupError:
            os.waitpid(pid, 0)
        raise
    if os.waitstatus_to_exitcode(status):
        raise RuntimeError(f'checker failed; stderr:\n{errors.read_text(errors="replace")}')
    return time.monotonic() - start, peak_rss_bytes(usage)


def run(compiler: Path, kind: str, bpoz: Path | None, case: str | None, check: bool) -> int:
    compiler = compiler.resolve(strict=True)
    if not compiler.is_file():
        raise ValueError(f'compiler is not a file: {compiler}')
    if kind == 'clients':
        if bpoz is None:
            raise ValueError('clients require --bpoz')
        bpoz = bpoz.resolve(strict=True)
        validate_bpoz_checkout(bpoz)
        paths = sorted((SPIKE / 'bpoz').glob('*.zig'))
        count = 8
    else:
        paths = sorted((SPIKE / 'fixtures').glob('*/*.zig'))
        count = 48
    if len(paths) != count:
        raise ValueError(f'expected {count} {kind}, found {len(paths)}')
    inventory_paths = paths
    inventory_root = SPIKE / ('fixtures' if kind == 'fixtures' else 'bpoz')
    reviewed_inventory = PRINT_FIXTURE_INVENTORY if kind == 'fixtures' else PRINT_CLIENT_INVENTORY
    if case is not None:
        paths = [path for path in paths if str(path.relative_to(SPIKE / ('bpoz' if kind == 'clients' else 'fixtures')).with_suffix('')) == case]
        if len(paths) != 1:
            raise ValueError(f'unknown {kind} case: {case}')
    with compiler.open('rb') as binary:
        compiler_digest = hashlib.file_digest(binary, 'sha256').hexdigest()
    implementation = hashlib.sha256()
    for filename in ('checker.py', 'contracts.py', 'container_bindings.py', 'liveness.py', 'parser.py', 'runner.py', 'structured.py', 'structured_corpus.py'):
        data = Path(__file__).with_name(filename).read_bytes()
        implementation.update(filename.encode() + b'\0' + hashlib.sha256(data).digest())
    checker_digest = implementation.hexdigest()
    contracts_digest = contract_set_digest()
    failures = []
    scratch = ROOT / '.work/tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    for path in paths:
        label = str(path.relative_to(SPIKE / ('bpoz' if kind == 'clients' else 'fixtures')).with_suffix(''))
        modules = client_modules(path, bpoz) if bpoz is not None and kind == 'clients' else {}
        for strip in (False, True):
            inventory = fixture_inventory(inventory_paths, inventory_root)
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
                if sqlite or print_safe:
                    with export.open('rb') as stream:
                        capability = CorpusCapability(hashlib.file_digest(stream, 'sha256').hexdigest(), sqlite,
                                                      print_safe=print_safe, default_panic=print_safe,
                                                      arena_observe=print_safe and kind == 'fixtures',
                                                      array_list_u8=print_safe and kind == 'fixtures',
                                                      intern_pool=print_safe and kind == 'clients' and 'stdx' in modules
                                                      and label in ('intern_growth_valid', 'intern_destroy_invalid'))
                    checker_seconds, checker_rss = measured_corpus_check(
                        export, compiler_digest, path, kind == 'clients', strip, capability, result_file, Path(directory) / 'checker.stderr')
                else:
                    checker_args = [sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(export), compiler_digest, str(path),
                                    str(int(kind == 'clients')), str(int(strip))]
                    checker_seconds, checker_rss = measured_process(checker_args, result_file, Path(directory) / 'checker.stderr')
                digest, roots, modes = json.loads(result_file.read_text())
                export_bytes = export.stat().st_size
            for mode, result in modes.items():
                expected = None if kind == 'clients' and mode == 'strict' else header(path)['expect']
                if kind == 'fixtures' and mode == 'default' and label == 'disjoint/overlap_invalid':
                    expected = 'accepted'
                if expected is not None and result['verdict'] != expected:
                    failures.append(f"{label} strip={strip} {mode}: expected {expected}, observed {result['verdict']}")
                result['expected'] = expected
                result['reason'], result['contracts'] = describe(result['records'])
            print(json.dumps({'case': label, 'strip': strip, 'compiler_sha256': compiler_digest,
                              'bpoz_revision': BPOZ_REVISION if kind == 'clients' else None,
                              'export_sha256': digest, 'export_bytes': export_bytes,
                              'checker_sha256': checker_digest, 'contracts_sha256': contracts_digest,
                              'target': TARGET, 'optimize': 'debug',
                              'export_seconds': export_seconds, 'export_peak_rss_bytes': export_rss,
                              'checker_seconds': checker_seconds, 'checker_peak_rss_bytes': checker_rss, 'roots': roots,
                              'alternative_bound': ALTERNATIVES, 'visit_budget': BUDGET,
                              'modes': modes}, sort_keys=True), flush=True)
    if check:
        for failure in failures:
            print('check failed: ' + failure, file=sys.stderr)
    return int(check and bool(failures))


def main() -> int:
    parser = argparse.ArgumentParser(description='Export and check the ownership corpus. Each case runs in both strip and checker modes. The first compiler or export error stops the run.', epilog='Example: structured_corpus.py fixtures --compiler /path/to/zig --case escape/stack_valid --check')
    parser.add_argument('kind', choices=('fixtures', 'clients'), help='corpus to check')
    parser.add_argument('--compiler', required=True, type=Path, help='explicit ownership-export compiler')
    parser.add_argument('--bpoz', type=Path, help='pinned big-pile-of-zig checkout, required for clients')
    parser.add_argument('--case', help='one corpus-relative case without .zig')
    parser.add_argument('--check', action='store_true', help='exit 1 on a verdict disagreement')
    args = parser.parse_args()
    return run(args.compiler, args.kind, args.bpoz, args.case, args.check)


if __name__ == '__main__':
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(signum, interrupt)
    try:
        if sys.argv[1:2] == ['--worker']:
            export, compiler_digest, source, client, strip = sys.argv[2:]
            print(json.dumps(check_export(Path(export), compiler_digest, Path(source), bool(int(client)), bool(int(strip)))))
        else:
            raise SystemExit(main())
    except Interrupted as error:
        print('structured corpus: interrupted', file=sys.stderr)
        signal.signal(error.signum, signal.SIG_DFL)
        os.kill(os.getpid(), error.signum)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('structured corpus: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
