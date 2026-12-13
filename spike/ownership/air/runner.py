import collections
from collections.abc import Callable
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __package__:
    from .checker import Checker, CheckResult, Location
    from .contracts import contract_set_digest
    from .parser import Function, parse_dump
    from .structured import read_export
else:
    from checker import Checker, CheckResult, Location
    from contracts import contract_set_digest
    from parser import Function, parse_dump
    from structured import read_export

ROOT = Path(__file__).resolve().parents[3]
SPIKE = ROOT / 'spike/ownership'
SCRATCH = ROOT / '.work/tmp/airzig/fixture-run'
ZIG = Path(os.environ.get('OWNERSHIP_ZIG', str(ROOT / '.work/tmp/airzig/out/bin/zig')))
ALTERNATIVES = int(os.environ.get('OWNERSHIP_ALTERNATIVES', '4'))


def header(path: Path) -> dict[str, str]:
    return dict(line[3:].split(': ', 1) for line in path.read_text().splitlines()[:4])


def fixture_dump(path: Path) -> tuple[Path, Path]:
    name = path.parent.name + '-' + path.stem
    scratch = SCRATCH / name
    scratch.mkdir(parents=True, exist_ok=True)
    output = scratch / 'dump.txt'
    env = dict(os.environ, TMPDIR=str(ROOT / '.work/tmp'), BUILDLIB_CACHE=str(ROOT / '.work/tmp/buildlib-cache'), ZIG_GLOBAL_CACHE_DIR=str(SCRATCH / 'global'))
    command = [str(ZIG), 'build-obj', '-target', 'x86_64-linux', '-O', 'Debug', '-fno-llvm', '--verbose-air', '-fno-emit-bin', '--cache-dir', str(scratch / 'cache'), str(path)]
    with output.open('wb') as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, env=env, cwd=ROOT)
    if result.returncode:
        raise RuntimeError(f"AIR dump failed for {path.relative_to(ROOT)}: exit {result.returncode}; see {output}")
    return path, output


def verdict(results: list[CheckResult]) -> str:
    if any(x['verdict'] == 'rejected' for x in results):
        return 'rejected'
    if any(x['verdict'] == 'unproven' for x in results) or not results:
        return 'unproven'
    return 'accepted'


def format_location(location: Location) -> str:
    prefix = f'{location[2]}:' if len(location) >= 3 else ''
    span = f'-{location[4]}:{location[5]}' if len(location) == 6 else ''
    context = f' [{location[3]}]' if len(location) >= 4 and location[3] else ''
    return f'{prefix}{location[0]}:{location[1]}{span}{context}'


def describe(results: list[CheckResult]) -> tuple[str, str]:
    reasons = sorted({f'{rule}(borrow={format_location(borrow)},invalidated={format_location(invalidated)},use={format_location(use)})'
                      for result in results for rule, borrow, invalidated, use in result['violations']} |
                     {reason for result in results for reason in result['unproven']})
    contracts = sorted({name for result in results for name in result['contracts']})
    return ', '.join(reasons) or '-', ', '.join(contracts) or '-'


def analyze_fixture(item: tuple[Path, Path]) -> tuple[Path, list[list[CheckResult]]]:
    path, dump = item
    source = path.read_text()
    functions = parse_dump(dump)
    names = sorted(name for name in functions if name.startswith(path.stem + '.'))
    outputs = []
    for strict in (True, False):
        checker = Checker(functions, [path.stem + '.'], lambda _name: source, strict, alternatives=ALTERNATIVES)
        results = [checker.check(name) for name in names if len(functions[name]) == 1]
        if len(results) != len(names):
            results.append({'function': path.stem, 'verdict': 'unproven', 'violations': [], 'unproven': ['unresolved-callee'], 'contracts': [], 'contract_instances': [], 'missing': [], 'unresolved': [], 'requirements': [], 'discharged': [], 'alternatives': 0, 'merges': [], 'visits': 0, 'iterations': 0})
        outputs.append(results)
    return path, outputs


def fixture_tables(items: list[tuple[Path, Path]]) -> list[tuple[str, str | None, str]]:
    analyzed = [analyze_fixture(item) for item in items]
    rows = []
    for index, strict in enumerate((True, False)):
        print('mode: ' + ('strict' if strict else 'default'))
        print('fixture | expected | checker | agreement | reason | trusted contracts used')
        print('--- | --- | --- | --- | --- | ---')
        agreements = 0
        for path, modes in analyzed:
            expected = header(path)['expect']
            if not strict and path.parent.name == 'disjoint' and path.stem == 'overlap_invalid':
                expected = 'accepted'
            results = modes[index]
            observed = verdict(results)
            agrees = observed == expected
            agreements += agrees
            reason, contracts = describe(results)
            print(f'{path.parent.name}/{path.stem} | {expected} | {observed} | {"yes" if agrees else "no"} | {reason} | {contracts}')
            rows.append((('strict ' if strict else 'default ') + f'{path.parent.name}/{path.stem}', expected, observed))
        print(f'agreement: {agreements}/{len(analyzed)}')
        print()
    return rows


def gate_failures(rows: list[tuple[str, str | None, str]]) -> list[str]:
    if not rows:
        return ['empty selection']
    failures = []
    for name, expected, observed in rows:
        if expected is None and observed != 'accepted':
            failures.append(f'{name}: {observed}')
        elif expected is not None and observed != expected:
            failures.append(f'{name}: expected {expected}, observed {observed}')
    return failures


def report_gate(rows: list[tuple[str, str | None, str]]) -> int:
    failures = gate_failures(rows)
    for failure in failures:
        print('check failed: ' + failure, file=sys.stderr)
    return 1 if failures else 0


def fixtures(check: bool) -> int:
    paths = sorted((SPIKE / 'fixtures').glob('*/*.zig'))
    if len(paths) != 48:
        raise ValueError(f'expected 48 fixtures, found {len(paths)}')
    if not ZIG.is_file():
        raise ValueError(f'prototype compiler is missing: {ZIG}')
    SCRATCH.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        items = list(pool.map(fixture_dump, paths))
    rows = fixture_tables(items)
    return report_gate(rows) if check else 0


BPOZ_REVISION = '391776fbe460fc7d252ddd8ed22fec0d6f8a3aaa'


def client_modules(client: Path, bpoz: Path) -> dict[str, Path]:
    return {name: bpoz / 'libs' / name / 'src' / 'root.zig'
            for name in ('sqlite', 'stdx') if f'@import("{name}")' in client.read_text()}


def client_dump(client: Path, modules: dict[str, Path]) -> Path:
    scratch = ROOT / '.work/tmp/airzig/bpoz-run' / client.stem
    scratch.mkdir(parents=True, exist_ok=True)
    output = scratch / 'dump.txt'
    env = dict(os.environ, TMPDIR=str(ROOT / '.work/tmp'), ZIG_GLOBAL_CACHE_DIR=str(scratch.parent / 'global'))
    command = [str(ZIG), 'build-exe', '-target', 'x86_64-linux', '-O', 'Debug', '-fno-llvm', '--verbose-air', '-fno-emit-bin',
               '--cache-dir', str(scratch / 'cache')]
    for module in modules:
        command.extend(('--dep', module))
    command.append('-Mroot=' + str(client))
    command.extend(f'-M{name}={path}' for name, path in modules.items())
    with output.open('wb') as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, env=env, cwd=ROOT)
    if result.returncode:
        raise RuntimeError(f'AIR dump failed for {client.relative_to(ROOT)}: exit {result.returncode}; see {output}')
    return output


def analyze_client(client: Path, dump: Path, modules: dict[str, Path], *, alternatives: int = ALTERNATIVES,
                   visit_budget: int = 2_000_000) -> CheckResult:
    sources = {client.stem: client.read_text()}
    if 'stdx' in modules:
        stdx = modules['stdx'].parent
        for path in stdx.rglob('*.zig'):
            sources['.'.join(path.relative_to(stdx).with_suffix('').parts)] = path.read_text()

    def source_for(name: str) -> str:
        matches = [key for key in sources if name.startswith(key + '.')]
        return sources[max(matches, key=len)] if matches else ''

    checker = Checker(parse_dump(dump), [key + '.' for key in sources], source_for, False, visit_budget, alternatives, sqlite='sqlite' in modules)
    return checker.check(client.stem + '.main')


def validate_bpoz_checkout(bpoz: Path):
    revision = subprocess.run(['git', '-C', str(bpoz), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    if revision != BPOZ_REVISION:
        raise ValueError(f'big-pile-of-zig is at {revision}, expected {BPOZ_REVISION}')
    dirty = subprocess.run(['git', '-C', str(bpoz), 'status', '--porcelain', '--untracked-files=all', '--',
                            'libs/sqlite/src', 'libs/stdx/src'], capture_output=True, text=True, check=True).stdout
    if dirty:
        raise ValueError('big-pile-of-zig SQLite or stdx sources differ from the pinned revision')


def clients(bpoz: Path, check: bool) -> int:
    validate_bpoz_checkout(bpoz)
    paths = sorted((SPIKE / 'bpoz').glob('*.zig'))
    if not ZIG.is_file():
        raise ValueError(f'prototype compiler is missing: {ZIG}')
    rows = []
    print('client | expected | checker | agreement | reason | trusted contracts used')
    print('--- | --- | --- | --- | --- | ---')
    for path in paths:
        modules = client_modules(path, bpoz)
        result = analyze_client(path, client_dump(path, modules), modules)
        expected = header(path)['expect']
        reason, contracts = describe([result])
        print(f"{path.stem} | {expected} | {result['verdict']} | {'yes' if result['verdict'] == expected else 'no'} | {reason} | {contracts}")
        rows.append((path.stem, expected, result['verdict']))
    print(f'agreement: {sum(observed == expected for _, expected, observed in rows)}/{len(rows)}')
    return report_gate(rows) if check else 0


def replay_intern(bpoz: Path) -> int:
    validate_bpoz_checkout(bpoz)
    bundle = SPIKE / 'air/replay'
    manifest = json.loads((bundle / 'manifest.json').read_text())
    if manifest['schema'] != 1 or manifest['bpoz_revision'] != BPOZ_REVISION or not manifest['cases']:
        raise ValueError('incompatible intern replay manifest')
    for relative, digest in manifest['inputs'].items():
        with (ROOT / relative).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                raise ValueError(f'intern replay input differs from the manifest: {relative}')
    failures = []
    for case in manifest['cases']:
        client = ROOT / case['client']
        result = analyze_client(client, bundle / case['dump'], client_modules(client, bpoz),
                                alternatives=manifest['alternatives'], visit_budget=manifest['visit_budget'])
        reason, _ = describe([result])
        label = result['function']
        print(f"{label} | {result['verdict']} | {reason}")
        if json.dumps(result, sort_keys=True) != json.dumps(case['record'], sort_keys=True):
            failures.append(f'{label}: record differs from the manifest')
    for failure in failures:
        print('replay failed: ' + failure, file=sys.stderr)
    return 1 if failures else 0


def source_graph(root: Path, module_dir: Path) -> dict[Path, str]:
    pending = [root]
    known = {}
    while pending:
        path = pending.pop()
        if path in known or not path.is_file():
            continue
        text = path.read_text()
        known[path] = text
        for relative in re.findall(r'@import\("([^"\n]+\.zig)"\)', text):
            candidate = (path.parent / relative).resolve()
            if candidate.is_relative_to(module_dir):
                pending.append(candidate)
    return known


def module_functions(functions: dict[str, list[Function]], root: Path, module_dir: Path) -> tuple[list[str], Callable[[str], str], list[str]]:
    sources = source_graph(root, module_dir)
    prefixes = {}
    for path, source in sources.items():
        prefix = '.'.join(path.relative_to(module_dir).with_suffix('').parts)
        if path == root:
            prefix = path.stem
        prefixes[prefix] = source
    def source_for(name: str) -> str:
        matches = [key for key in prefixes if name.startswith(key + '.')]
        return prefixes[max(matches, key=len)] if matches else ''
    names = [name for name in functions if source_for(name)]
    return sorted(names), source_for, [p + '.' for p in prefixes]


def module(dump: Path, root: Path, module_dir: Path, strict: bool, visit_budget: int, check: bool, records: Path | None, alternatives: int) -> int:
    functions = parse_dump(dump)
    names, source_for, prefixes = module_functions(functions, root, module_dir)
    results = []
    for index, name in enumerate(names, 1):
        if os.environ.get('AIR_PROGRESS'):
            print(f'checking {index}/{len(names)} {name}', file=sys.stderr, flush=True)
        if len(functions[name]) != 1:
            results.append({'function': name, 'verdict': 'unproven', 'violations': [], 'unproven': ['unresolved-callee'], 'contracts': [], 'contract_instances': [], 'missing': [], 'unresolved': [], 'requirements': [], 'discharged': [], 'alternatives': 0, 'merges': [], 'visits': 0, 'iterations': 0})
            continue
        checker = Checker(functions, prefixes, source_for, strict, visit_budget, alternatives)
        results.append(checker.check(name))
    if records is not None:
        with records.open('w', encoding='utf-8') as stream:
            for result in results:
                stream.write(json.dumps(result, sort_keys=True) + '\n')
    counts = collections.Counter(result['verdict'] for result in results)
    conditional = sum(1 for result in results if result['verdict'] == 'accepted' and result['requirements'])
    reasons = collections.Counter(reason for result in results if result['verdict'] == 'unproven' for reason in result['unproven'])
    contracts = sorted({name for result in results for name in result['contracts']})
    missing = sorted({name for result in results for name in result.get('missing', [])})
    unresolved = {site for result in results for site in result.get('unresolved', [])}
    print(f'root: {root}')
    print(f'instances: {len(results)}')
    print(f'instruction visit budget per root including callees: {visit_budget}')
    print(f'alternative bound per join: {alternatives}')
    print('verdicts: ' + ', '.join(f'{kind}={counts[kind]}' for kind in ('accepted', 'rejected', 'unproven')))
    print(f'maximum alternatives: {max(result["alternatives"] for result in results)}')
    print(f'forced merges: {sum(bool(result["merges"]) for result in results)}')
    print(f'accepted under parameter requirements: {conditional}')
    print('unproven reasons (overlapping): ' + (', '.join(f'{key}={reasons[key]}' for key in sorted(reasons)) or '-'))
    print(f'distinct contracts: {len(contracts)}')
    print('contracts: ' + (', '.join(contracts) or '-'))
    print(f'distinct missing-effect callees: {len(missing)}')
    print('missing-effect callees: ' + (', '.join(missing) or '-'))
    print(f'distinct unresolved call sites: {len(unresolved)}')
    for result in results:
        if result['verdict'] == 'rejected':
            for rule, borrow, invalidated, use in result['violations']:
                print(f"rejected: {result['function']} {rule} borrow={borrow[0]}:{borrow[1]} invalidated={invalidated[0]}:{invalidated[1]} use={use[0]}:{use[1]}")
    return report_gate([(result['function'], None, result['verdict']) for result in results]) if check else 0


def structured(export: Path, roots: list[str], *, strict: bool, alternatives: int, visit_budget: int) -> int:
    if not roots or alternatives < 1 or visit_budget < 1:
        raise ValueError('structured checking requires selected roots and positive budgets')
    functions, export_digest = read_export(export)
    selected = []
    for root in roots:
        matches = [name for name, entries in functions.items() if name == root or entries[0].declaration == root]
        if len(matches) != 1:
            raise ValueError(f'expected one structured root for {root}, got {len(matches)}')
        selected.append(matches[0])
    if len(set(selected)) != len(selected):
        raise ValueError('duplicate structured root')
    implementation = hashlib.sha256()
    for filename in ('checker.py', 'contracts.py', 'container_bindings.py', 'liveness.py', 'ordered_effects.py', 'parametric_summary.py', 'table_dispatch.py', 'parser.py', 'runner.py', 'structured.py'):
        source = Path(__file__).with_name(filename).read_bytes()
        implementation.update(filename.encode() + b'\0' + hashlib.sha256(source).digest())
    print(json.dumps({
        'export_sha256': export_digest,
        'exported_instance_count': len(functions),
        'checker_sha256': implementation.hexdigest(),
        'contracts_sha256': contract_set_digest(),
        'mode': 'strict' if strict else 'default',
        'alternative_bound': alternatives,
        'visit_budget': visit_budget,
        'roots': selected,
        'records': [Checker(functions, [], lambda _: '', strict, visit_budget, alternatives).check(root)
                    for root in selected],
    }, sort_keys=True))
    return 0


def main() -> int:
    if sys.argv[1:] in (['fixtures'], ['fixtures', '--check']):
        return fixtures('--check' in sys.argv[2:])
    if len(sys.argv) in (3, 4) and sys.argv[1] == 'clients' and sys.argv[3:] in ([], ['--check']):
        return clients(Path(sys.argv[2]).resolve(), '--check' in sys.argv[3:])
    if len(sys.argv) == 3 and sys.argv[1] == 'replay-intern':
        return replay_intern(Path(sys.argv[2]).resolve())
    if len(sys.argv) >= 4 and sys.argv[1] == 'structured':
        options = sys.argv[3:]
        strict = '--strict' in options
        roots = [option for option in options if not option.startswith('--')]
        if any(option.startswith('--') and option != '--strict' for option in options):
            raise ValueError('invalid structured option')
        return structured(Path(sys.argv[2]), roots, strict=strict, alternatives=ALTERNATIVES, visit_budget=2_000_000)
    if len(sys.argv) >= 5 and sys.argv[1] == 'module':
        options = sys.argv[5:]
        strict = '--strict' in options
        check = '--check' in options
        budgets = [option for option in options if option.startswith('--visit-budget=')]
        outputs = [option for option in options if option.startswith('--records=')]
        bounds = [option for option in options if option.startswith('--alternatives=')]
        if len(budgets) > 1 or len(outputs) > 1 or len(bounds) > 1 or any(option not in ('--strict', '--check') and option not in budgets + outputs + bounds for option in options):
            raise ValueError('invalid module options')
        budget = int(budgets[0].split('=', 1)[1]) if budgets else 2000000
        if budget < 1:
            raise ValueError('visit budget must be positive')
        alternatives = int(bounds[0].split('=', 1)[1]) if bounds else ALTERNATIVES
        if alternatives < 1:
            raise ValueError('alternative bound must be positive')
        records = Path(outputs[0].split('=', 1)[1]) if outputs else None
        return module(Path(sys.argv[2]), Path(sys.argv[3]).resolve(), Path(sys.argv[4]).resolve(), strict, budget, check, records, alternatives)
    raise ValueError('usage: runner.py fixtures [--check] | clients BPOZ_CHECKOUT [--check] | replay-intern BPOZ_CHECKOUT | structured FACTS ROOT [...] [--strict] | module DUMP ROOT MODULE_DIR [--strict] [--check] [--visit-budget=N] [--alternatives=N] [--records=PATH]')

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('air: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
