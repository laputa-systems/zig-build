import json
import re
import shutil
import statistics
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from capped_process import run_measured
from structured import read_export

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'checker' / 'parity'))
from facts_digest import facts_digest


OWNERSHIP = Path(__file__).resolve().parents[1]
PROGRAMS = (
    ('build-obj', OWNERSHIP / 'air' / 'regressions' / 'export_pair.zig'),
    ('build-obj', OWNERSHIP / 'air' / 'regressions' / 'export_specializations.zig'),
    ('build-exe', OWNERSHIP / 'fixtures' / 'transfer' / 'double_free_valid.zig'),
)
FLAGS = ('-target', 'x86_64-linux', '-O', 'Debug', '-fno-incremental')
FACTS = ('-fno-llvm',)
# At the default job count the pinned compiler emits different bytes across
# identical runs: self-hosted objects and LLVM-built executables both vary.
# One job reproduces them.
REPRODUCIBLE = (('-fno-llvm', '-j1'), ('-fllvm', '-j1'))
VERDICT = re.compile(rb'ownership: facts ([0-9a-f]{64}) functions ([0-9]+)\n')
HEX = re.compile(r'[0-9a-f]{64}')
COST_RUNS = 3


class Compile:
    def __init__(self, work: Path, name: str, status: int, seconds: float, peak: int, binary: Path | None) -> None:
        self.status, self.seconds, self.peak = status, seconds, peak
        self.stdout = (work / f'{name}.stdout').read_bytes()
        self.stderr = (work / f'{name}.stderr').read_bytes()
        self.binary = binary.read_bytes() if binary is not None and binary.exists() else None

    def quiet(self) -> None:
        if self.status or self.stdout or self.stderr or self.binary is None:
            raise ValueError(f'compilation failed or printed: status {self.status}, stderr {self.stderr[:400]!r}')

    def verdict(self) -> tuple[str, int]:
        match = VERDICT.fullmatch(self.stderr)
        if self.status or self.stdout or match is None or self.binary is None:
            raise ValueError(f'-fownership did not print exactly one verdict: status {self.status}, '
                             f'stdout {self.stdout[:200]!r}, stderr {self.stderr[:400]!r}')
        return match[1].decode(), int(match[2])


def compile_program(zig: Path, mode: str, source: Path, work: Path, cache: Path, name: str, *extra: str,
                    emit: bool = True) -> Compile:
    binary = work / 'bin' / source.stem
    binary.parent.mkdir(exist_ok=True)
    binary.unlink(missing_ok=True)
    argv = [str(zig), mode, *FLAGS, *extra,
            f'-femit-bin={binary}' if emit else '-fno-emit-bin',
            '--cache-dir', str(cache / 'local'), '--global-cache-dir', str(cache / 'global'), str(source)]
    status, seconds, peak = run_measured(argv, work / f'{name}.stdout', work / f'{name}.stderr', work)
    return Compile(work, name, status, seconds, peak, binary if emit else None)


def fresh(cache: Path) -> Path:
    if cache.exists():
        shutil.rmtree(cache)
    return cache


def checker_digest(checker: Path, export: Path) -> str:
    output = subprocess.run([str(checker), str(export)], capture_output=True, check=True).stdout
    match = re.fullmatch(rb'facts ([0-9a-f]{64})\n', output)
    if match is None:
        raise ValueError(f'ownership-facts printed {output!r}')
    return match[1].decode()


def cache_names(cache: Path) -> tuple[bytes, dict[bytes, bytes]]:
    (namespace,) = (cache / 'global').iterdir()
    builtins = {(builtin / 'builtin.zig').read_bytes(): builtin.name.encode() for builtin in (namespace / 'b').iterdir()}
    return namespace.name.encode(), builtins


def records(export: bytes) -> tuple[dict, list[dict]]:
    header, *lines = export.decode().splitlines()
    return json.loads(header), [json.loads(line) for line in lines]


def digest_fields(value: object, path: tuple[str, ...], found: dict[str, set[tuple[str, ...]]]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            digest_fields(item, path + (key,), found)
    elif isinstance(value, list):
        for item in value:
            digest_fields(item, path, found)
    elif isinstance(value, str):
        for digest in HEX.findall(value):
            found.setdefault(digest, set()).add(path)


def emission_difference(with_binary: bytes, without_binary: bytes) -> str:
    header_on, records_on = records(with_binary)
    header_off, records_off = records(without_binary)
    changed = sorted(key for key in header_on.keys() | header_off.keys() if header_on.get(key) != header_off.get(key))
    if changed != ['inputs_sha256']:
        raise ValueError(f'emitting a binary changed header fields {changed}')
    if len(records_on) != len(records_off):
        raise ValueError(f'emitting a binary changed the record count: {len(records_on)} != {len(records_off)}')
    found_on: dict[str, set[tuple[str, ...]]] = {}
    found_off: dict[str, set[tuple[str, ...]]] = {}
    for record in records_on:
        digest_fields(record, (record['kind'],), found_on)
    for record in records_off:
        digest_fields(record, (record['kind'],), found_off)
    moved = found_on.keys() - found_off.keys()
    if len(moved) != len(found_off.keys() - found_on.keys()):
        raise ValueError('emitting a binary changed the number of distinct digests')
    roles = {'id': 'function ids', 'function': 'function ids', 'container': 'parent type digests'}

    def role(path: tuple[str, ...]) -> str:
        return 'trailer stream digests' if path == ('complete', 'sha256') else roles.get(path[-1], '/'.join(path))

    counts: dict[str, int] = {}
    for digest in moved:
        for kind in {role(path) for path in found_on[digest]}:
            counts[kind] = counts.get(kind, 0) + 1
    if not counts.keys() <= {*roles.values(), 'trailer stream digests'}:
        raise ValueError(f'emitting a binary changed digests outside identities: {sorted(counts)}')

    def normalized(items: list[dict], shared: set[str]) -> list[str]:
        return sorted(HEX.sub(lambda match: match[0] if match[0] in shared else 'DERIVED',
                              json.dumps(item, sort_keys=True)) for item in items)

    shared = found_on.keys() & found_off.keys()
    if normalized(records_on, shared) != normalized(records_off, shared):
        raise ValueError('emitting a binary changed records beyond digests derived from inputs_sha256')
    return 'inputs_sha256 and the digests derived from it (' + ', '.join(
        f'{count} {kind}' for kind, count in sorted(counts.items())) + '); records are otherwise equal'


def check_facts(zig: Path, checker: Path, mode: str, source: Path, work: Path) -> tuple[tuple[str, int], list[str]]:
    on = compile_program(zig, mode, source, work, fresh(work / 'cache'), 'on', *FACTS, '-fownership')
    digest, count = on.verdict()
    exported = compile_program(zig, mode, source, work, work / 'cache', 'export', *FACTS, '--ownership-export')
    if exported.status or exported.stderr or exported.binary is None:
        raise ValueError(f'--ownership-export with a binary failed: {exported.stderr[:400]!r}')
    export = work / 'export.jsonl'
    export.write_bytes(exported.stdout)
    functions, export_sha256 = read_export(export)
    python_digest, _ = facts_digest(functions, export_sha256)
    standalone = checker_digest(checker, export)
    if not digest == standalone == python_digest or count != len(functions):
        raise ValueError(f'in-compiler facts {digest} ({count}) differ from ownership-facts {standalone} '
                         f'or facts_digest.py {python_digest} ({len(functions)})')
    report = [f'(a) facts {digest} functions {count}: -fownership = ownership-facts = facts_digest.py']

    no_bin = compile_program(zig, mode, source, work, work / 'cache', 'no-bin', *FACTS, '--ownership-export',
                             emit=False)
    if no_bin.status or no_bin.stderr:
        raise ValueError(no_bin.stderr.decode(errors='replace'))
    no_bin_export = work / 'no-bin.jsonl'
    no_bin_export.write_bytes(no_bin.stdout)
    report.append(f'(a) -fno-emit-bin export facts {checker_digest(checker, no_bin_export)} differs from the '
                  f'emit-bin export in {emission_difference(exported.stdout, no_bin.stdout)}')

    for name, extra in (('j1', ('-j1',)), ('default-jobs', ())):
        repeat = compile_program(zig, mode, source, work, fresh(work / f'cache-{name}'), name, *FACTS, '-fownership',
                                 *extra)
        if repeat.verdict() != (digest, count):
            raise ValueError(f'{name} in fresh cache directories changed the verdict')
    report.append('(c) verdict identical with -j1 and default jobs, each in new fresh cache directories')
    return (digest, count), report


def check_binaries(zig: Path, before: Path, mode: str, source: Path, work: Path, facts: tuple[str, int]) -> list[str]:
    report = []
    for config in REPRODUCIBLE:
        label = ' '.join(config)
        off = compile_program(zig, mode, source, work, fresh(work / 'cache'), 'off', *config)
        off.quiet()
        on = compile_program(zig, mode, source, work, fresh(work / 'cache'), 'on', *config, '-fownership')
        verdict = on.verdict()
        if config == REPRODUCIBLE[0] and verdict != facts:
            raise ValueError(f'{label}: verdict {verdict} differs from {facts}')
        if on.binary != off.binary:
            raise ValueError(f'{label}, fresh caches: -fownership changed the binary')
        for name, extra in (('warm-on', ('-fownership',)), ('warm-off', ()), ('warm-on-again', ('-fownership',))):
            warm = compile_program(zig, mode, source, work, work / 'cache', name, *config, *extra)
            if warm.binary != off.binary:
                raise ValueError(f'{label}, warm caches: {name} changed the binary')
            if extra and warm.verdict() != verdict:
                raise ValueError(f'{label}, warm caches: {name} changed the verdict')
            if not extra:
                warm.quiet()
        report.append(f'(b) {label}: {len(off.binary)}-byte binary identical with -fownership and without, '
                      f'fresh and warm caches; verdict facts {verdict[0]} functions {verdict[1]}')

        library = ('--zig-lib-dir', str(zig.parent.parent / 'lib' / 'zig'))
        old = compile_program(before, mode, source, work, fresh(work / 'cache'), 'before', *config, *library)
        old.quiet()
        old_names = cache_names(work / 'cache')
        new = compile_program(zig, mode, source, work, fresh(work / 'cache'), 'after', *config, *library)
        new.quiet()
        new_names = cache_names(work / 'cache')
        if old_names[1].keys() != new_names[1].keys():
            raise ValueError(f'{label}: the previous compiler generated different builtin modules')
        renamed = old.binary.replace(old_names[0], new_names[0])
        for contents, old_name in old_names[1].items():
            renamed = renamed.replace(old_name, new_names[1][contents])
        if renamed != new.binary:
            raise ValueError(f'{label}: flag-off binary differs from the previous compiler\'s beyond cache names')
        old_strip = compile_program(before, mode, source, work, fresh(work / 'cache'), 'before-strip', *config, '-fstrip')
        new_strip = compile_program(zig, mode, source, work, fresh(work / 'cache'), 'after-strip', *config, '-fstrip')
        old_strip.quiet()
        new_strip.quiet()
        if old_strip.binary != new_strip.binary:
            raise ValueError(f'{label}: stripped flag-off binary differs from the previous compiler\'s')
        report.append(f'(e) {label}: flag off prints nothing, like the previous compiler; stripped binaries '
                      f'byte-identical; debug-info binaries identical once the compiler-specific cache namespace and '
                      f'builtin directory names are renamed (both compilers given the same --zig-lib-dir)')
    return report


def check_cost(zig: Path, mode: str, source: Path, work: Path) -> str:
    costs: dict[str, list[tuple[float, int]]] = {'off': [], 'on': []}
    for _ in range(COST_RUNS):
        for state, extra in (('off', ()), ('on', ('-fownership',))):
            run = compile_program(zig, mode, source, work, fresh(work / 'cache-cost'), f'cost-{state}', *FACTS, *extra)
            if run.status:
                raise ValueError(run.stderr.decode(errors='replace'))
            costs[state].append((run.seconds, run.peak))
    summary = ', '.join(
        f'{state} {statistics.median(seconds for seconds, _ in runs):.2f} s '
        f'{max(peak for _, peak in runs) / 2**20:.0f} MiB'
        for state, runs in costs.items())
    return f'cost, -fno-llvm, fresh caches, median wall and max peak RSS of {COST_RUNS} runs: {summary}'


def check_failure(zig: Path, work: Path) -> str:
    source = work / 'fail.zig'
    source.write_text('pub fn main() void {\n    @compileError("expected failure");\n}\n')
    on = compile_program(zig, 'build-exe', source, work, fresh(work / 'cache'), 'fail-on', *FACTS, '-fownership')
    off = compile_program(zig, 'build-exe', source, work, fresh(work / 'cache'), 'fail-off', *FACTS)
    if on.status == 0 or b'expected failure' not in on.stderr or re.search(rb'^ownership: ', on.stderr, re.MULTILINE) \
            or on.stdout:
        raise ValueError(f'failed compilation printed a verdict or succeeded: {on.stderr[:400]!r}')
    if (on.status, on.stdout, on.stderr) != (off.status, off.stdout, off.stderr):
        raise ValueError('-fownership changed the status or output of a failed compilation')
    return f'(d) compile error: exit {on.status}, no ownership line; status, stdout and stderr equal to the flag-off run'


def main(zig: Path, before: Path, checker: Path) -> None:
    scratch = Path('.work/tmp').resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch, prefix='ownership-flag-') as directory:
        work = Path(directory)
        for mode, source in PROGRAMS:
            case = work / source.stem
            case.mkdir()
            facts, report = check_facts(zig, checker, mode, source, case)
            report += check_binaries(zig, before, mode, source, case, facts)
            report.append(check_cost(zig, mode, source, case))
            for line in report:
                print(f'{source.name} ({mode}): {line}', flush=True)
        print(check_failure(zig, work))


if __name__ == '__main__':
    main(*(Path(argument).resolve(strict=True) for argument in sys.argv[1:4]))
