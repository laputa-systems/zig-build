import dataclasses
import hashlib
import io
import shutil
import subprocess
import threading
import json
import os
import signal
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from parser import Function
from compression import zstd
from structured_corpus import Interrupted, MANIFEST, TARGET, TARGET_ARGUMENT, CorpusCapability, check_export, corpus_capability, compile_export, fixture_inventory, measured_corpus_check, measured_process, replay, run, select_roots


class StructuredCorpusTests(unittest.TestCase):
    def test_selects_only_exact_root_file_and_client_main(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'main.zig'
            source.write_text('fn helper() void {}\npub fn main() void {}\n')
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            offset = source.read_bytes().index(b'pub fn main(')
            def function(declaration, file='main.zig', source_digest=digest):
                return [Function('id', [], [], declaration, file, source_digest)]
            functions = {'a': function('root:main.zig::@0'),
                         'b': function(f'root:main.zig::@{offset}'),
                         'c': function('std:main.zig::@0'),
                         'd': function('dep/stdx:main.zig::@0'),
                         'e': function('root:other.zig::@0', 'other.zig')}
            self.assertEqual(select_roots(functions, source, False), ['a', 'b'])
            self.assertEqual(select_roots(functions, source, True), ['b'])
            functions['f'] = function(f'root:main.zig::@{offset}')
            with self.assertRaisesRegex(ValueError, 'one main instance'):
                select_roots(functions, source, True)
            functions['a'] = function('root:main.zig::@0', source_digest='a' * 64)
            with self.assertRaisesRegex(ValueError, 'source digest mismatch'):
                select_roots(functions, source, False)

    def test_compiler_failure_is_not_a_textual_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / 'compiler.stderr').write_text('compiler failure')
            with patch('structured_corpus.run_measured', return_value=(1, 0.1, 1024)) as run:
                with self.assertRaisesRegex(RuntimeError, 'exit 1'):
                    compile_export(Path('/compiler'), Path('/client.zig'), {}, work, True, client=True)
                command = run.call_args.args[0]
                self.assertEqual(command[1], 'build-exe')
                self.assertIn('--ownership-export', command)
                self.assertIn('-fstrip', command)
                self.assertNotIn('--verbose-air', command)
                self.assertIn(TARGET_ARGUMENT, command)

    def test_each_export_has_a_disposable_private_directory(self):
        directories = []
        with tempfile.TemporaryDirectory() as directory:
            compiler = Path(directory) / 'zig'
            compiler.write_bytes(b'compiler')
            def compile_fake(_compiler, _source, _modules, work, _strip, *, client):
                self.assertFalse(client)
                directories.append(work)
                output = work / 'facts.jsonl'
                output.write_bytes(b'facts')
                return output, 1.0, 42
            record = {'verdict': 'accepted', 'violations': [], 'unproven': [], 'contracts': []}
            def check_fake(_argv, output, _errors):
                output.write_text(json.dumps(['digest', ['identity'], {'default': {'verdict': 'accepted', 'records': [record], 'check_seconds': 0.1}}, 3]))
                return 0.2, 55
            with patch('structured_corpus.compile_export', side_effect=compile_fake), patch('structured_corpus.measured_corpus_check', side_effect=lambda export, compiler_digest, source, client, strip, capability, output, errors: check_fake(None, output, errors)), redirect_stdout(io.StringIO()) as output:
                run(compiler, 'fixtures', None, 'escape/stack_valid', False, None)
                run(compiler, 'fixtures', None, 'escape/stack_valid', False, None)
            self.assertEqual(len(set(directories)), 4)
            self.assertTrue(all(not path.exists() for path in directories))
            rows = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertTrue(all(row['exported_instance_count'] == 3 and row['export_peak_rss_bytes'] == 42 and row['checker_peak_rss_bytes'] == 55 and row['checker_sha256'] and row['contracts_sha256'] for row in rows))

    def test_fixture_capability_uses_reviewed_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compiler = root / 'zig'
            compiler.write_bytes(b'compiler')
            source = root / 'fixtures' / 'local_valid.zig'
            source.parent.mkdir()
            source.write_text('// expect: accepted\n// pair: local_invalid\n// property: none\n// runtime: clean\nfn main() void {}\n')
            digest = fixture_inventory([source] * 48, root / 'fixtures')
            record = {'verdict': 'accepted', 'violations': [], 'unproven': [], 'contracts': []}
            def compile_fake(_compiler, _source, _modules, work, _strip, *, client):
                output = work / 'facts.jsonl'
                output.write_bytes(b'facts')
                return output, 1.0, 42
            def check_fake(_export, _compiler, _source, _client, _strip, capability, output, _errors):
                self.assertTrue(capability.reviewed_fixtures)
                output.write_text(json.dumps(['digest', ['identity'], {'default': {'verdict': 'accepted', 'records': [record], 'check_seconds': 0.1}}, 3]))
                return 0.2, 55
            with patch('structured_corpus.SPIKE', root), patch('pathlib.Path.glob', return_value=[source] * 48), patch('structured_corpus.PRINT_FIXTURE_INVENTORY', digest), patch('structured_corpus.compile_export', side_effect=compile_fake), patch('structured_corpus.measured_corpus_check', side_effect=check_fake), redirect_stdout(io.StringIO()):
                run(compiler, 'fixtures', None, None, False, None)

    def test_fixture_inventory_changes_with_source_or_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'fixture.zig'
            source.write_text('pub fn main() void {}')
            expected = fixture_inventory([source], root)
            source.write_text('pub const std_options_debug_io = custom;')
            self.assertNotEqual(fixture_inventory([source], root), expected)
            source.write_text('pub fn main() void {}')
            renamed = root / 'other.zig'
            source.rename(renamed)
            self.assertNotEqual(fixture_inventory([renamed], root), expected)

    def test_interrupt_terminates_and_reaps_child(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            observed = []

            def interrupt(group: int) -> None:
                observed.append(group)
                raise Interrupted(signal.SIGINT)

            with patch('capped_process.group_rss_bytes', side_effect=interrupt), self.assertRaises(Interrupted):
                measured_process([sys.executable, '-c', 'import time; time.sleep(30)'], root / 'out', root / 'err')
            (pid,) = observed
            with self.assertRaises(ChildProcessError):
                os.waitpid(pid, os.WNOHANG)
            with self.assertRaises(ProcessLookupError):
                os.killpg(pid, 0)

    def test_interrupted_corpus_worker_is_killed_and_reaped(self):
        capability = CorpusCapability('digest', reviewed_fixtures=True)
        with patch('structured_corpus.os.fork', return_value=123), patch('capped_process.os.wait4', side_effect=Interrupted(signal.SIGINT)), patch('capped_process.os.killpg') as kill, patch('capped_process.os.waitpid') as wait:
            with self.assertRaises(Interrupted):
                measured_corpus_check(Path('export'), 'compiler', Path('source'), False, False,
                                      capability, Path('output'), Path('errors'))
        kill.assert_called_once_with(123, signal.SIGKILL)
        wait.assert_called_once_with(123, 0)

    def test_strict_client_observation_has_no_expected_verdict(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compiler = root / 'zig'
            compiler.write_bytes(b'compiler')
            def compile_fake(_compiler, _source, _modules, work, _strip, *, client):
                self.assertTrue(client)
                output = work / 'facts.jsonl'
                output.write_bytes(b'facts')
                return output, 1.0, 42
            def check_fake(_export, _digest, _source, client, _strip, capability, output, _errors):
                self.assertTrue(client)
                self.assertEqual((capability.reviewed_fixtures, capability.intern_pool), (False, False))
                def record(verdict):
                    return {'verdict': verdict, 'records': [{'verdict': verdict, 'violations': [], 'unproven': [], 'contracts': []}], 'check_seconds': 0.1}
                output.write_text(json.dumps(['digest', ['identity'], {'strict': record('rejected'), 'default': record('accepted')}, 3]))
                return 0.2, 55
            with patch('structured_corpus.validate_bpoz_checkout'), patch('structured_corpus.client_modules', return_value={}), patch('structured_corpus.compile_export', side_effect=compile_fake), patch('structured_corpus.measured_corpus_check', side_effect=check_fake), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run(compiler, 'clients', root, 'sqlite_dupe_valid', True, None), 0)
            for line in output.getvalue().splitlines():
                modes = json.loads(line)['modes']
                self.assertIsNone(modes['strict']['expected'])
                self.assertEqual(modes['default']['expected'], 'accepted')

    def test_corpus_capability_depends_only_on_the_reviewed_inventory(self):
        for kind in ('fixtures', 'clients'):
            for modules in ([], ['sqlite'], ['sqlite', 'stdx']):
                with self.subTest(kind=kind, modules=modules):
                    self.assertIsNone(corpus_capability('d', kind, 'intern_growth_valid', modules, False))
                    capability = corpus_capability('d', kind, 'intern_growth_valid', modules, True)
                    self.assertEqual(dataclasses.asdict(capability),
                                     {'export_digest': 'd', 'reviewed_fixtures': kind == 'fixtures',
                                      'intern_pool': kind == 'clients' and 'stdx' in modules})

    def test_client_checks_both_modes_with_the_capability_it_is_given(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'main.zig'
            source.write_text('pub fn main() void {}\n')
            export = root / 'facts.jsonl'
            metadata = {'compiler_build_id': 'a' * 64, 'strip': False, 'target': TARGET, 'optimize': 'debug'}
            export.write_text(json.dumps(metadata) + '\n')
            function = Function('id', [], [], 'root:main.zig::@0', 'main.zig', hashlib.sha256(source.read_bytes()).hexdigest())
            with patch('structured_corpus.read_export', return_value=({'id': [function]}, 'digest')), patch('structured_corpus.Checker') as checker:
                checker.return_value.check.return_value = {'verdict': 'accepted'}
                _, _, modes, exported = check_export(export, 'a' * 64, source, True, False)
                self.assertEqual(list(modes), ['strict', 'default'])
                self.assertEqual(exported, 1)
                self.assertIsNone(checker.call_args.kwargs['corpus'])
                with self.assertRaisesRegex(ValueError, 'capability'):
                    check_export(export, 'a' * 64, source, True, False, True)
                with self.assertRaisesRegex(ValueError, 'capability'):
                    check_export(export, 'a' * 64, source, True, False, CorpusCapability('other'))
                check_export(export, 'a' * 64, source, True, False, CorpusCapability('digest', intern_pool=True))
                self.assertTrue(checker.call_args.kwargs['corpus'].intern_pool)
                for field, value in (('target', 'x86_64-linux'), ('optimize', 'release_fast')):
                    bad = dict(metadata, **{field: value})
                    export.write_text(json.dumps(bad) + '\n')
                    with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                        check_export(export, 'a' * 64, source, True, False)


def fake_check(export: Path, capability, output: Path) -> None:
    data = export.read_bytes()
    violation = [['use-after-free', [1, len(data) % 7], [2, 3], [4, 5]]]
    def mode(rejected):
        verdict = 'rejected' if rejected else 'accepted'
        return {'verdict': verdict, 'records': [{'verdict': verdict, 'violations': violation if rejected else [], 'unproven': [], 'contracts': []}], 'check_seconds': 0.1}
    rejected = b'invalid' in data
    output.write_text(json.dumps([hashlib.sha256(data).hexdigest(), ['root'], {'strict': mode(rejected), 'default': mode(rejected)}, 3]))


def comparable(stream: str) -> list:
    rows = []
    for line in stream.splitlines():
        row = json.loads(line)
        rows.append((row['case'], row['strip'], {mode: (result['verdict'], [(record['verdict'], record['violations']) for record in result['records']])
                                                 for mode, result in row['modes'].items()}))
    return rows


class CaptureReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.compiler = cls.root / 'zig'
        cls.compiler.write_bytes(b'compiler')
        cls.compiler_digest = hashlib.sha256(b'compiler').hexdigest()
        fixtures = cls.root / 'fixtures'
        for index in range(48):
            source = fixtures / f'group{index % 3}' / f'case{index:02}_{"invalid" if index % 2 else "valid"}.zig'
            source.parent.mkdir(parents=True, exist_ok=True)
            expect = 'rejected' if index % 2 else 'accepted'
            source.write_text(f'// expect: {expect}\n// pair: none\n// property: none\n// runtime: clean\nfn main() void {{}} // {index}\n')
        cls.fixtures = sorted(fixtures.glob('*/*.zig'))
        cls.inventory = fixture_inventory(cls.fixtures, fixtures)
        for target, value in (('structured_corpus.SPIKE', cls.root), ('structured_corpus.PRINT_FIXTURE_INVENTORY', cls.inventory)):
            patcher = patch(target, value)
            patcher.start()
            cls.addClassCleanup(patcher.stop)
        cls.live_capabilities = {}
        cls.full_bundle, cls.full_live = cls.capture(None, cls.root / 'full')
        cls.full_capabilities = dict(cls.live_capabilities)

    def setUp(self):
        self.replay_capabilities = {}
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)

    def bundle(self):
        bundle = self.work / 'capture'
        shutil.copytree(self.full_bundle, bundle)
        return bundle

    @classmethod
    def compile_fake(cls, _compiler, source, _modules, work, strip, *, client):
        output = work / 'facts.jsonl'
        output.write_bytes(json.dumps({'compiler_build_id': cls.compiler_digest, 'strip': strip, 'source': source.name}).encode() + b'\n' + source.read_bytes() * 50)
        return output, 1.5, 42

    @classmethod
    def live_check(cls, export, _digest, source, _client, strip, capability, output, _errors):
        cls.live_capabilities[(source.name, strip)] = capability
        fake_check(export, capability, output)
        return 0.2, 55

    def replay_check(self, export, digest, source, _client, strip, capability, output, _errors, _stop):
        with export.open('rb') as stream:
            if json.loads(stream.readline())['compiler_build_id'] != digest:
                raise ValueError(f'{source}: export compiler, target, optimize or strip identity mismatch')
        self.replay_capabilities[(source.name, strip)] = capability
        fake_check(export, capability, output)
        return 0.2, 55

    @classmethod
    def capture(cls, case, bundle):
        with patch('structured_corpus.compile_export', side_effect=cls.compile_fake), patch('structured_corpus.measured_corpus_check', side_effect=cls.live_check), redirect_stdout(io.StringIO()) as output:
            if run(cls.compiler, 'fixtures', None, case, True, bundle) != 0:
                raise AssertionError('capture reported a verdict disagreement')
        return bundle, output.getvalue()

    def replay(self, bundle, kind='fixtures', case=None, jobs=1):
        with patch('structured_corpus.replay_check', side_effect=self.replay_check), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(replay(bundle, kind, case, True, jobs), 0)
        return output.getvalue()

    def edit_manifest(self, bundle, change):
        manifest = json.loads((bundle / MANIFEST).read_text())
        change(manifest)
        (bundle / MANIFEST).write_text(json.dumps(manifest))

    def test_round_trip_replays_the_live_records(self):
        bundle, live = self.full_bundle, self.full_live
        manifest = json.loads((bundle / MANIFEST).read_text())
        self.assertEqual((manifest['corpus'], manifest['case'], manifest['compiler_sha256'], manifest['source_inventory_sha256'], manifest['bpoz_revision']),
                         ('fixtures', None, self.compiler_digest, self.inventory, None))
        self.assertEqual(len(manifest['exports']), 96)
        self.assertTrue(all(entry['captured_export_seconds'] == 1.5 and entry['captured_export_peak_rss_bytes'] == 42 for entry in manifest['exports']))
        self.assertEqual(len(list(bundle.glob('*.jsonl.zst'))), 96)
        replayed = self.replay(bundle)
        self.assertEqual(comparable(replayed), comparable(live))
        self.assertEqual({row[2]['default'][0] for row in comparable(replayed)}, {'accepted', 'rejected'})
        self.assertTrue(any(row[2]['strict'][1][0][1] for row in comparable(replayed)))
        self.assertEqual(self.replay_capabilities, self.full_capabilities)
        self.assertTrue(all(capability.reviewed_fixtures for capability in self.replay_capabilities.values()))
        for live_line, replay_line in zip(live.splitlines(), replayed.splitlines()):
            live_row, replay_row = json.loads(live_line), json.loads(replay_line)
            self.assertNotIn('export_seconds', replay_row)
            self.assertNotIn('export_peak_rss_bytes', replay_row)
            self.assertEqual(replay_row['capture_manifest_sha256'], hashlib.sha256((bundle / MANIFEST).read_bytes()).hexdigest())
            for key in ('export_seconds', 'export_peak_rss_bytes'):
                del live_row[key]
            del replay_row['capture_manifest_sha256']
            self.assertEqual(replay_row, live_row)
        one = self.replay(bundle, case='group1/case01_invalid')
        self.assertEqual([row[:2] for row in comparable(one)], [('group1/case01_invalid', False), ('group1/case01_invalid', True)])

    def test_real_checker_round_trip_for_one_case(self):
        def compile_real(_compiler, source, _modules, work, strip, *, client):
            body = [{'index': 0, 'tag': 'ret_safe', 'operands': [{'constant': None}], 'arms': [], 'source': None, 'result_type': None, 'origin': None}]
            records = [{'kind': 'header', 'schema': 'zig-ownership-export', 'version': 5, 'compiler_build_id': self.compiler_digest,
                        'inputs_sha256': 'b' * 64, 'target': TARGET, 'optimize': 'debug', 'strip': strip},
                       {'kind': 'func', 'id': 'c' * 64, 'decl': f'root:{source.name}::@0', 'file': source.name,
                        'source_digest': hashlib.sha256(source.read_bytes()).hexdigest(), 'body': body}]
            data = ''.join(json.dumps(record) + '\n' for record in records).encode()
            data += (json.dumps({'kind': 'complete', 'functions': 1, 'sha256': hashlib.sha256(data).hexdigest()}) + '\n').encode()
            output = work / 'facts.jsonl'
            output.write_bytes(data)
            return output, 1.5, 42
        bundle = self.work / 'real'
        with patch('structured_corpus.compile_export', side_effect=compile_real), redirect_stdout(io.StringIO()) as live:
            self.assertEqual(run(self.compiler, 'fixtures', None, 'group0/case00_valid', True, bundle), 0)
        with redirect_stdout(io.StringIO()) as replayed:
            self.assertEqual(replay(bundle, 'fixtures', None, True, 2), 0)
        self.assertEqual(comparable(replayed.getvalue()), comparable(live.getvalue()))
        self.assertEqual({row[2]['strict'][0] for row in comparable(live.getvalue())}, {'accepted'})
        self.assertEqual(len(comparable(live.getvalue())), 2)

    def test_replay_order_is_serial_under_parallel_checks(self):
        bundle = self.full_bundle
        serial = self.replay(bundle)
        order = [json.loads(line)['case'] for line in serial.splitlines()]
        lock = threading.Lock()
        others_done = threading.Event()
        finished = []
        def first_finishes_last(export, digest, source, client, strip, capability, output, errors, stop):
            if (source, strip) == (self.fixtures[0], False):
                self.assertTrue(others_done.wait(10))
            result = self.replay_check(export, digest, source, client, strip, capability, output, errors, stop)
            with lock:
                finished.append((source, strip))
                if len(finished) == 95:
                    others_done.set()
            return result
        with patch('structured_corpus.replay_check', side_effect=first_finishes_last), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(replay(bundle, 'fixtures', None, True, 8), 0)
        self.assertEqual(finished[-1], (self.fixtures[0], False))
        self.assertEqual(output.getvalue(), serial)
        self.assertEqual([json.loads(line)['case'] for line in output.getvalue().splitlines()], order)

    def test_a_failed_case_cancels_the_running_checks(self):
        cancelled = []
        def fail_first(export, digest, source, client, strip, capability, output, errors, stop):
            if (source, strip) == (self.fixtures[0], False):
                raise RuntimeError('checker failed')
            cancelled.append(stop.wait(10))
            raise RuntimeError('replay cancelled')
        with patch('structured_corpus.replay_check', side_effect=fail_first), redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, 'checker failed'):
                replay(self.full_bundle, 'fixtures', None, True, 4)
        self.assertEqual(output.getvalue(), '')
        self.assertTrue(cancelled and all(cancelled) and len(cancelled) < 95)

    def test_capture_of_one_case_replays_only_that_case(self):
        bundle, live = self.capture('group2/case02_valid', self.work / 'one')
        self.assertEqual(comparable(self.replay(bundle)), comparable(live))
        with self.assertRaisesRegex(ValueError, 'unknown fixtures case'):
            self.replay(bundle, case='group1/case01_invalid')

    def test_capture_refuses_an_existing_directory_and_removes_an_unfinished_one(self):
        bundle = self.work / 'capture'
        bundle.mkdir()
        with self.assertRaisesRegex(ValueError, 'already exists'):
            run(self.compiler, 'fixtures', None, None, False, bundle)
        bundle.rmdir()
        compiled = []
        def fail_late(*args, **kwargs):
            compiled.append(args)
            if len(compiled) == 5:
                raise RuntimeError('compiler failed')
            return self.compile_fake(*args, **kwargs)
        with patch('structured_corpus.compile_export', side_effect=fail_late), patch('structured_corpus.measured_corpus_check', side_effect=self.live_check), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, 'compiler failed'):
                run(self.compiler, 'fixtures', None, None, False, bundle)
        self.assertFalse(bundle.exists())

    def test_replay_fails_closed(self):
        bundle = self.work / 'capture'
        pristine = self.full_bundle
        manifest = json.loads((pristine / MANIFEST).read_text())
        first = manifest['exports'][0]
        shutil.copytree(pristine, bundle)
        def reset():
            for name in (MANIFEST, f'{first["export_sha256"]}.jsonl.zst'):
                shutil.copyfile(pristine / name, bundle / name)
        def tamper_export():
            (bundle / f'{first["export_sha256"]}.jsonl.zst').write_bytes(zstd.compress(b'{"forged": true}\n'))
        def corrupt_export():
            (bundle / f'{first["export_sha256"]}.jsonl.zst').write_bytes(b'not zstd')
        def change_source():
            self.fixtures[-1].write_text(self.fixtures[-1].read_text() + '// edited\n')
        cases = [
            ('missing manifest', lambda: (bundle / MANIFEST).unlink(), 'fixtures', 'no manifest.json'),
            ('missing export', lambda: (bundle / f'{first["export_sha256"]}.jsonl.zst').unlink(), 'fixtures', 'missing export for ' + first['case']),
            ('digest mismatch', tamper_export, 'fixtures', 'export digest mismatch'),
            ('corrupt export', corrupt_export, 'fixtures', 'corrupt export'),
            ('other corpus kind', lambda: None, 'clients', "captured corpus is 'fixtures', not 'clients'"),
            ('case absent from capture', lambda: self.edit_manifest(bundle, lambda m: m['exports'].pop(3)), 'fixtures', 'absent from the capture'),
            ('case not in corpus', lambda: self.edit_manifest(bundle, lambda m: m['exports'].append(dict(m['exports'][0], case='gone/case'))), 'fixtures', 'not in the current fixtures corpus'),
            ('duplicate case', lambda: self.edit_manifest(bundle, lambda m: m['exports'].append(m['exports'][0])), 'fixtures', 'captured twice'),
            ('changed source', change_source, 'fixtures', 'source changed since capture'),
            ('changed inventory', lambda: self.edit_manifest(bundle, lambda m: m.update(source_inventory_sha256='0' * 64)), 'fixtures', 'sources changed since capture'),
            ('other compiler', lambda: self.edit_manifest(bundle, lambda m: m.update(compiler_sha256='0' * 64)), 'fixtures', 'identity mismatch'),
            ('malformed manifest', lambda: self.edit_manifest(bundle, lambda m: m.pop('target')), 'fixtures', 'manifest fields'),
        ]
        for name, damage, kind, message in cases:
            with self.subTest(name):
                reset()
                source = self.fixtures[-1].read_text()
                damage()
                self.replay_capabilities.clear()
                try:
                    with self.assertRaisesRegex(ValueError, message):
                        self.replay(bundle, kind)
                finally:
                    self.fixtures[-1].write_text(source)
        reset()
        self.replay(bundle)

    def test_failed_replay_exits_nonzero_with_a_message(self):
        missing = self.work / 'missing'
        missing.mkdir()
        result = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('structured_corpus.py')), 'fixtures', '--replay', str(missing)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('no manifest.json', result.stderr)
        self.assertEqual(result.stdout, '')

    def test_worker_checks_with_the_capability_it_is_given(self):
        export = self.work / 'facts.jsonl'
        export.write_bytes(b'facts\n')
        capability = CorpusCapability('d' * 64, intern_pool=True)
        stop = threading.Event()
        def worker(argv, output, errors, cwd, check_interrupted):
            self.assertEqual(argv[3], '--worker')
            self.assertEqual(CorpusCapability(**json.loads(argv[-1])), capability)
            self.assertEqual(argv[4:9], [str(export), 'c' * 64, str(self.fixtures[0]), '0', '1'])
            check_interrupted()
            stop.set()
            with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                check_interrupted()
            return 0, 0.5, 7
        from structured_corpus import replay_check
        with patch('structured_corpus.run_measured', side_effect=worker):
            self.assertEqual(replay_check(export, 'c' * 64, self.fixtures[0], False, True, capability, self.work / 'out', self.work / 'err', stop), (0.5, 7))


if __name__ == '__main__':
    unittest.main()
