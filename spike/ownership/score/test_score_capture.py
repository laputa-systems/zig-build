import contextlib
import dataclasses
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from compression import zstd
from pathlib import Path
from unittest import mock
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import score

BODY = [{'index': 0, 'tag': 'ret_safe', 'operands': [{'constant': None}], 'arms': [], 'source': None, 'result_type': None, 'origin': None}]
COMPILER = '''import pathlib, sys
args = sys.argv[1:]
source = pathlib.Path(args[-1])
text = source.read_text()
if 'plain-fails' in text:
    print('source compilation failed', file=sys.stderr)
    raise SystemExit(1)
if '--ownership-export' in args:
    if 'export-fails' in text:
        print('error: unable to export ownership facts: unsupported-thing', file=sys.stderr)
        raise SystemExit(1)
    sys.stdout.write(source.with_suffix('.facts').read_text())
'''


def write_export(source: Path, functions: list[tuple[str, str, str]], complete: bool = True) -> None:
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rows = [{'kind': 'header', 'schema': 'zig-ownership-export', 'version': 5, 'compiler_build_id': 'a' * 64,
             'inputs_sha256': hashlib.sha256(source.name.encode()).hexdigest(), 'target': 'x86_64-linux', 'optimize': 'debug', 'strip': True}]
    for kind, namespace, marker in functions:
        offset = source.read_bytes().index(marker.encode()) if marker else 0
        declaration = f'{namespace}:{source.name}::@{offset}'
        if kind == 'func':
            rows.append({'kind': 'func', 'id': hashlib.sha256(declaration.encode()).hexdigest(), 'decl': declaration,
                         'file': source.name, 'source_digest': digest, 'body': BODY})
        else:
            rows.append({'kind': 'unsupported_identity', 'decl': declaration, 'file': source.name, 'source_digest': digest})
    stream = ''.join(json.dumps(row) + '\n' for row in rows)
    if complete:
        stream += json.dumps({'kind': 'complete', 'functions': len(functions), 'sha256': hashlib.sha256(stream.encode()).hexdigest()}) + '\n'
    source.with_suffix('.facts').write_text(stream)


def comparable(path: Path) -> list[dict]:
    return [{key: value for key, value in json.loads(line).items() if key != 'checker_seconds'} for line in path.read_text().splitlines()]


def comparable_records(path: Path) -> list[dict]:
    return [{key: value for key, value in row.items() if key not in ('plain_seconds', 'export_seconds')} for row in comparable(path)]


def comparable_summary(path: Path) -> dict:
    summary = json.loads(path.read_text())['summary']
    for group in summary.values():
        del group['checker_seconds']
    return summary


class CaptureReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.inputs = cls.root / 'inputs'
        cls.moved = cls.root / 'inputs-moved'
        cls.corpora = cls.root / 'corpora'
        cls.lock = cls.corpora / 'corpora.lock.json'
        cls.compiler = cls.root / 'zig'
        cls.compiler.write_text(f'#!{sys.executable}\n' + COMPILER)
        cls.compiler.chmod(0o755)
        sources = {
            'shared.zig': ('pub fn good() void {}\npub fn odd() void {}\n', [('func', 'root', 'pub fn good('), ('unsupported', 'root', 'pub fn odd(')]),
            'broken.zig': ('// plain-fails\n', []),
            'noexport.zig': ('// export-fails\n', []),
            'torn.zig': ('pub fn torn() void {}\n', [('func', 'root', 'pub fn torn(')]),
            'single.zig': ('pub fn single() void {}\n', [('func', 'root', 'pub fn single(')]),
            'libs/library/src/root.zig': ('pub const one = @import("one.zig");\n', [('func', 'std', '')]),
            'libs/library/src/one.zig': ('pub fn one() void {}\n', [('func', 'root', 'pub fn one(')]),
            'libs/library/src/two.zig': ('pub fn two() void {}\n', [('func', 'std', '')]),
        }
        for name, (text, functions) in sources.items():
            path = cls.inputs / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            if functions:
                write_export(path, functions, complete=name != 'torn.zig')

        def case(identity: str, source: str, entry: str, **fields) -> dict:
            return {'id': identity, 'base': 'tests', 'source': source, 'build': 'obj', 'entry': entry, 'expect': 'valid',
                    'sha256': hashlib.sha256((cls.inputs / source).read_bytes()).hexdigest()} | fields
        cls.write_corpus('sample', [case('pair:good', 'shared.zig', 'pub fn good('), case('pair:odd', 'shared.zig', 'pub fn odd('),
                                    case('broken', 'broken.zig', 'pub fn x('), case('noexport', 'noexport.zig', 'pub fn x('),
                                    case('torn', 'torn.zig', 'pub fn torn(')])
        cls.write_corpus('other', [case('single', 'single.zig', 'pub fn single(')])
        cls.write_corpus('bpoz-modules', [case('library', 'libs/library/src/root.zig', 'all', build='test', judge='root')])
        for target, value in (('score.CORPORA', cls.corpora), ('score.LOCK', cls.lock), ('score.LiveBuilds.package', cls.package_tests)):
            patcher = patch(target, value)
            patcher.start()
            cls.addClassCleanup(patcher.stop)
        cls.live = cls.root / 'live'
        cls.bundle = cls.root / 'capture'
        cls.live_status, cls.live_stderr = cls.run_score('--compiler', cls.compiler, '--input', f'tests={cls.inputs}',
                                                         '--capture', cls.bundle, '--out', cls.live, '--jobs', '2')
        cls.only_bundle = cls.root / 'only-capture'
        cls.only_out = cls.root / 'only-out'
        cls.only_out.mkdir()
        (cls.only_out / 'records.jsonl').write_text('{"stale": true}\n')
        cls.only_status, cls.only_stderr = cls.run_score('--compiler', cls.compiler, '--input', f'tests={cls.inputs}', '--capture-only',
                                                         '--capture', cls.only_bundle, '--out', cls.only_out, '--jobs', '2')
        cls.dev_bundle = cls.root / 'dev-capture'
        status, stderr = cls.run_score('--compiler', cls.compiler, '--input', f'tests={cls.inputs}', '--slice', 'dev',
                                       '--capture', cls.dev_bundle, '--out', cls.root / 'dev-live')
        if status != 0:
            raise AssertionError(stderr)
        cls.inputs.rename(cls.moved)

    @classmethod
    def write_corpus(cls, corpus: str, cases: list[dict]) -> None:
        manifest = cls.corpora / corpus / 'cases.jsonl'
        manifest.parent.mkdir(parents=True)
        manifest.write_text(''.join(json.dumps(case) + '\n' for case in cases))
        lock = json.loads(cls.lock.read_text()) if cls.lock.exists() else {'inputs': {}, 'corpora': {}}
        lock['corpora'][corpus] = {'manifest_sha256': hashlib.sha256(manifest.read_bytes()).hexdigest()}
        cls.lock.write_text(json.dumps(lock))

    @staticmethod
    def package_tests(builds: score.LiveBuilds, case: score.Case, work: Path) -> tuple[dict, list[score.Case]]:
        assert case.package is not None
        targets = [dataclasses.replace(case, source=case.package / 'src' / name, root_imports=(), modules=())
                   for name in ('one.zig', 'two.zig')]
        tests = []
        for index, target in enumerate(targets):
            (work / str(index)).mkdir()
            tests.append(builds.invocation([target], work / str(index)))
        return {'reason': None, 'tests': tests}, targets

    @staticmethod
    def run_score(*argv: object) -> tuple[int, str]:
        stderr = io.StringIO()
        with patch.object(sys, 'argv', ['score.py', *map(str, argv)]), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            status = score.main()
        return status, stderr.getvalue()

    def setUp(self) -> None:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)

    def replay(self, bundle: Path, *argv: object) -> tuple[int, str, Path]:
        out = self.work / f'out{len(list(self.work.iterdir()))}'
        status, stderr = self.run_score('--replay', bundle, '--out', out, *argv)
        return status, stderr, out

    def copy(self, name: str) -> Path:
        bundle = self.work / name.replace(' ', '-')
        shutil.copytree(self.bundle, bundle)
        return bundle

    def edit_manifest(self, bundle: Path, change) -> None:
        manifest = json.loads((bundle / 'manifest.json').read_text())
        change(manifest)
        (bundle / 'manifest.json').write_text(json.dumps(manifest))

    def test_round_trip_replays_every_record_without_compiler_or_inputs(self) -> None:
        self.assertFalse(self.inputs.exists())
        status, stderr, out = self.replay(self.bundle, '--jobs', '2')
        self.assertEqual(status, self.live_status, stderr)
        live, replayed = comparable(self.live / 'records.jsonl'), comparable(out / 'records.jsonl')
        self.assertEqual(len(replayed), len(live))
        for live_row, replay_row in zip(live, replayed, strict=True):
            for key in ('corpus', 'id', 'root', 'verdict', 'rules', 'reasons', 'trusted', 'reached', 'contracts', 'visits'):
                self.assertEqual(replay_row[key], live_row[key], (live_row['id'], key))
            self.assertEqual(replay_row, live_row)
        self.assertEqual(comparable_summary(out / 'summary.json'), comparable_summary(self.live / 'summary.json'))
        outcomes = {(row['id'], row['verdict'], tuple(row['reasons'])) for row in live}
        self.assertTrue({('broken', 'unproven', ('compile:error',)), ('noexport', 'unproven', ('export:unsupported-thing',)),
                         ('torn', 'unproven', ('export:invalid-stream',)), ('pair:good', 'accepted', ())} <= outcomes)
        self.assertIn('pair:odd', {row['id'] for row in live if row['verdict'] == 'unproven' and row['reached']})
        library, = [row for row in live if row['id'] == 'library']
        self.assertEqual((library['verdict'], set(library['reached'])), ('accepted', {'corpus'}))
        self.assertGreater(library['export_bytes'], 0)
        header = json.loads((out / 'summary.json').read_text())['run']
        live_header = json.loads((self.live / 'summary.json').read_text())['run']
        self.assertEqual(header.pop('replay'), {'capture_manifest_sha256': hashlib.sha256((self.bundle / 'manifest.json').read_bytes()).hexdigest(),
                                                'captured_fields': ['export_bytes', 'export_seconds', 'plain_seconds']})
        self.assertEqual(header, live_header)

    def test_shared_build_is_stored_once(self) -> None:
        manifest = json.loads((self.bundle / 'manifest.json').read_text())
        shared, = [build for build in manifest['builds'] if len(build['cases']) > 1]
        self.assertEqual([case['id'] for case in shared['cases']], ['pair:good', 'pair:odd'])
        self.assertEqual([case['slice'] for case in shared['cases']], ['dev', 'held-out'])
        stored = {outcome['export_sha256'] for build in manifest['builds']
                  for outcome in [build['module'], *(build['package'] or {'tests': []})['tests']] if outcome['reason'] is None}
        self.assertEqual({path.name for path in self.bundle.glob('*.jsonl.zst')}, {f'{digest}.jsonl.zst' for digest in stored})
        self.assertEqual(len(stored), 6)
        failed = {case['id']: build['module'] for build in manifest['builds'] for case in build['cases'] if build['module']['reason']}
        self.assertEqual({key: value['reason'] for key, value in failed.items()},
                         {'broken': 'compile:error', 'noexport': 'export:unsupported-thing'})
        self.assertEqual(set(failed['broken']['timing']), {'plain_seconds'})

    def test_record_order_is_the_same_under_parallel_jobs(self) -> None:
        _, _, serial = self.replay(self.bundle, '--jobs', '1')
        _, _, parallel = self.replay(self.bundle, '--jobs', '4')
        self.assertEqual(comparable(parallel / 'records.jsonl'), comparable(serial / 'records.jsonl'))
        self.assertEqual([row['id'] for row in comparable(serial / 'records.jsonl')],
                         [row['id'] for row in comparable(self.live / 'records.jsonl')])

    def test_replay_restricted_by_corpus_and_slice(self) -> None:
        live = comparable(self.live / 'records.jsonl')
        status, stderr, out = self.replay(self.bundle, '--corpus', 'other')
        self.assertEqual(status, 0, stderr)
        self.assertEqual(comparable(out / 'records.jsonl'), [row for row in live if row['corpus'] == 'other'])
        status, stderr, out = self.replay(self.bundle, '--slice', 'dev')
        self.assertEqual(status, 0, stderr)
        self.assertEqual(comparable(out / 'records.jsonl'), [row for row in live if row['slice'] == 'dev'])
        self.assertEqual([row['id'] for row in comparable(out / 'records.jsonl')], ['pair:good'])
        status, stderr, out = self.replay(self.dev_bundle, '--slice', 'dev')
        self.assertEqual(status, 0, stderr)
        self.assertEqual(comparable(out / 'records.jsonl'), comparable(self.root / 'dev-live' / 'records.jsonl'))

    def test_replay_fails_closed(self) -> None:
        manifest = json.loads((self.bundle / 'manifest.json').read_text())
        digest = next(build['module']['export_sha256'] for build in manifest['builds'] if build['cases'][0]['id'] == 'pair:good')
        export = f'{digest}.jsonl.zst'

        def without(build_id: str, change):
            return lambda m: change(next(build for build in m['builds'] if build['cases'][0]['id'] == build_id))
        damages = [
            ('missing manifest', lambda bundle: (bundle / 'manifest.json').unlink(), (), 'no manifest.json'),
            ('missing export', lambda bundle: (bundle / export).unlink(), (), 'missing export'),
            ('digest mismatch', lambda bundle: (bundle / export).write_bytes(zstd.compress(b'{"forged": true}\n')), (), 'export digest mismatch'),
            ('corrupt export', lambda bundle: (bundle / export).write_bytes(b'not zstd'), (), 'corrupt export'),
            ('case absent', lambda bundle: self.edit_manifest(bundle, without('pair:good', lambda b: b['cases'].pop())), (), 'sample/pair:odd: case is absent from the capture'),
            ('slice capture', lambda bundle: None, ('--slice', 'held-out'), 'case is absent from the capture'),
            ('corpus absent', lambda bundle: self.edit_manifest(bundle, lambda m: m['corpora'].pop('other')), (), 'other: corpus is absent'),
            ('corpus pin', lambda bundle: self.edit_manifest(bundle, lambda m: m['corpora'].update(sample='0' * 64)), (), 'corpora.lock.json pins'),
            ('input revision', lambda bundle: self.edit_manifest(bundle, lambda m: m['inputs']['tests'].update(revision='f' * 40)), (), 'captured at revision'),
            ('source digest', lambda bundle: self.edit_manifest(bundle, without('torn', lambda b: b['cases'][0].update(source_sha256='0' * 64))), (), 'differs from the pinned case'),
            ('captured twice', lambda bundle: self.edit_manifest(bundle, lambda m: m['builds'].append(m['builds'][0])), (), 'captured twice'),
            ('malformed manifest', lambda bundle: self.edit_manifest(bundle, lambda m: m.pop('inputs')), (), 'manifest fields'),
            ('malformed outcome', lambda bundle: self.edit_manifest(bundle, without('torn', lambda b: b['module'].pop('timing'))), (), 'outcome fields'),
            ('no selection', lambda bundle: self.edit_manifest(bundle, without('pair:good', lambda b: b['module']['selections'].pop('sample/pair:odd'))), (), 'no root selection'),
        ]
        for name, damage, argv, message in damages:
            with self.subTest(name):
                bundle = self.dev_bundle if name == 'slice capture' else self.copy(name)
                damage(bundle)
                status, stderr, out = self.replay(bundle, *argv)
                self.assertEqual(status, 1)
                self.assertIn(message, stderr)
                self.assertFalse((out / 'records.jsonl').exists())

    def test_failed_capture_leaves_no_bundle(self) -> None:
        self.moved.rename(self.inputs)
        source = self.inputs / 'single.zig'
        facts = source.with_suffix('.facts')
        original = facts.read_text()
        try:
            text = source.read_text()
            source.write_text(text + '// edited after export\n')
            write_export(source, [('func', 'root', 'pub fn single(')])
            source.write_text(text)
            bundle = self.work / 'capture'
            status, stderr = self.run_score('--compiler', self.compiler, '--input', f'tests={self.inputs}', '--corpus', 'other',
                                            '--capture', bundle, '--out', self.work / 'out')
        finally:
            facts.write_text(original)
            self.inputs.rename(self.moved)
        self.assertEqual(status, 1)
        self.assertIn('checker failed', stderr)
        self.assertFalse(bundle.exists())
        existing = self.work / 'existing'
        existing.mkdir()
        self.moved.rename(self.inputs)
        try:
            status, stderr = self.run_score('--compiler', self.compiler, '--input', f'tests={self.inputs}', '--corpus', 'other',
                                            '--capture', existing, '--out', self.work / 'out')
        finally:
            self.inputs.rename(self.moved)
        self.assertEqual(status, 1)
        self.assertIn('capture directory already exists', stderr)
        self.assertEqual(list(existing.iterdir()), [])

    def test_capture_only_manifest_matches_a_full_capture(self) -> None:
        def without_timing(bundle: Path) -> dict:
            manifest = json.loads((bundle / 'manifest.json').read_text())
            for build in manifest['builds']:
                for outcome in [build['module'], *(build['package'] or {'tests': []})['tests']]:
                    outcome['timing'] = sorted(outcome['timing'])
            return manifest
        self.assertEqual(without_timing(self.only_bundle), without_timing(self.bundle))
        self.assertEqual(sorted(path.name for path in self.only_bundle.iterdir()), sorted(path.name for path in self.bundle.iterdir()))
        package, = [build for build in json.loads((self.only_bundle / 'manifest.json').read_text())['builds'] if build['package']]
        self.assertEqual([test['selections'] for test in package['package']['tests']],
                         [{'bpoz-modules/library': {'roots': roots, 'package_roots': True}} for roots in ([mock.ANY], [])])

    def test_capture_only_replays_like_a_full_capture(self) -> None:
        self.assertFalse(self.inputs.exists())
        full_status, full_stderr, full = self.replay(self.bundle, '--jobs', '2')
        only_status, only_stderr, only = self.replay(self.only_bundle, '--jobs', '2')
        self.assertEqual((only_status, only_stderr), (full_status, full_stderr))
        self.assertEqual(comparable_records(only / 'records.jsonl'), comparable_records(full / 'records.jsonl'))
        self.assertEqual(comparable_records(only / 'records.jsonl'), comparable_records(self.live / 'records.jsonl'))
        self.assertEqual(comparable_summary(only / 'summary.json').keys(), comparable_summary(full / 'summary.json').keys())

    def test_capture_only_writes_no_verdicts(self) -> None:
        self.assertEqual(self.only_status, 1, self.only_stderr)
        self.assertIn('score: compile:error (1)', self.only_stderr)
        self.assertEqual(sorted(path.name for path in self.only_out.iterdir()), ['summary.json'])
        written = json.loads((self.only_out / 'summary.json').read_text())
        self.assertNotIn('summary', written)
        self.assertIs(written['run']['scored'], False)
        capture = written['capture']
        self.assertEqual((capture['builds'], capture['cases'], capture['package_builds'], capture['exports'], capture['unselected_cases']),
                         (6, 7, 1, 6, 1))
        self.assertEqual(capture['failure_reasons'], {'compile:error': 1, 'export:unsupported-thing': 1})
        self.assertGreater(capture['compressed_bytes'], 0)

    def test_capture_only_never_checks(self) -> None:
        self.moved.rename(self.inputs)
        modes = []
        original = score.check_roots

        def spy(*args, **kwargs):
            modes.append(kwargs.get('check', True))
            return original(*args, **kwargs)
        try:
            with patch('score.check_roots', spy):
                status, stderr = self.run_score('--compiler', self.compiler, '--input', f'tests={self.inputs}', '--corpus', 'other',
                                                '--capture-only', '--capture', self.work / 'capture', '--out', self.work / 'out')
        finally:
            self.inputs.rename(self.moved)
        self.assertEqual(status, 0, stderr)
        self.assertEqual(modes, [False])

    def test_capture_only_refusals(self) -> None:
        self.moved.rename(self.inputs)
        source = self.inputs / 'single.zig'
        facts = source.with_suffix('.facts')
        original = facts.read_text()
        existing = self.work / 'existing'
        existing.mkdir()
        try:
            status, stderr = self.run_score('--compiler', self.compiler, '--input', f'tests={self.inputs}', '--corpus', 'other',
                                            '--capture-only', '--capture', existing, '--out', self.work / 'out')
            self.assertEqual(status, 1)
            self.assertIn('capture directory already exists', stderr)
            self.assertEqual(list(existing.iterdir()), [])
            text = source.read_text()
            source.write_text(text + '// edited after export\n')
            write_export(source, [('func', 'root', 'pub fn single(')])
            source.write_text(text)
            bundle = self.work / 'capture'
            status, stderr = self.run_score('--compiler', self.compiler, '--input', f'tests={self.inputs}', '--corpus', 'other',
                                            '--capture-only', '--capture', bundle, '--out', self.work / 'out')
            self.assertEqual(status, 1)
            self.assertIn('checker failed', stderr)
            self.assertFalse(bundle.exists())
        finally:
            facts.write_text(original)
            self.inputs.rename(self.moved)
        lock = self.lock.read_text()
        self.write_corpus('empty', [])
        try:
            status, stderr = self.run_score('--compiler', self.compiler, '--corpus', 'empty', '--capture-only',
                                            '--capture', self.work / 'empty', '--out', self.work / 'out')
        finally:
            shutil.rmtree(self.corpora / 'empty')
            self.lock.write_text(lock)
        self.assertEqual(status, 1)
        self.assertIn('corpus is empty', stderr)
        self.assertFalse((self.work / 'empty').exists())
        script = str(Path(score.__file__))
        for argv, message in ((['--compiler', str(self.compiler), '--capture-only'], '--capture-only needs --capture DIR'),
                              (['--replay', str(self.bundle), '--capture-only'], '--replay takes neither')):
            result = subprocess.run([sys.executable, '-B', script, *argv, '--out', str(self.work / 'out')], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn(message, result.stderr)

    def test_replay_command_line(self) -> None:
        script = str(Path(score.__file__))
        missing = self.work / 'missing'
        missing.mkdir()
        result = subprocess.run([sys.executable, '-B', script, '--replay', str(missing), '--out', str(self.work / 'out')],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (1, ''))
        self.assertIn('no manifest.json', result.stderr)
        result = subprocess.run([sys.executable, '-B', script, '--replay', str(missing), '--input', f'bpoz={missing}', '--out', str(self.work / 'out')],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--replay takes neither --input nor --capture', result.stderr)
        result = subprocess.run([sys.executable, '-B', script, '--help'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        for option in ('--replay DIR', '--capture DIR', '--capture-only', 'score.py --replay'):
            self.assertIn(option, result.stdout)


if __name__ == '__main__':
    unittest.main()
