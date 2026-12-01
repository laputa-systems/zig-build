import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from checker import Checker
from runner import BPOZ_REVISION, ROOT, SPIKE, client_modules, describe, header, validate_bpoz_checkout, verdict
from structured import read_export


BUDGET = 2_000_000
ALTERNATIVES = 4
TARGET = 'x86_64-linux.5.10...7.2-musl'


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


def compile_export(compiler: Path, source: Path, modules: dict[str, Path], work: Path, strip: bool, *, client: bool = False) -> tuple[Path, float, int]:
    if sys.platform not in ('darwin', 'linux'):
        raise ValueError('compiler RSS measurement requires macOS or Linux')
    work.mkdir(parents=True, exist_ok=True)
    output = work / 'facts.jsonl'
    errors = work / 'compiler.stderr'
    argv = [str(compiler), 'build-exe' if client else 'build-obj', '-target', TARGET,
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
    start = time.monotonic()
    with output.open('wb') as out, errors.open('wb') as err:
        process = subprocess.Popen(argv, cwd=ROOT, stdout=out, stderr=err)
        try:
            _, status, usage = os.wait4(process.pid, 0)
            process.returncode = os.waitstatus_to_exitcode(status)
        except BaseException:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            process.wait()
            raise
    elapsed = time.monotonic() - start
    if process.returncode:
        diagnostic = errors.read_text(errors='replace')
        raise RuntimeError(f'{source}: compiler exit {process.returncode}; stderr:\n{diagnostic}')
    rss_bytes = usage.ru_maxrss if sys.platform == 'darwin' else usage.ru_maxrss * 1024
    return output, elapsed, rss_bytes


def check_export(export: Path, compiler_digest: str, source: Path, client: bool, strip: bool, sqlite: bool):
    functions, digest = read_export(export)
    with export.open('rb') as stream:
        metadata = json.loads(stream.readline())
    if (metadata['compiler_build_id'] != compiler_digest or metadata['strip'] != strip
            or metadata['target'] != TARGET or metadata['optimize'] != 'debug'):
        raise ValueError(f'{source}: export compiler, target, optimize or strip identity mismatch')
    roots = select_roots(functions, source, client)
    modes = {}
    for strict in ((False,) if client else (True, False)):
        start = time.monotonic()
        results = [Checker(functions, [], lambda _: '', strict, BUDGET, ALTERNATIVES,
                           sqlite=sqlite).check(root) for root in roots]
        modes['strict' if strict else 'default'] = {
            'verdict': verdict(results), 'records': results, 'check_seconds': time.monotonic() - start,
        }
    return digest, roots, modes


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
    if case is not None:
        paths = [path for path in paths if str(path.relative_to(SPIKE / ('bpoz' if kind == 'clients' else 'fixtures')).with_suffix('')) == case]
        if len(paths) != 1:
            raise ValueError(f'unknown {kind} case: {case}')
    with compiler.open('rb') as binary:
        compiler_digest = hashlib.file_digest(binary, 'sha256').hexdigest()
    implementation = hashlib.sha256()
    for filename in ('checker.py', 'contracts.py', 'liveness.py', 'parser.py', 'runner.py', 'structured.py', 'structured_corpus.py'):
        data = Path(__file__).with_name(filename).read_bytes()
        implementation.update(filename.encode() + b'\0' + hashlib.sha256(data).digest())
    checker_digest = implementation.hexdigest()
    contracts_digest = hashlib.sha256(Path(__file__).with_name('contracts.py').read_bytes()).hexdigest()
    failures = []
    scratch = ROOT / '.work/tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    for path in paths:
        label = str(path.relative_to(SPIKE / ('bpoz' if kind == 'clients' else 'fixtures')).with_suffix(''))
        modules = client_modules(path, bpoz) if bpoz is not None and kind == 'clients' else {}
        for strip in (False, True):
            with tempfile.TemporaryDirectory(prefix='structured-corpus-', dir=scratch) as directory:
                export, export_seconds, export_rss = compile_export(compiler, path, modules, Path(directory), strip, client=kind == 'clients')
                digest, roots, modes = check_export(export, compiler_digest, path, kind == 'clients', strip, 'sqlite' in modules)
                export_bytes = export.stat().st_size
            for mode, result in modes.items():
                expected = header(path)['expect']
                if kind == 'fixtures' and mode == 'default' and label == 'disjoint/overlap_invalid':
                    expected = 'accepted'
                if result['verdict'] != expected:
                    failures.append(f"{label} strip={strip} {mode}: expected {expected}, observed {result['verdict']}")
                result['expected'] = expected
                result['reason'], result['contracts'] = describe(result['records'])
            print(json.dumps({'case': label, 'strip': strip, 'compiler_sha256': compiler_digest,
                              'bpoz_revision': BPOZ_REVISION if kind == 'clients' else None,
                              'export_sha256': digest, 'export_bytes': export_bytes,
                              'checker_sha256': checker_digest, 'contracts_sha256': contracts_digest,
                              'target': TARGET, 'optimize': 'debug',
                              'export_seconds': export_seconds, 'export_peak_rss_bytes': export_rss, 'roots': roots,
                              'alternative_bound': ALTERNATIVES, 'visit_budget': BUDGET,
                              'modes': modes}, sort_keys=True), flush=True)
    if check:
        for failure in failures:
            print('check failed: ' + failure, file=sys.stderr)
    return int(check and bool(failures))


def main() -> int:
    parser = argparse.ArgumentParser(description='Export and check the ownership corpus. Each case runs in both strip and checker modes. The first compiler or export error stops the run.')
    parser.add_argument('kind', choices=('fixtures', 'clients'), help='corpus to check')
    parser.add_argument('--compiler', required=True, type=Path, help='explicit ownership-export compiler')
    parser.add_argument('--bpoz', type=Path, help='pinned big-pile-of-zig checkout, required for clients')
    parser.add_argument('--case', help='one corpus-relative case without .zig')
    parser.add_argument('--check', action='store_true', help='exit 1 on a verdict disagreement')
    args = parser.parse_args()
    return run(args.compiler, args.kind, args.bpoz, args.case, args.check)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('structured corpus: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
