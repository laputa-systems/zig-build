import argparse
import concurrent.futures
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCK = HERE / 'juliet.lock.json'
CASES = HERE / 'cases.jsonl'
EXCLUDED = HERE / 'excluded.jsonl'
RULES = {
    'CWE415_Double_Free': 'R2',
    'CWE416_Use_After_Free': 'R1',
    'CWE562_Return_of_Stack_Variable_Address': 'R3',
    'CWE590_Free_Memory_Not_on_Heap': 'R2',
    'CWE761_Free_Pointer_Not_at_Start_of_Buffer': 'R2',
}
NAME = re.compile(r'^(?P<case>.+_\d\d)(?P<part>[a-z])?\.(?P<ext>c|cpp)$')
MEMORY_KIB = 8_000_000
TIMEOUT_SECONDS = 300
MAX_JOBS = 3
DIAGNOSTIC = re.compile(r'^\S+: error: (?P<message>.+)$', re.MULTILINE)
TODO = re.compile(r'warning: (?P<reason>TODO .+)')
ABSOLUTE_COMMENT = re.compile(r'^\s*//.*(?:^|[\s(])/[A-Za-z0-9_.-]+/', re.MULTILINE)


class BuildError(Exception):
    pass


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def jsonl(records: list[dict]) -> str:
    return ''.join(json.dumps(record, sort_keys=True) + '\n' for record in records)


def select(archive: Path) -> tuple[list[dict], list[dict]]:
    testcases = archive / 'C' / 'testcases'
    selected, excluded = [], []
    for cwe in sorted(RULES):
        groups: dict[tuple[Path, str], list[tuple[str, str, Path]]] = {}
        for path in sorted((testcases / cwe).rglob('*')):
            match = NAME.match(path.name) if path.is_file() else None
            if match:
                groups.setdefault((path.parent.relative_to(testcases), match['case']), []).append((match['part'] or '', match['ext'], path))
        for (directory, case), parts in sorted(groups.items()):
            extensions = {ext for _, ext, _ in parts}
            if extensions == {'cpp'}:
                continue
            if extensions != {'c'}:
                excluded.append({'case': case, 'cause': 'parts mix C and C++ sources'})
            elif 'w32' in case.lower():
                excluded.append({'case': case, 'cause': 'Windows-only case'})
            else:
                selected.append({'case': case, 'cwe': cwe, 'directory': directory,
                                 'parts': [path for _, _, path in sorted(parts)]})
    return selected, excluded


def run_capped(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    capped = ['sh', '-c', 'ulimit -v "$0" && exec "$@"', str(MEMORY_KIB), *argv]
    return subprocess.run(capped, env=env, capture_output=True, timeout=TIMEOUT_SECONDS)


def compiler_lib(compiler: Path) -> Path:
    lib = compiler.resolve().parent.parent / 'lib' / 'zig'
    if not lib.is_dir():
        raise BuildError(f'{lib} is not the compiler library directory')
    return lib


def path_roots(compiler: Path, archive: Path, work: Path) -> list[tuple[str, str]]:
    cwd = Path.cwd()
    roots = []
    for root, label in ((compiler_lib(compiler), '<zig-lib>'), (archive, '<juliet>'), (work, '<work>')):
        roots.append((str(root) + '/', label + '/'))
        if root.is_relative_to(cwd) and root != cwd:
            roots.append((str(root.relative_to(cwd)) + '/', label + '/'))
    return sorted(roots, key=lambda pair: -len(pair[0]))


def normalize(text: str, roots: list[tuple[str, str]]) -> str:
    for root, label in roots:
        text = text.replace(root, label)
    return text


def first_error(stderr: str, roots: list[tuple[str, str]]) -> str:
    messages = [match['message'] for match in DIAGNOSTIC.finditer(normalize(stderr, roots))]
    if not messages:
        return 'translate-c failed without diagnostics'
    if messages[0].startswith(('redefinition of', 'typedef redefinition')):
        return 'parts redefine a shared type or function, so one translation unit is impossible'
    return messages[0][:300]


def plain_compile(compiler: Path, path: Path, env: dict[str, str], roots: list[tuple[str, str]]) -> str:
    argv = [str(compiler), 'build-obj', '-target', 'x86_64-linux-musl', '-lc', '-O', 'Debug', '-fno-llvm', '-fno-emit-bin',
            '-fno-incremental', '-fstrip', str(path)]
    try:
        done = run_capped(argv, env)
    except subprocess.TimeoutExpired:
        return f'plain compile exceeded {TIMEOUT_SECONDS} seconds'
    if done.returncode:
        return 'translated source does not compile: ' + first_error(done.stderr.decode(errors='replace'), roots)
    return ''


def translate(item: dict, archive: Path, compiler: Path, flags: list[str], work: Path, out: Path, env: dict[str, str],
              roots: list[tuple[str, str]]) -> tuple[dict, str | None, str]:
    directory = archive / 'C' / 'testcases' / item['directory']
    if len(item['parts']) == 1:
        source = item['parts'][0]
    else:
        source = work / 'wrappers' / f'{item["case"]}.c'
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(''.join(f'#include "{part.name}"\n' for part in item['parts']))
    argv = [str(compiler), 'translate-c', *[flag.replace('{support}', str(archive / 'C' / 'testcasesupport')) for flag in flags],
            '-I', str(directory), str(source)]
    try:
        done = run_capped(argv, env)
    except subprocess.TimeoutExpired:
        return item, None, f'translate-c exceeded {TIMEOUT_SECONDS} seconds'
    if done.returncode:
        return item, None, first_error(done.stderr.decode(errors='replace'), roots)
    text = normalize(done.stdout.decode(), roots)
    if 'demoted to extern' in text:
        reason = TODO.search(text)
        return item, None, f'translate-c demoted a function to extern ({reason["reason"] if reason else "unsupported construct"})'
    if ABSOLUTE_COMMENT.search(text):
        raise BuildError(f'{item["case"]}: translated output keeps an absolute path')
    destination = out / item['directory'] / f'{item["case"]}.zig'
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(text.encode())
    cause = plain_compile(compiler, destination, env, roots)
    if cause:
        destination.unlink()
        return item, None, cause
    return item, text, ''


def build(archive: Path, compiler: Path, out: Path, work: Path, jobs: int, write: bool) -> int:
    if sys.platform == 'darwin':
        raise BuildError('refusing to run translate-c on macOS: run this script on Linux x86-64')
    if not 1 <= jobs <= MAX_JOBS:
        raise BuildError(f'--jobs must be between 1 and {MAX_JOBS}')
    lock = json.loads(LOCK.read_text())
    actual = sha256_file(compiler)
    if actual != lock['translator']['sha256']:
        raise BuildError(f'compiler sha256 {actual} does not match the lock')
    archive, out, work = archive.resolve(), out.resolve(), work.resolve()
    if not (archive / 'C' / 'testcases').is_dir():
        raise BuildError(f'{archive} is not an extracted Juliet archive')
    if out.exists() and any(out.iterdir()):
        raise BuildError(f'{out} is not empty')
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    (work / 'cache').mkdir(exist_ok=True)
    (work / 'global').mkdir(exist_ok=True)
    env = {'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin', 'ZIG_LOCAL_CACHE_DIR': str(work / 'cache'),
           'ZIG_GLOBAL_CACHE_DIR': str(work / 'global')}
    roots = path_roots(compiler, archive, work)
    selected, excluded = select(archive)
    flags = lock['translator']['flags']
    results = [translate(selected[0], archive, compiler, flags, work, out, env, roots)]
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        results += list(pool.map(lambda item: translate(item, archive, compiler, flags, work, out, env, roots), selected[1:]))
    cases = []
    for item, text, cause in results:
        if text is None:
            excluded.append({'case': item['case'], 'cause': cause})
            continue
        relative = Path(item['directory']) / f'{item["case"]}.zig'
        digest = hashlib.sha256(text.encode()).hexdigest()
        for kind, expect in (('bad', 'invalid'), ('good', 'valid')):
            entry = f'pub export fn {item["case"]}_{kind}('
            if text.count(entry) != 1:
                excluded.append({'case': f'{item["case"]}:{kind}', 'cause': f'entry marker occurs {text.count(entry)} times'})
                continue
            record = {'id': f'{item["case"]}:{kind}', 'base': 'juliet', 'source': str(relative), 'sha256': digest,
                      'build': 'obj', 'entry': entry, 'expect': expect, 'libc': True}
            if expect == 'invalid':
                record['rule'] = RULES[item['cwe']]
            cases.append(record)
    cases.sort(key=lambda record: record['id'])
    excluded.sort(key=lambda record: record['case'])
    produced = {CASES: jsonl(cases), EXCLUDED: jsonl(excluded)}
    if write:
        for path, text in produced.items():
            path.write_text(text)
    else:
        for path, text in produced.items():
            if path.read_text() != text:
                raise BuildError(f'{path.name} does not match the regenerated manifest')
    print(f'cases={len(cases)} excluded={len(excluded)} files={len(selected) - sum(1 for _, text, _ in results if text is None)}')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description='Translate the Juliet 1.3 C cases for CWE-415, 416, 562, 590 and 761 with zig translate-c and verify them against cases.jsonl. Runs on Linux x86-64 only.',
                                     epilog='Example: build.py --archive juliet/ --compiler zig --out translated/ --work scratch/')
    parser.add_argument('--archive', type=Path, required=True, help='directory holding the extracted archive (contains C/)')
    parser.add_argument('--compiler', type=Path, required=True, help='zig executable whose sha256 matches juliet.lock.json')
    parser.add_argument('--out', type=Path, required=True, help='empty directory that receives the translated tree')
    parser.add_argument('--work', type=Path, required=True, help='scratch directory for wrapper sources and zig caches')
    parser.add_argument('--jobs', type=int, default=3, help='concurrent zig processes, at most 3')
    parser.add_argument('--write-manifest', action='store_true', help='rewrite cases.jsonl and excluded.jsonl instead of verifying them')
    args = parser.parse_args()
    try:
        return build(args.archive, args.compiler, args.out, args.work, args.jobs, args.write_manifest)
    except BuildError as error:
        print(f'build.py: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
