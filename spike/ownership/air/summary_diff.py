import argparse
import collections
import dataclasses
import hashlib
import json
import sys
import tempfile
import threading
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

AIR = Path(__file__).resolve().parent
SCORE = AIR.parent / 'score'
sys.path.insert(0, str(SCORE))
from capped_process import MemoryLimitExceeded, run_measured
from export_bundle import MANIFEST, BundleError, export_name, restore_export
import structured_corpus
import score
from process import check_interrupted, run_cli


CONFIGURATIONS: dict[str, dict[str, str]] = {
    'off': {'summaries': 'off'},
    'patterns': {'summaries': 'patterns'},
    'general': {'summaries': 'general'},
}
OBSERVED = ('verdict', 'violations', 'unproven', 'unresolved', 'requirements', 'missing', 'contracts',
            'contract_instances', 'trusted_only_instances', 'reached_instances', 'returned', 'failed')
DECIDED = frozenset({'accepted', 'rejected'})
FAILING = frozenset({'b', 'c'})
CLASSES = {
    'a': 'reference ended only on budget:*, candidate decided',
    'b': 'candidate accepts where the reference did not (potential unsoundness)',
    'c': 'candidate rejects where the reference accepted, or rejection rule/spans differ',
    'd': 'other observed fields differ',
}
CONFIRM_FACTOR = 10
MODES = ((False, 'default'), (True, 'strict'))


@dataclasses.dataclass(frozen=True)
class Export:
    label: str
    digest: str
    stored: Path
    compressed: bool
    roots: tuple[str, ...] | None
    source: Path | None
    client: bool
    corpus: dict | None


@dataclasses.dataclass(frozen=True)
class Bundle:
    kind: str
    budget: int
    exports: list[Export]
    identity: dict


def structured_bundle(bundle: Path, manifest: dict) -> Bundle:
    kind = manifest['corpus']
    if kind not in ('fixtures', 'clients'):
        raise BundleError(f'{bundle}: unknown structured corpus {kind!r}')
    manifest, manifest_digest = structured_corpus.load_manifest(bundle, kind)
    inventory_paths, inventory_root, reviewed_inventory = structured_corpus.corpus_cases(kind)
    inventory = structured_corpus.fixture_inventory(inventory_paths, inventory_root)
    if inventory != manifest['source_inventory_sha256']:
        raise BundleError(f'{bundle}: {kind} sources changed since capture')
    print_safe = inventory == reviewed_inventory
    exports = []
    for entry in sorted(manifest['exports'], key=lambda entry: (entry['case'], entry['strip'])):
        source = inventory_root / (entry['case'] + '.zig')
        if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != entry['source_sha256']:
            raise BundleError(f'{bundle}: {entry["case"]} source changed since capture')
        compressed = bundle / export_name(entry['export_sha256'])
        if not compressed.is_file():
            raise BundleError(f'{bundle}: missing export for {entry["case"]} strip={entry["strip"]}: {compressed.name}')
        capability = structured_corpus.corpus_capability(entry['export_sha256'], kind, entry['case'], entry['modules'], print_safe)
        exports.append(Export(f'{entry["case"]} strip={entry["strip"]}', entry['export_sha256'], compressed, True, None,
                              source, kind == 'clients', None if capability is None else dataclasses.asdict(capability)))
    return Bundle(f'structured-{kind}', structured_corpus.BUDGET, exports,
                  {'bundle': str(bundle), 'format': f'structured-{kind}', 'capture_manifest_sha256': manifest_digest,
                   'compiler_sha256': manifest['compiler_sha256']})


def score_bundle(bundle: Path) -> Bundle:
    manifest, manifest_digest, _ = score.load_capture(bundle)
    exports = []
    for number, build in enumerate(manifest['builds']):
        cases = ','.join(f'{case["corpus"]}/{case["id"]}' for case in build['cases'])
        outcomes = [('module', build['module'])]
        outcomes.extend((f'package test {index}', test) for index, test in enumerate((build['package'] or {'tests': []})['tests']))
        for part, outcome in outcomes:
            if outcome['reason'] is not None:
                continue
            roots = sorted({root for selection in outcome['selections'].values() if selection is not None for root in selection['roots']})
            if not roots:
                continue
            compressed = bundle / export_name(outcome['export_sha256'])
            if not compressed.is_file():
                raise BundleError(f'{bundle}: build {number}: missing export {compressed.name}')
            exports.append(Export(f'build {number} {part} [{cases}]', outcome['export_sha256'], compressed, True,
                                  tuple(roots), None, False, None))
    return Bundle('score', score.VISIT_BUDGET, exports,
                  {'bundle': str(bundle), 'format': 'score', 'capture_manifest_sha256': manifest_digest,
                   'compiler_sha256': manifest['compiler_sha256']})


def load_bundle(bundle: Path) -> Bundle:
    bundle = bundle.resolve(strict=True)
    path = bundle / MANIFEST
    if not path.is_file():
        raise BundleError(f'{bundle}: no {MANIFEST}; the capture is missing or incomplete')
    try:
        manifest = json.loads(path.read_bytes())
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BundleError(f'{path}: malformed manifest: {error}') from error
    if isinstance(manifest, dict) and 'corpus' in manifest:
        return structured_bundle(bundle, manifest)
    if isinstance(manifest, dict) and 'builds' in manifest:
        return score_bundle(bundle)
    raise BundleError(f'{path}: neither a structured_corpus.py nor a score.py capture manifest')


def export_bundle(export: Path, roots: Sequence[str], source: Path | None) -> Bundle:
    export = export.resolve(strict=True)
    with export.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return Bundle('export', structured_corpus.BUDGET,
                  [Export(export.name, digest, export, False, tuple(roots) if roots else None,
                          None if source is None else source.resolve(strict=True), False, None)],
                  {'bundle': str(export), 'format': 'export', 'export_sha256': digest})


class Restored:
    def __init__(self, exports: Iterable[Export], requests: Sequence[dict], scratch: Path) -> None:
        self.exports = {export.digest: export for export in exports}
        self.paths = {digest: scratch / f'{digest}.jsonl' if export.compressed else export.stored
                      for digest, export in self.exports.items()}
        self.pending = collections.Counter(request['digest'] for request in requests)
        self.locks = {digest: threading.Lock() for digest in self.pending}
        self.ready: set[str] = set()

    def acquire(self, digest: str) -> Path:
        export = self.exports[digest]
        with self.locks[digest]:
            if export.compressed and digest not in self.ready:
                restore_export(export.stored, self.paths[digest], digest, export.label, check_interrupted)
                self.ready.add(digest)
        return self.paths[digest]

    def release(self, digest: str) -> None:
        with self.locks[digest]:
            self.pending[digest] -= 1
            if not self.pending[digest] and self.exports[digest].compressed:
                self.paths[digest].unlink(missing_ok=True)
                self.ready.discard(digest)


def worker_request(export: Export, strict: bool, budget: int, alternatives: int, configuration: str,
                   roots: Sequence[str] | None = None) -> dict:
    if configuration not in CONFIGURATIONS:
        raise ValueError(f'unknown configuration {configuration!r}; expected one of {", ".join(CONFIGURATIONS)}')
    selected = roots if roots is not None else export.roots
    return {'digest': export.digest, 'strict': strict, 'budget': budget, 'alternatives': alternatives,
            'configuration': configuration, 'corpus': export.corpus,
            'roots': None if selected is None else list(selected),
            'source': None if export.source is None else str(export.source), 'client': export.client}


def run_worker(script: Path, export: Path, request: dict, work: Path) -> list[dict] | str:
    work.mkdir(parents=True)
    output, errors = work / 'out.jsonl', work / 'err'
    try:
        status, _, _ = run_measured([sys.executable, '-B', str(script), '--worker', str(export), json.dumps(request)],
                                    output, errors, work, check_interrupted=check_interrupted)
    except MemoryLimitExceeded:
        return 'checker:memory-limit'
    if status:
        raise RuntimeError(f'{script.name} worker exit {status} on {export}: {errors.read_text(errors="replace")[-2000:]}')
    return [json.loads(line) for line in output.read_text().splitlines()]


def run_requests(script: Path, exports: Iterable[Export], requests: Sequence[dict], scratch: Path, jobs: int) -> list[list[dict] | str]:
    scratch.mkdir()
    restored = Restored(exports, requests, scratch)

    def run_one(request: dict, work: Path) -> list[dict] | str:
        try:
            return run_worker(script, restored.acquire(request['digest']), request, work)
        finally:
            restored.release(request['digest'])

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(run_one, request, scratch / f'job-{index}') for index, request in enumerate(requests)]
        try:
            return [future.result() for future in futures]
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise


def worker_setup(export: Path, request: dict):
    from checker import Checker, CorpusCapability
    from structured import read_export

    functions, digest = read_export(export)
    if digest != request['digest']:
        raise ValueError(f'{export}: export digest {digest} differs from the requested {request["digest"]}')
    if request['roots'] is not None:
        roots = request['roots']
    elif request['source'] is not None:
        roots = structured_corpus.select_roots(functions, Path(request['source']), request['client'])
    else:
        raise ValueError('a worker request needs roots or a source to select them from')
    corpus = None if request['corpus'] is None else CorpusCapability(**request['corpus'])

    def build(checker: type = Checker) -> object:
        return checker(functions, [], lambda _: '', request['strict'], request['budget'], request['alternatives'],
                       corpus=corpus, **CONFIGURATIONS[request['configuration']])
    return functions, roots, build


def instance_name(functions: Mapping, identity: str) -> str:
    function = functions[identity][0]
    if function.binding is not None:
        return function.binding.qualified_name
    return function.declaration or identity


def observe_worker(export: Path, request: dict) -> None:
    from checker import Checker, canonical
    from summary_infer import Inferred

    class Observer(Checker):
        def function(self, fn, state, args, frame):
            normal, errors = super().function(fn, state, args, frame)
            if frame == fn.name:
                self.returned = sorted((canonical(value) for _, value in normal), key=repr)
                self.failed = sorted((canonical(error.result) for error in errors), key=repr)
            return normal, errors

    functions, roots, build = worker_setup(export, request)
    for root in roots:
        checker = build(Observer)
        checker.returned, checker.failed = [], []
        report = checker.check(root)
        observed = {key: report.get(key) for key in OBSERVED if key not in ('returned', 'failed')}
        observed.update(returned=checker.returned, failed=checker.failed)
        if checker.engine is None:
            summarized = sorted(identity for identity, summary in checker.summaries.items() if summary is not None)
            calls = {}
        else:
            summarized = sorted(identity for identity, entry in checker.engine.memo.entries.items() if isinstance(entry, Inferred))
            calls = dict(checker.engine.counts)
        print(json.dumps({'root': root, 'name': instance_name(functions, root), 'visits': report['visits'],
                          'summarized': summarized, 'calls': calls, 'observed': observed}, default=dataclasses.asdict,
                         sort_keys=True), flush=True)


def budget_only(observed: Mapping) -> bool:
    return observed['verdict'] == 'unproven' and bool(observed['unproven']) and all(
        reason.startswith('budget:') for reason in observed['unproven'])


def classify(reference: Mapping, candidate: Mapping) -> tuple[str | None, list[str]]:
    fields = [key for key in OBSERVED if reference[key] != candidate[key]]
    if not fields:
        return None, []
    if budget_only(reference) and candidate['verdict'] in DECIDED:
        return 'a', fields
    if candidate['verdict'] == 'accepted' and reference['verdict'] != 'accepted':
        return 'b', fields
    if reference['violations'] != candidate['violations'] and 'rejected' in (reference['verdict'], candidate['verdict']):
        return 'c', fields
    return 'd', fields


def outline(observed: Mapping) -> dict:
    return {'verdict': observed['verdict'], 'unproven': observed['unproven'], 'violations': observed['violations']}


def compare(reference: Mapping, candidate: Mapping) -> list[dict]:
    rows = []
    for (label, root, mode), expected in sorted(reference.items()):
        actual = candidate[label, root, mode]
        if isinstance(expected, str) or isinstance(actual, str):
            rows.append({'export': label, 'root': root, 'mode': mode, 'class': 'incomplete', 'fields': [],
                         'reference': expected if isinstance(expected, str) else outline(expected['observed']),
                         'candidate': actual if isinstance(actual, str) else outline(actual['observed'])})
            continue
        kind, fields = classify(expected['observed'], actual['observed'])
        if kind is None:
            continue
        rows.append({'export': label, 'root': root, 'name': expected['name'], 'mode': mode, 'class': kind, 'fields': fields,
                     'reference': outline(expected['observed']) | {'visits': expected['visits']},
                     'candidate': outline(actual['observed']) | {'visits': actual['visits']}})
    return rows


def collect(jobs: Sequence[tuple[Export, dict]], results: Sequence[list[dict] | str]) -> dict:
    rows = {}
    for (export, request), result in zip(jobs, results, strict=True):
        mode = 'strict' if request['strict'] else 'default'
        if isinstance(result, str):
            for root in request['roots'] or ['-']:
                rows[export.label, root, mode] = result
        else:
            for line in result:
                rows[export.label, line['root'], mode] = line
    return rows


def diff(bundle: Bundle, reference: str, candidate: str, budget: int, alternatives: int, jobs: int, confirm: bool,
         scratch: Path) -> dict:
    script = Path(__file__).resolve()
    configurations = (reference, candidate)
    work = [(configuration, export, worker_request(export, strict, budget, alternatives, configuration))
            for export in bundle.exports for configuration in configurations for strict, _ in MODES]
    results = run_requests(script, bundle.exports, [request for _, _, request in work], scratch / 'runs', jobs)
    observed = [collect([(export, request) for name, export, request in work if name == configuration],
                        [result for (name, _, _), result in zip(work, results, strict=True) if name == configuration])
                for configuration in configurations]
    if observed[0].keys() != observed[1].keys():
        raise RuntimeError('the two configurations observed different root sets')
    rows = compare(*observed)
    pending = [row for row in rows if row['class'] == 'a'] if confirm else []
    if pending:
        exports = {export.label: export for export in bundle.exports}
        retries = [worker_request(exports[row['export']], row['mode'] == 'strict', budget * CONFIRM_FACTOR, alternatives,
                                  reference, [row['root']]) for row in pending]
        for row, result in zip(pending, run_requests(script, bundle.exports, retries, scratch / 'confirm', jobs), strict=True):
            if isinstance(result, str):
                row['confirmation'] = {'budget': budget * CONFIRM_FACTOR, 'outcome': result}
                continue
            line, = result
            actual = observed[1][row['export'], row['root'], row['mode']]['observed']
            if budget_only(line['observed']):
                outcome = 'still-budget'
            else:
                kind, fields = classify(line['observed'], actual)
                outcome = 'agrees' if kind is None else f'class-{kind}'
                if kind in FAILING:
                    row['class'] = kind
                    row['fields'] = fields
            row['confirmation'] = {'budget': budget * CONFIRM_FACTOR, 'outcome': outcome,
                                   'reference': outline(line['observed']) | {'visits': line['visits']}}
    counts = {kind: sum(row['class'] == kind for row in rows) for kind in (*CLASSES, 'incomplete')}
    visits = {configuration: {mode: sum(line['visits'] for (_, _, row_mode), line in rows_of.items()
                                        if row_mode == mode and not isinstance(line, str)) for _, mode in MODES}
              for configuration, rows_of in zip((reference, candidate), observed, strict=True)}
    summarized = {configuration: {
        'roots': sum(bool(line['summarized']) for line in rows_of.values() if not isinstance(line, str)),
        'instances': len({(label, identity) for (label, _, _), line in rows_of.items() if not isinstance(line, str)
                          for identity in line['summarized']})}
        for configuration, rows_of in zip((reference, candidate), observed, strict=True)}
    calls = {}
    for configuration, rows_of in zip((reference, candidate), observed, strict=True):
        total: collections.Counter[str] = collections.Counter()
        for line in rows_of.values():
            if not isinstance(line, str):
                total.update(line['calls'])
        calls[configuration] = dict(sorted(total.items()))
    return bundle.identity | {
        'reference': reference, 'candidate': candidate, 'visit_budget': budget, 'alternative_bound': alternatives,
        'exports': len(bundle.exports), 'observations': len(observed[0]), 'visits': visits, 'summarized': summarized,
        'calls': calls, 'counts': counts, 'failed': any(row['class'] in FAILING or row['class'] == 'incomplete' for row in rows),
        'differences': rows}


def table(summary: Mapping) -> str:
    lines = [f'{summary["reference"]} (reference) vs {summary["candidate"]} (candidate): {summary["format"]} {summary["bundle"]}',
             f'budget {summary["visit_budget"]} visits, alternative bound {summary["alternative_bound"]}, '
             f'{summary["exports"]} exports, {summary["observations"]} root/mode observations']
    for configuration, modes in summary['visits'].items():
        used = summary['summarized'][configuration]
        lines.append(f'{configuration}: total visits ' + ', '.join(f'{mode} {count}' for mode, count in modes.items())
                     + f'; {used["instances"]} instances (counted per export) had an inferred summary, '
                     f'in {used["roots"]} root/mode checks')
        if summary['calls'][configuration]:
            lines.append(f'{configuration}: calls ' + ', '.join(f'{reason} {count}' for reason, count in summary['calls'][configuration].items()))
    lines.append('')
    for kind, description in (*CLASSES.items(), ('incomplete', 'a checker process did not finish (memory limit)')):
        label = f'({kind})' if len(kind) == 1 else kind
        lines.append(f'  {label:<10} {summary["counts"][kind]:5d}  {description}')
    if summary['differences']:
        lines.append('')
        header = ('class', 'mode', 'export', 'root', 'reference', 'candidate', 'fields')
        body = []
        for row in summary['differences']:
            def verdict(side):
                value = row[side]
                if isinstance(value, str):
                    return value
                reasons = ','.join(value['unproven']) if value['verdict'] == 'unproven' else \
                    ','.join(sorted({violation[0] for violation in value['violations']}))
                return f'{value["verdict"]}({reasons})' if reasons else value['verdict']
            kind = row['class']
            if 'confirmation' in row:
                kind += ' 10x:' + row['confirmation']['outcome']
            body.append((kind, row['mode'], row['export'], row.get('name', row['root']), verdict('reference'),
                         verdict('candidate'), ','.join(row['fields'])))
        widths = [max(len(str(line[i])) for line in (header, *body)) for i in range(len(header))]
        for line in (header, *body):
            lines.append('  '.join(str(cell).ljust(width) for cell, width in zip(line, widths)).rstrip())
    lines.append('')
    lines.append('FAIL' if summary['failed'] else 'PASS')
    return '\n'.join(lines)


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='Run every root of a captured bundle under two checker configurations in both checker modes and '
                    'classify each root whose migration-oracle observations differ. Exits 1 on a class (b) or (c) '
                    'difference or an incomplete run.',
        epilog='Examples:\n'
               '  summary_diff.py .work/capture/clients --jobs 8 --json .work/tmp/diff.json\n'
               '  summary_diff.py --export facts.jsonl --root <instance id> --budget 200000',
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('bundle', type=Path, nargs='?', help='structured_corpus.py or score.py capture directory')
    parser.add_argument('--export', type=Path, help='a raw export instead of a bundle; needs --root or --source')
    parser.add_argument('--root', action='append', default=[], help='with --export: an instance identity to check (repeatable)')
    parser.add_argument('--source', type=Path, help='with --export: select the roots this source file defines')
    parser.add_argument('--reference', choices=sorted(CONFIGURATIONS), default='off')
    parser.add_argument('--candidate', choices=sorted(CONFIGURATIONS), default='patterns')
    parser.add_argument('--budget', type=score.positive, help='visit budget per root (default: the bundle corpus budget)')
    parser.add_argument('--alternatives', type=score.positive, default=structured_corpus.ALTERNATIVES)
    parser.add_argument('--jobs', type=score.positive, default=1, help='checker processes at once')
    parser.add_argument('--no-confirm', action='store_true',
                        help=f'do not re-run class (a) references at {CONFIRM_FACTOR}x the budget')
    parser.add_argument('--json', type=Path, help='also write the JSON summary to this file')
    return parser


def open_bundle(args: argparse.Namespace, command: argparse.ArgumentParser) -> Bundle:
    if (args.bundle is None) == (args.export is None):
        command.error('give a bundle directory or --export')
    if args.export is None:
        if args.root or args.source:
            command.error('--root and --source need --export')
        return load_bundle(args.bundle)
    if bool(args.root) == (args.source is not None):
        command.error('--export needs either --root or --source')
    return export_bundle(args.export, args.root, args.source)


def main() -> int:
    command = parser()
    args = command.parse_args()
    if args.reference == args.candidate:
        command.error('--reference and --candidate must differ')
    bundle = open_bundle(args, command)
    budget = args.budget or bundle.budget
    with tempfile.TemporaryDirectory(prefix='summary-diff-', dir=score.scratch_directory()) as scratch:
        summary = diff(bundle, args.reference, args.candidate, budget, args.alternatives, args.jobs, not args.no_confirm,
                       Path(scratch))
    if args.json is not None:
        score.write_atomically(args.json, [json.dumps(summary, indent=1, sort_keys=True)])
    print(table(summary))
    return int(summary['failed'])


def run() -> int:
    try:
        return main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f'summary diff: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    if sys.argv[1:2] == ['--worker']:
        observe_worker(Path(sys.argv[2]), json.loads(sys.argv[3]))
    else:
        raise SystemExit(run_cli(run, usage=parser().format_help()))
