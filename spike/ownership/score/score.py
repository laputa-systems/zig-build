import argparse
import collections
import concurrent.futures
import dataclasses
import functools
import hashlib
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Hashable, Iterable, Mapping, Protocol

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts'))
from process import check_interrupted, run_cli
SPIKE = ROOT / 'spike/ownership'
sys.path.insert(0, str(SPIKE / 'air'))
from capped_process import MEMORY_LIMIT_BYTES, MemoryLimitExceeded, run_measured
from export_bundle import BundleError, check_fields, capture_export, export_name, is_sha256, new_capture, read_manifest, restore_export, write_manifest
from parser import Function
from package_builds import PackageBuildError, TestInvocation, read_test_invocations

CORPORA = SPIKE / 'corpora'
LOCK = CORPORA / 'corpora.lock.json'
AUTHORED = frozenset({'fixtures', 'clients', 'rust-parity'})
VISIT_BUDGET = 200_000
ALTERNATIVES = 4
CAPTURE_FIELDS = {'compiler_sha256', 'corpora', 'inputs', 'slice', 'builds'}
BUILD_FIELDS = {'cases', 'module', 'package'}
CAPTURED_CASE_FIELDS = {'corpus', 'id', 'slice', 'source_sha256'}
OUTCOME_FIELDS = {'timing', 'reason', 'export_sha256', 'selections'}
PACKAGE_FIELDS = {'reason', 'tests'}
SELECTION_FIELDS = {'roots', 'package_roots'}
TIMING_FIELDS = {'plain_seconds', 'export_seconds', 'export_bytes'}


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
    package: Path | None = None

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
    reached: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    trusted: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    visits: int = 0
    export_seconds: float = 0.0
    plain_seconds: float = 0.0
    checker_seconds: float = 0.0
    export_bytes: int = 0

    @property
    def trusted_instances(self) -> int:
        return sum(map(len, self.trusted.values()))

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
        package = roots[base] / 'libs' / entry['id'] if corpus == 'bpoz-modules' else None
        cases.append(Case(corpus=corpus, source=roots[base] / entry.pop('source'), modules=modules,
                          root_imports=None if root_imports is None else tuple(root_imports), package=package, **entry))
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


def run_capped(argv: list[str], output: Path, errors: Path, limit_bytes: int = MEMORY_LIMIT_BYTES, *, cwd: Path = ROOT) -> tuple[int, float]:
    status, seconds, _ = run_measured(argv, output, errors, cwd, limit_bytes, check_interrupted)
    return status, seconds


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


def package_directories(case: Case) -> dict[str, Path]:
    root_imports = case.root_imports if case.root_imports is not None else tuple(m.name for m in case.modules)
    modules = {module.name: module for module in case.modules}
    modules['root'] = Module('root', case.source, root_imports)
    queue = collections.deque([('root', 'root')])
    directories = {}
    seen = {'root'}
    while queue:
        name, namespace = queue.popleft()
        module = modules[name]
        if module.path is not None:
            directories[namespace] = module.path.parent
        children = {}
        for spec in module.imports:
            alias, separator, target = spec.partition('=')
            children[alias] = target if separator else alias
        for alias, target in sorted(children.items()):
            if target not in seen:
                seen.add(target)
                parent = 'dep' if name == 'root' else namespace
                queue.append((target, f'{parent}/{alias}'))
    return directories


def select(functions: dict[str, list[Function]], case: Case) -> dict:
    from structured import PackageSources, select_roots

    marker = None if case.entry == 'all' else case.entry.encode()
    scope = 'module' if case.build == 'test' and marker is None else 'file'
    if case.package is not None and scope == 'module':
        scope = PackageSources(case.package, package_directories(case))
    return {'roots': select_roots(functions, case.source, marker, scope=scope), 'package_roots': isinstance(scope, PackageSources)}


def check_functions(functions: dict[str, list[Function]], export_digest: str, case: Case, selection: dict, budget: int) -> list[dict]:
    from checker import Checker

    results = []
    roots = selection['roots']
    package_roots = set(roots) if selection['package_roots'] else None

    def by_owner(identities: Iterable[str]) -> dict[str, list[str]]:
        groups: dict[str, list[str]] = collections.defaultdict(list)
        for identity in identities:
            declaration = functions[identity][0].declaration
            if declaration is None:
                raise ScoreError(f'missing exported declaration for {identity}')
            namespace = declaration.partition(':')[0]
            if namespace == 'std':
                owner = 'std'
            elif (identity in package_roots if package_roots is not None else namespace == 'root'):
                owner = 'corpus'
            else:
                owner = 'other'
            groups[owner].append(f'{export_digest}/{identity}' if identity.startswith('unsupported:') else identity)
        return dict(groups)

    for root in roots:
        start = time.monotonic()
        result = Checker(functions, [], lambda _: '', case.mode == 'strict', budget, ALTERNATIVES).check(root)
        results.append({
            'root': functions[root][0].declaration, 'verdict': result['verdict'],
            'rules': sorted({violation[0] for violation in result['violations']}),
            'reasons': sorted({reason.split('(')[0] for reason in result['unproven']}),
            'contracts': sorted(result['contracts']),
            'interpreted_instances': result.get('interpreted_instance_count', 0),
            'reached': by_owner(result['reached_instances']), 'trusted': by_owner(result['contract_instances']),
            'visits': result['visits'],
            'checker_seconds': time.monotonic() - start})
    return results


def check_entries(export: Path, cases: list[Case], budget: int, given: list[dict | None] | None = None,
                  selected: Path | None = None, check: bool = True) -> list[list[dict]]:
    from structured import read_export

    functions, digest = read_export(export)
    if given is None:
        selections = [select(functions, case) for case in cases]
        if selected is not None:
            write_atomically(selected, [json.dumps(selections)])
    else:
        missing = [f'{case.corpus}/{case.id}' for case, selection in zip(cases, given, strict=True) if selection is None]
        if missing:
            raise ScoreError(f'the capture holds no root selection for {", ".join(missing)}; capture again')
        selections = given
    if not check:
        return []
    return [check_functions(functions, digest, case, selection, budget) for case, selection in zip(cases, selections, strict=True)]


def case_key(case: Case) -> str:
    return f'{case.corpus}/{case.id}'


def encode_case(case: Case, work: Path) -> str:
    modules = [{'name': m.name, 'path': str(m.path or work / 'generated' / f'{m.name}.zig'), 'imports': m.imports}
               for m in case.modules] if case.package is not None else []
    return json.dumps(dataclasses.asdict(case) | {'source': str(case.source), 'modules': modules,
                                                  'package': str(case.package) if case.package is not None else None})


def decode_case(text: str) -> Case:
    fields = json.loads(text)
    modules = tuple(Module(m['name'], Path(m['path']), tuple(m['imports'])) for m in fields['modules'])
    imports = fields['root_imports']
    return Case(**fields | {'source': Path(fields['source']), 'modules': modules,
                            'root_imports': tuple(imports) if imports is not None else None,
                            'package': Path(fields['package']) if fields['package'] is not None else None})


def case_record(case: Case, **fields) -> Record:
    return Record(corpus=case.corpus, id=case.id, slice=case.slice, expect=case.expect, rule=case.rule, **fields)


class Builds(Protocol):
    replayed: bool

    def module(self, cases: list[Case], work: Path) -> dict: ...

    def package(self, case: Case, work: Path) -> tuple[dict, list[Case]]: ...

    def finish(self, cases: list[Case], module: dict, package: dict | None) -> None: ...


def needs_package_tests(case: Case, records: list[Record]) -> bool:
    return (case.package is not None and len(records) == 1 and records[0].root == '-'
            and records[0].reasons == ('export:no-root-instance',))


def check_build(cases: list[Case], builds: Builds, scratch: Path, budget: int) -> list[Record]:
    case = cases[0]
    with tempfile.TemporaryDirectory(prefix='score-', dir=scratch) as directory:
        work = Path(directory)
        module = builds.module(cases, work)
        records = outcome_records(cases, module, work, budget, builds.replayed)
        package = None
        if needs_package_tests(case, records):
            if len(cases) != 1:
                raise ScoreError('package test configurations must be scored independently')
            package, targets = builds.package(case, work)
            if package['reason'] is not None:
                records = [dataclasses.replace(records[0], reasons=(package['reason'],))]
            else:
                for index, (target, outcome) in enumerate(zip(targets, package['tests'], strict=True)):
                    records.extend(outcome_records([target], outcome, work / str(index), budget, builds.replayed))
                records = package_records(records)
        builds.finish(cases, module, package)
        return records


def capture_build(cases: list[Case], builds: Builds, scratch: Path) -> list[Record]:
    """Compile, export and select roots as check_build does, but check nothing and return no records.

    Package tests run under the same condition as in check_build: a single-case package build whose export
    selects no root, which is exactly when check_build records export:no-root-instance."""
    case = cases[0]
    with tempfile.TemporaryDirectory(prefix='score-', dir=scratch) as directory:
        work = Path(directory)
        module = builds.module(cases, work)
        select_outcome(cases, module, work)
        package = None
        selection = module['selections'].get(case_key(case))
        if case.package is not None and len(cases) == 1 and selection is not None and not selection['roots']:
            package, targets = builds.package(case, work)
            if package['reason'] is None:
                for index, (target, outcome) in enumerate(zip(targets, package['tests'], strict=True)):
                    select_outcome([target], outcome, work / str(index))
        builds.finish(cases, module, package)
        return []


def select_outcome(cases: list[Case], outcome: dict, work: Path) -> None:
    if outcome['reason'] is None:
        check_roots(cases, work / 'facts.jsonl', work, 0, outcome['timing'], outcome['selections'], False, check=False)


def outcome_records(cases: list[Case], outcome: dict, work: Path, budget: int, replayed: bool) -> list[Record]:
    if outcome['reason'] is not None:
        return [case_record(item, root='-', verdict='unproven', reasons=(outcome['reason'],), **outcome['timing']) for item in cases]
    return check_roots(cases, work / 'facts.jsonl', work, budget, outcome['timing'], outcome['selections'], replayed)


class Capture:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.builds: dict[str, dict] = {}
        self.lock = threading.Lock()

    def store(self, export: Path) -> str:
        with export.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        capture_export(export, self.directory, digest)
        return digest

    def add(self, cases: list[Case], module: dict, package: dict | None) -> None:
        build = {'cases': [{'corpus': case.corpus, 'id': case.id, 'slice': case.slice, 'source_sha256': case.sha256} for case in cases],
                 'module': module, 'package': package}
        with self.lock:
            self.builds[case_key(cases[0])] = build

    def manifest(self, cases: list[Case], compiler_digest: str, corpora: list[str], roots: dict[str, Path], part: str) -> dict:
        lock = json.loads(LOCK.read_text())
        order = {case_key(case): index for index, case in enumerate(cases)}
        return {'compiler_sha256': compiler_digest, 'slice': part,
                'corpora': {corpus: lock['corpora'][corpus]['manifest_sha256'] for corpus in corpora},
                'inputs': {name: {'path': str(path), 'revision': lock['inputs'].get(name, {}).get('revision')}
                           for name, path in sorted(roots.items()) if name != 'repo'},
                'builds': [self.builds[key] for key in sorted(self.builds, key=order.__getitem__)]}


class LiveBuilds:
    replayed = False

    def __init__(self, compiler: Path, capture: Capture | None) -> None:
        self.compiler = compiler
        self.capture = capture

    def module(self, cases: list[Case], work: Path) -> dict:
        return self.invocation(cases, work)

    def package(self, case: Case, work: Path) -> tuple[dict, list[Case]]:
        assert case.package is not None
        if sys.platform == 'darwin' and os.uname().machine == 'arm64':
            raise ScoreError('configured package tests build native tools; run the scoreboard on x86-64 Linux')
        checkout = work / 'checkout'
        revision = json.loads(LOCK.read_text())['inputs']['bpoz']['revision']
        cwd = checkout / 'libs' / case.package.name
        for argv in (['git', 'clone', '--quiet', '--shared', '--no-checkout', str(case.package.parent.parent), str(checkout)],
                     ['git', '-C', str(checkout), 'checkout', '--quiet', '--detach', revision]):
            try:
                status, _ = run_capped(argv, work / 'git.out', work / 'git.err')
            except MemoryLimitExceeded:
                return {'reason': 'export:staging-memory-limit', 'tests': []}, []
            if status:
                raise ScoreError(f'cannot stage pinned package tests: {(work / "git.err").read_text(errors="replace")[-400:]}')
        shutil.copyfile(Path(__file__).with_name('package-tests.zig'), cwd / 'ownership-compile.zig')
        shutil.copyfile(cwd / 'build.zig.zon', cwd / 'ownership-compile.zig.zon')
        flags = ['build', '--build-file', 'ownership-compile.zig', '--cache-dir', str(work / 'build-cache'),
                 '--verbose', '-Dtarget=x86_64-linux',
                 '-Doptimize=Debug', 'ownership-test-builds', '-j1']
        errors = work / 'configure.err'
        try:
            status, _ = run_capped([str(self.compiler), *flags], work / 'configure.out', errors, cwd=cwd)
        except MemoryLimitExceeded:
            return {'reason': 'export:configure-memory-limit', 'tests': []}, []
        if status:
            raise ScoreError(f'{case.corpus}/{case.id}: package test configuration failed: {errors.read_text(errors="replace")[-400:]}')
        try:
            invocations = read_test_invocations(errors.read_text(), cwd)
        except PackageBuildError as exc:
            raise ScoreError(f'{case.corpus}/{case.id}: {exc}') from exc
        targets, tests = [], []
        for index, invocation in enumerate(invocations):
            (_, source, imports), *modules = invocation.modules
            configured = dataclasses.replace(case, package=cwd, source=source,
                                             sha256=hashlib.sha256(source.read_bytes()).hexdigest(), root_imports=imports,
                                             modules=tuple(Module(*module) for module in modules))
            output = work / str(index)
            output.mkdir()
            targets.append(configured)
            tests.append(self.invocation([configured], output, invocation=invocation, cwd=cwd))
        return {'reason': None, 'tests': tests}, targets

    def finish(self, cases: list[Case], module: dict, package: dict | None) -> None:
        if self.capture is not None:
            self.capture.add(cases, module, package)

    def invocation(self, cases: list[Case], work: Path, *, invocation: TestInvocation | None = None, cwd: Path = ROOT) -> dict:
        case = cases[0]

        def command(export: bool) -> list[str]:
            if invocation is None:
                return compile_argv(self.compiler, case, work, export)
            argv = [str(self.compiler), 'test', *invocation.arguments, '--test-no-exec',
                    '--cache-dir', str(work / ('cache' if export else 'plain-cache')),
                    '--global-cache-dir', str(work / ('global' if export else 'plain-global'))]
            if export:
                argv.append('--ownership-export')
            return argv

        def outcome(reason: str | None, **timing) -> dict:
            return {'timing': timing, 'reason': reason, 'export_sha256': None, 'selections': {}}

        export = work / 'facts.jsonl'
        try:
            plain_status, plain_seconds = run_capped(command(False), work / 'plain.out', work / 'plain.err', cwd=cwd)
        except MemoryLimitExceeded:
            return outcome('compile:memory-limit')
        if plain_status:
            if all(item.slice == 'dev' for item in cases):
                diagnostic = (work / 'plain.err').read_text(errors='replace')[-400:]
                print(f'{case.corpus}/{case.id}: source does not compile: {diagnostic}', file=sys.stderr)
            return outcome('compile:error', plain_seconds=plain_seconds)
        try:
            status, export_seconds = run_capped(command(True), export, work / 'export.err', cwd=cwd)
        except MemoryLimitExceeded:
            return outcome('export:memory-limit', plain_seconds=plain_seconds)
        if status or not export.stat().st_size:
            return outcome(export_failure(work / 'export.err'), export_seconds=export_seconds, plain_seconds=plain_seconds)
        result = outcome(None, export_seconds=export_seconds, plain_seconds=plain_seconds, export_bytes=export.stat().st_size)
        if self.capture is not None:
            result['export_sha256'] = self.capture.store(export)
        return result


class ReplayedBuilds:
    replayed = True

    def __init__(self, bundle: Path, builds: list[dict], located: dict[str, int]) -> None:
        self.bundle = bundle
        self.builds = builds
        self.located = located

    def build(self, cases: list[Case]) -> dict:
        indices = {self.located[case_key(case)] for case in cases}
        if len(indices) != 1:
            raise ScoreError(f'{case_key(cases[0])}: replayed cases span several captured builds')
        return self.builds[indices.pop()]

    def restore(self, outcome: dict, work: Path, case: Case) -> None:
        if outcome['reason'] is None:
            restore_export(self.bundle / export_name(outcome['export_sha256']), work / 'facts.jsonl', outcome['export_sha256'],
                           case_key(case), check_interrupted)

    def module(self, cases: list[Case], work: Path) -> dict:
        module = self.build(cases)['module']
        self.restore(module, work, cases[0])
        return module

    def package(self, case: Case, work: Path) -> tuple[dict, list[Case]]:
        package = self.build([case])['package']
        if package is None:
            raise ScoreError(f'{case_key(case)}: the capture holds no package test outcome; capture again')
        for index, outcome in enumerate(package['tests']):
            output = work / str(index)
            output.mkdir()
            self.restore(outcome, output, case)
        return package, [case] * len(package['tests'])

    def finish(self, cases: list[Case], module: dict, package: dict | None) -> None:
        pass


def package_records(records: list[Record]) -> list[Record]:
    empty = [i for i, record in enumerate(records)
             if record.root == '-' and record.reasons == ('export:no-root-instance',)]
    if not empty:
        return records
    recipient = next((i for i, record in enumerate(records) if record.root != '-'), empty[0])
    absorbed = set(empty) - {recipient}
    first = records[recipient]
    combined = dataclasses.replace(first, **{
        key: getattr(first, key) + sum(getattr(records[i], key) for i in absorbed)
        for key in ('plain_seconds', 'export_seconds', 'export_bytes')})
    return [combined if i == recipient else record for i, record in enumerate(records) if i not in absorbed]


def check_roots(cases: list[Case], export: Path, work: Path, budget: int, timing: dict,
                selections: dict[str, dict | None], replayed: bool, *, check: bool = True) -> list[Record]:
    """Run the capped worker over one export. With check=False the worker selects roots, which are kept
    in selections, and checks nothing; the result is then always empty."""
    assert check or not replayed
    entries = work / 'entries.jsonl'
    entries.write_text(''.join(encode_case(case, work) + '\n' for case in cases))
    selected = work / 'selections.json'
    write_atomically(selected, [json.dumps([selections.get(case_key(case)) for case in cases])])

    def keep_selections() -> None:
        if not replayed:
            for case, selection in zip(cases, json.loads(selected.read_text()), strict=True):
                if selection is not None:
                    selections[case_key(case)] = selection

    try:
        worker_status, _ = run_capped([sys.executable, '-B', __file__, '--check-export', str(export), str(entries), str(budget),
                                       str(selected), 'replay' if replayed else 'select' if check else 'select-only'],
                                      work / 'checker.json', work / 'checker.err')
    except MemoryLimitExceeded:
        keep_selections()
        if len(cases) > 1:
            return [record for case in cases
                    for record in check_roots([case], export, work, budget, timing, selections, replayed, check=check)]
        if not check:
            return []
        return [case_record(cases[0], root='-', verdict='unproven', reasons=('checker:memory-limit',), **timing)]
    keep_selections()
    if not check and worker_status in (0, os.EX_DATAERR):
        return []
    if worker_status == os.EX_DATAERR:
        return [case_record(case, root='-', verdict='unproven', reasons=('export:invalid-stream',), **timing)
                for case in cases]
    if worker_status:
        case = cases[0]
        raise ScoreError(f'{case.corpus}/{case.id}: checker failed: {(work / "checker.err").read_text(errors="replace")[-600:]}')
    groups = json.loads((work / 'checker.json').read_text())
    return [record for case, results in zip(cases, groups, strict=True) for record in entry_records(case, results, timing)]


def entry_records(case: Case, results: list[dict], timing: dict) -> list[Record]:
    blank = functools.partial(case_record, case)
    if not results:
        return [blank(root='-', verdict='unproven', reasons=('export:no-root-instance',), **timing)]
    if case.judge == 'case' and len(results) > 1:
        results = [fold(results)]
    records = []
    for result in results:
        records.append(blank(**result | {name: tuple(result[name]) for name in ('rules', 'reasons', 'contracts')}, **timing))
        timing = {}
    return records


def distinct_instances(groups: Iterable[Mapping[str, Iterable[str]]]) -> dict[str, set[str]]:
    combined: dict[str, set[str]] = collections.defaultdict(set)
    for group in groups:
        for owner, identities in group.items():
            combined[owner].update(identities)
    return combined


def fold(results: list[dict]) -> dict:
    verdicts = {result['verdict'] for result in results}
    return {
        'root': '*' if len(results) > 1 else results[0]['root'],
        'verdict': next(verdict for verdict in ('rejected', 'unproven', 'accepted') if verdict in verdicts),
        **{name: sorted({item for result in results for item in result[name]}) for name in ('rules', 'reasons', 'contracts')},
        **{name: {owner: sorted(ids) for owner, ids in distinct_instances(r[name] for r in results).items()}
           for name in ('reached', 'trusted')},
        **{name: sum(result[name] for result in results) for name in ('interpreted_instances', 'visits', 'checker_seconds')}}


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
        reached = distinct_instances(record.reached for record in group)
        trusted = distinct_instances(record.trusted for record in group)
        plain = sum(record.plain_seconds for record in group)
        summary[f'{corpus}/{part}'] = {
            'records': len(group), 'valid': valid, 'invalid': invalid,
            'verdicts': dict(collections.Counter(record.verdict for record in group)),
            'wrong_acceptances': outcomes['wrong-acceptance'],
            'false_rejections': outcomes['false-rejection'],
            'rejection_rate': rate(outcomes['rejected-right'], invalid),
            'acceptance_rate': rate(outcomes['accepted-right'], valid),
            'trusted_share': rate(len(set().union(*trusted.values())), len(set().union(*reached.values()))),
            'trust_by_owner': {owner: {'reached': len(reached[owner]), 'trusted': len(trusted[owner]),
                                      'share': rate(len(trusted[owner]), len(reached[owner]))}
                               for owner in ('corpus', 'std', 'other')},
            'trusted_declarations': len({name for record in group for name in record.contracts}),
            'export_over_plain_compile': rate(round(sum(record.export_seconds for record in group) * 10_000), round(plain * 10_000)),
            'checker_seconds': round(sum(record.checker_seconds for record in group), 3),
            'unproven_reasons': dict(collections.Counter(reason for record in group for reason in record.reasons).most_common()),
        }
    return summary


def build_key(case: Case) -> tuple[Path, str, bool, tuple[Module, ...], tuple[str, ...] | None]:
    return case.source, case.build, case.libc, case.modules, case.root_imports


def score(cases: list[Case], check: Callable[[list[Case]], list[Record]], jobs: int, *,
          verify: Callable[[Case], None], key: Callable[[Case], Hashable]) -> tuple[list[Record], dict]:
    if not cases:
        raise ScoreError('no cases selected')
    for case in cases:
        verify(case)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
    try:
        builds = (list(group) for _, group in itertools.groupby(cases, key=key))
        records = [record for group in pool.map(check, builds) for record in group]
    finally:
        pool.shutdown(cancel_futures=True)
    return records, summarize(records)


def failures(summary: dict) -> list[str]:
    failed = []
    for name, group in summary.items():
        if group['wrong_acceptances']:
            failed.append(f'{name}: {group["wrong_acceptances"]} wrong acceptances')
        if group['false_rejections']:
            failed.append(f'{name}: false rejections ({group["false_rejections"]})')
        for reason, count in sorted(group['unproven_reasons'].items()):
            if reason.startswith(('compile:', 'export:')):
                failed.append(f'{name}: {reason} ({count})')
    return failed


def write_atomically(path: Path, lines: Iterable[str]) -> None:
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        with temporary.open('w') as output:
            output.writelines(lines)
        os.replace(temporary, path)


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError('must be at least 1')
    return value


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description='Score one checker revision over the pinned ownership corpora. Exits 1 on a wrong acceptance, a false rejection, a compilation or export failure, an empty selection, or an unpinned input. Every compiler and checker process is killed above 4 GiB resident memory and its case is recorded as unproven. '
                    'With --capture, a compiler run also keeps every export it produced; --replay scores such a capture again with the current checker and no compiler or input directories.',
        epilog='Examples:\n'
               '  score.py --compiler /path/to/zig --corpus clients --input bpoz=/path/to/big-pile-of-zig --out .work/tmp/score-out\n'
               '  score.py --compiler /path/to/zig --input bpoz=DIR --input juliet=DIR --input mutants=DIR --capture .work/capture/score --out .work/tmp/score-out\n'
               '  score.py --compiler /path/to/zig --input bpoz=DIR --corpus bpoz-modules --capture .work/capture/bpoz --capture-only --out .work/tmp/score-capture\n'
               '  score.py --replay .work/capture/score --slice dev --jobs 8 --out .work/tmp/score-replay',
        formatter_class=argparse.RawDescriptionHelpFormatter)
    source = result.add_mutually_exclusive_group(required=True)
    source.add_argument('--compiler', type=Path, help='ownership-export compiler')
    source.add_argument('--replay', type=Path, metavar='DIR',
                        help='score the exports a --capture run kept in DIR instead of compiling; takes neither --input nor --capture. '
                             'Fails unless the manifest exists, every selected case was captured with the current corpus pins and input revisions, '
                             'and every export matches its SHA-256. plain_seconds, export_seconds and export_bytes in the records are the captured '
                             'values, and summary.json names the capture under run.replay')
    result.add_argument('--capture', type=Path, metavar='DIR',
                        help='with --compiler: also keep each export zstd-compressed in DIR, which must not exist, with the root selection '
                             'and compile and export outcomes of every scored build, and write DIR/manifest.json when the run completes')
    result.add_argument('--capture-only', action='store_true',
                        help='with --capture: compile, export and select roots exactly as a capture does, but check nothing. '
                             'Writes the same manifest, which --replay scores like any capture; --out gets no records.jsonl (a stale one is removed) '
                             'and a summary.json whose run.scored is false and whose capture member counts builds, exports and failure reasons '
                             'instead of verdicts. Exits 1 on a compilation or export failure')
    result.add_argument('--corpus', action='append', help='corpus to run; repeat for several; default is every pinned corpus')
    result.add_argument('--slice', choices=('dev', 'held-out', 'all'), default='all', help='cases to run')
    result.add_argument('--input', action='append', default=[], metavar='NAME=PATH',
                        help='directory holding the sources of an external corpus base: bpoz, juliet, or mutants; repeat for several')
    result.add_argument('--jobs', type=positive, default=max(1, (os.cpu_count() or 2) // 2), help='parallel cases')
    result.add_argument('--budget', type=int, default=VISIT_BUDGET, help='instruction visits per root')
    result.add_argument('--out', required=True, type=Path, help='directory for records.jsonl and summary.json')
    return result


def select_cases(corpora: list[str], roots: dict[str, Path], part: str) -> list[Case]:
    return [case for corpus in corpora for case in load_cases(corpus, roots, CORPORA, LOCK) if part in ('all', case.slice)]


def score_live(args: argparse.Namespace, roots: dict[str, Path]) -> tuple[list[Record], dict, dict]:
    compiler = args.compiler.resolve()
    if not compiler.is_file():
        raise ScoreError(f'compiler is not a file: {compiler}')
    with compiler.open('rb') as binary:
        compiler_digest = hashlib.file_digest(binary, 'sha256').hexdigest()
    verify_inputs(roots, LOCK)
    corpora = args.corpus or sorted(json.loads(LOCK.read_text())['corpora'])
    cases = select_cases(corpora, roots, args.slice)
    identity = {'compiler_sha256': compiler_digest, 'visit_budget': args.budget, 'alternative_bound': ALTERNATIVES,
                'slice': args.slice, 'corpora': corpora}

    def run(capture: Capture | None) -> tuple[list[Record], dict]:
        with tempfile.TemporaryDirectory(prefix='score-run-', dir=scratch_directory()) as scratch:
            builds = LiveBuilds(compiler, capture)
            if args.capture_only:
                check = functools.partial(capture_build, builds=builds, scratch=Path(scratch))
            else:
                check = functools.partial(check_build, builds=builds, scratch=Path(scratch), budget=args.budget)
            return score(cases, check, args.jobs, verify=verify_source, key=build_key)

    if args.capture is None:
        return *run(None), identity
    with new_capture(args.capture, 'score') as directory:
        capture = Capture(directory)
        records, summary = run(capture)
        manifest = capture.manifest(cases, compiler_digest, corpora, roots, args.slice)
        write_manifest(directory, manifest)
    if args.capture_only:
        return records, capture_summary(manifest, directory), identity | {'scored': False}
    return records, summary, identity


def capture_summary(manifest: dict, directory: Path) -> dict:
    outcomes = [(build, outcome) for build in manifest['builds']
                for outcome in [build['module'], *(build['package'] or {'tests': []})['tests']]]
    exports = {outcome['export_sha256']: outcome['timing']['export_bytes'] for _, outcome in outcomes if outcome['reason'] is None}
    reasons = collections.Counter(outcome['reason'] for _, outcome in outcomes if outcome['reason'] is not None)
    reasons.update(build['package']['reason'] for build in manifest['builds']
                   if build['package'] is not None and build['package']['reason'] is not None)
    unselected = sum(outcome['selections'].get(f'{case["corpus"]}/{case["id"]}') is None
                     for build, outcome in outcomes if outcome['reason'] is None for case in build['cases'])
    return {'builds': len(manifest['builds']), 'cases': sum(len(build['cases']) for build in manifest['builds']),
            'package_builds': sum(build['package'] is not None for build in manifest['builds']),
            'exports': len(exports), 'export_bytes': sum(exports.values()),
            'compressed_bytes': sum(path.stat().st_size for path in directory.glob('*.jsonl.zst')),
            'unselected_cases': unselected, 'failure_reasons': dict(reasons.most_common())}


def check_outcome(outcome: object, where: str) -> None:
    check_fields(outcome, OUTCOME_FIELDS, f'{where}: outcome')
    assert isinstance(outcome, dict)
    if not isinstance(outcome['timing'], dict) or not set(outcome['timing']) <= TIMING_FIELDS:
        raise BundleError(f'{where}: captured timing fields are not within {sorted(TIMING_FIELDS)}')
    if outcome['reason'] is not None:
        if not isinstance(outcome['reason'], str) or outcome['export_sha256'] is not None or outcome['selections'] != {}:
            raise BundleError(f'{where}: a failed build carries an export or root selections')
        return
    if not is_sha256(outcome['export_sha256']):
        raise BundleError(f'{where}: malformed export SHA-256')
    if not isinstance(outcome['selections'], dict):
        raise BundleError(f'{where}: malformed root selections')
    for key, selection in outcome['selections'].items():
        if selection is not None:
            check_fields(selection, SELECTION_FIELDS, f'{where}: {key}: root selection')


def load_capture(bundle: Path) -> tuple[dict, str, dict[str, tuple[int, dict]]]:
    manifest, digest = read_manifest(bundle, CAPTURE_FIELDS)
    where = bundle / 'manifest.json'
    if not is_sha256(manifest['compiler_sha256']):
        raise BundleError(f'{where}: malformed compiler SHA-256')
    for name, entry in manifest['inputs'].items():
        check_fields(entry, {'path', 'revision'}, f'{where}: input {name}')
    located = {}
    for number, build in enumerate(manifest['builds']):
        check_fields(build, BUILD_FIELDS, f'{where}: build {number}')
        check_outcome(build['module'], f'{where}: build {number}')
        if build['package'] is not None:
            check_fields(build['package'], PACKAGE_FIELDS, f'{where}: build {number}: package')
            for test in build['package']['tests']:
                check_outcome(test, f'{where}: build {number}: package test')
        for case in build['cases']:
            check_fields(case, CAPTURED_CASE_FIELDS, f'{where}: build {number}: case')
            key = f'{case["corpus"]}/{case["id"]}'
            if key in located:
                raise BundleError(f'{where}: {key} is captured twice')
            located[key] = number, case
    return manifest, digest, located


def score_replay(args: argparse.Namespace) -> tuple[list[Record], dict, dict]:
    bundle = args.replay.resolve()
    manifest, manifest_digest, located = load_capture(bundle)
    lock = json.loads(LOCK.read_text())
    corpora = args.corpus or sorted(lock['corpora'])
    for corpus in corpora:
        if corpus not in manifest['corpora']:
            raise ScoreError(f'{corpus}: corpus is absent from the capture')
        pinned = lock['corpora'].get(corpus, {}).get('manifest_sha256')
        if manifest['corpora'][corpus] != pinned:
            raise ScoreError(f'{corpus}: captured with manifest pin {manifest["corpora"][corpus]}, corpora.lock.json pins {pinned}')
    for name, entry in manifest['inputs'].items():
        pinned = lock['inputs'].get(name, {}).get('revision')
        if entry['revision'] != pinned:
            raise ScoreError(f'{name}: captured at revision {entry["revision"]}, pinned {pinned}')
    roots = {'repo': SPIKE} | {name: Path(entry['path']) for name, entry in manifest['inputs'].items()}
    cases = select_cases(corpora, roots, args.slice)

    def verify(case: Case) -> None:
        key = case_key(case)
        if key not in located:
            raise ScoreError(f'{key}: case is absent from the capture')
        number, captured = located[key]
        if (captured['slice'], captured['source_sha256']) != (case.slice, case.sha256):
            raise ScoreError(f'{key}: captured slice or source digest differs from the pinned case')
        build = manifest['builds'][number]
        for outcome in [build['module'], *(build['package'] or {'tests': []})['tests']]:
            if outcome['reason'] is None and not (bundle / export_name(outcome['export_sha256'])).is_file():
                raise ScoreError(f'{key}: missing export {export_name(outcome["export_sha256"])}')

    builds = ReplayedBuilds(bundle, manifest['builds'], {key: number for key, (number, _) in located.items()})
    with tempfile.TemporaryDirectory(prefix='score-replay-', dir=scratch_directory()) as scratch:
        check = functools.partial(check_build, builds=builds, scratch=Path(scratch), budget=args.budget)
        records, summary = score(cases, check, args.jobs, verify=verify, key=lambda case: located[case_key(case)][0])
    identity = {'compiler_sha256': manifest['compiler_sha256'], 'visit_budget': args.budget, 'alternative_bound': ALTERNATIVES,
                'slice': args.slice, 'corpora': corpora,
                'replay': {'capture_manifest_sha256': manifest_digest, 'captured_fields': sorted(TIMING_FIELDS)}}
    return records, summary, identity


def main() -> int:
    if sys.argv[1:2] == ['--check-export']:
        from structured import InvalidExport

        export, entries, budget, selections, mode = sys.argv[2:]
        try:
            with Path(entries).open() as lines:
                cases = [decode_case(line) for line in lines]
            given = json.loads(Path(selections).read_text()) if mode == 'replay' else None
            json.dump(check_entries(Path(export), cases, int(budget), given, Path(selections), mode != 'select-only'), sys.stdout)
        except InvalidExport as error:
            print(error, file=sys.stderr)
            return os.EX_DATAERR
        return 0
    arguments = parser()
    args = arguments.parse_args()
    if args.replay is not None and (args.input or args.capture is not None or args.capture_only):
        arguments.error('--replay takes neither --input nor --capture nor --capture-only')
    if args.capture_only and args.capture is None:
        arguments.error('--capture-only needs --capture DIR')
    roots = {'repo': SPIKE}
    for item in args.input:
        name, separator, path = item.partition('=')
        if not separator or not Path(path).is_dir():
            print(f'score: --input needs NAME=DIRECTORY, got {item}', file=sys.stderr)
            return 2
        roots[name] = Path(path).resolve()
    try:
        records, summary, identity = score_live(args, roots) if args.replay is None else score_replay(args)
    except (ScoreError, BundleError) as error:
        print(f'score: {error}', file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    if args.capture_only:
        (args.out / 'records.jsonl').unlink(missing_ok=True)
        write_atomically(args.out / 'summary.json', [json.dumps({'run': identity, 'capture': summary}, indent=1, sort_keys=True) + '\n'])
        print(json.dumps(summary, indent=1, sort_keys=True))
        failed = [f'{reason} ({count})' for reason, count in sorted(summary['failure_reasons'].items())
                  if reason.startswith(('compile:', 'export:'))]
        for failure in failed:
            print(f'score: {failure}', file=sys.stderr)
        return int(bool(failed))
    write_atomically(args.out / 'records.jsonl', (
        json.dumps(dataclasses.asdict(record) | {'outcome': record.outcome, 'trusted_instances': record.trusted_instances},
                   sort_keys=True) + '\n' for record in records))
    write_atomically(args.out / 'summary.json', [json.dumps({'run': identity, 'summary': summary}, indent=1, sort_keys=True) + '\n'])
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
