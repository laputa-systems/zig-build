import contextlib
import dataclasses
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import score


def record(expect: str, verdict: str, rule: str | None = None, rules: tuple[str, ...] = ()) -> score.Record:
    return score.Record(corpus='c', id='i', root='r', slice='dev', expect=expect, rule=rule, verdict=verdict, rules=rules)


class CorpusFiles:
    def __init__(self, directory: str) -> None:
        self.root = Path(directory)
        self.source = self.root / 'case.zig'
        self.source.write_text('pub fn main() void {}\n')
        self.manifest = self.root / 'corpora/sample/cases.jsonl'
        self.manifest.parent.mkdir(parents=True)
        self.lock = self.root / 'corpora/corpora.lock.json'
        self.write_manifest([{'id': 'case', 'base': 'repo', 'source': 'case.zig', 'build': 'exe', 'entry': 'pub fn main(',
                              'expect': 'valid', 'sha256': hashlib.sha256(self.source.read_bytes()).hexdigest()}])
        self.pin()

    def write_manifest(self, cases: list[dict]) -> None:
        self.manifest.write_text(''.join(json.dumps(case) + '\n' for case in cases))

    def pin(self) -> None:
        self.lock.write_text(json.dumps({'inputs': {}, 'corpora': {'sample': {'manifest_sha256': hashlib.sha256(self.manifest.read_bytes()).hexdigest()}}}))

    def load(self, corpus: str = 'sample') -> list[score.Case]:
        return score.load_cases(corpus, {'repo': self.root}, self.root / 'corpora', self.lock)


class OutcomeTest(unittest.TestCase):
    def test_trusted_share_counts_each_reached_instance_once_across_roots(self) -> None:
        first = dataclasses.replace(record('valid', 'accepted'),
                                    reached={'corpus': ['a'], 'std': ['s', 't']}, trusted={'std': ['s']})
        second = dataclasses.replace(first, reached={'corpus': ['a', 'b'], 'std': ['s']},
                                     trusted={'corpus': ['b'], 'std': ['s']})
        summary = score.summarize([first, second])['c/dev']
        self.assertEqual(summary['trusted_share'], 0.5)
        self.assertEqual(summary['trust_by_owner']['corpus'], {'reached': 2, 'trusted': 1, 'share': 0.5})
        self.assertEqual(summary['trust_by_owner']['std'], {'reached': 2, 'trusted': 1, 'share': 0.5})

    def test_package_roots_account_for_empty_tests_and_keep_failed_exports(self) -> None:
        accepted = dataclasses.replace(record('valid', 'accepted'), export_bytes=3)
        empty = dataclasses.replace(record('valid', 'unproven'), root='-', reasons=('export:no-root-instance',),
                                    plain_seconds=2.0, export_seconds=5.0, export_bytes=13)
        failed = dataclasses.replace(empty, reasons=('export:memory-limit',))
        self.assertEqual(score.package_records([empty, failed]), [empty, failed])
        self.assertEqual(score.package_records([empty, failed, accepted]),
                         [failed, dataclasses.replace(accepted, plain_seconds=2.0, export_seconds=5.0, export_bytes=16)])

    def test_accepting_an_invalid_case_fails_the_run(self) -> None:
        summary = score.summarize([record('invalid', 'accepted'), record('valid', 'accepted')])
        self.assertEqual(summary['c/dev']['wrong_acceptances'], 1)
        self.assertEqual(score.failures(summary), ['c/dev: 1 wrong acceptances'])

    def test_unproven_and_rejected_invalid_cases_do_not_fail_the_run(self) -> None:
        summary = score.summarize([record('invalid', 'unproven'), record('invalid', 'rejected')])
        self.assertEqual(score.failures(summary), [])

    def test_a_rejection_under_another_rule_does_not_count_toward_the_rejection_rate(self) -> None:
        summary = score.summarize([record('invalid', 'rejected', 'R1', ('R2',)), record('invalid', 'rejected', 'R1', ('R1',))])
        self.assertEqual(summary['c/dev']['rejection_rate'], 0.5)

    def test_rejecting_a_valid_case_is_a_false_rejection(self) -> None:
        summary = score.summarize([record('valid', 'rejected'), record('valid', 'unproven'), record('valid', 'accepted')])
        self.assertEqual(score.failures(summary), ['c/dev: false rejections (1)'])
        self.assertEqual(summary['c/dev']['false_rejections'], 1)
        self.assertEqual(summary['c/dev']['acceptance_rate'], 0.3333)

    def test_unproven_export_failures_fail_the_run_with_their_reason(self) -> None:
        rows = [dataclasses.replace(record('valid', 'unproven'), reasons=(reason,))
                for reason in ('compile:memory-limit', 'export:no-root-instance', 'export:memory-limit', 'budget:visits')]
        self.assertEqual(score.failures(score.summarize(rows)),
                         ['c/dev: compile:memory-limit (1)', 'c/dev: export:memory-limit (1)', 'c/dev: export:no-root-instance (1)'])


class PinTest(unittest.TestCase):
    def test_an_empty_selection_fails(self) -> None:
        with self.assertRaisesRegex(score.ScoreError, 'no cases selected'):
            score.score([], lambda case: [], 1, verify=score.verify_source, key=score.build_key)

    def test_an_empty_corpus_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            files = CorpusFiles(directory)
            files.write_manifest([])
            files.pin()
            with self.assertRaisesRegex(score.ScoreError, 'corpus is empty'):
                files.load()

    def test_a_corpus_absent_from_the_lock_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(score.ScoreError, 'not pinned'):
                CorpusFiles(directory).load('other')

    def test_a_manifest_edited_after_pinning_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            files = CorpusFiles(directory)
            files.manifest.write_text(files.manifest.read_text().replace('"valid"', '"invalid"'))
            with self.assertRaisesRegex(score.ScoreError, 'does not match its pin'):
                files.load()

    def test_a_source_edited_after_pinning_fails_before_any_case_runs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            files = CorpusFiles(directory)
            cases = files.load()
            files.source.write_text('pub fn main() void { }\n')
            ran = []
            with self.assertRaisesRegex(score.ScoreError, 'source does not match its pin'):
                score.score(cases, lambda case: ran.append(case) or [], 1, verify=score.verify_source, key=score.build_key)
            self.assertEqual(ran, [])


class RunTest(unittest.TestCase):
    def test_plain_compile_failure_scores_all_siblings_and_finishes_other_builds(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            files = CorpusFiles(directory)
            first, = files.load()
            sibling = dataclasses.replace(first, id='sibling')
            independent = dataclasses.replace(first, id='independent', libc=True)
            compiler = files.root / 'zig'
            compiler.write_text('#!/bin/sh\necho "source compilation failed" >&2\nexit 1\n')
            compiler.chmod(0o755)

            def check(cases: list[score.Case]) -> list[score.Record]:
                if cases == [independent]:
                    return [score.case_record(independent, root='main', verdict='accepted')]
                return score.check_build(cases, score.LiveBuilds(compiler, None), files.root, 100)

            diagnostics = io.StringIO()
            with contextlib.redirect_stderr(diagnostics):
                rows, summary = score.score([first, sibling, independent], check, 1, verify=score.verify_source, key=score.build_key)
            self.assertEqual(diagnostics.getvalue(), '')
            self.assertEqual([(r.id, r.root, r.verdict, r.reasons) for r in rows], [
                (first.id, '-', 'unproven', ('compile:error',)),
                (sibling.id, '-', 'unproven', ('compile:error',)),
                (independent.id, 'main', 'accepted', ()),
            ])
            self.assertEqual(score.failures(summary), [f'{first.corpus}/{first.slice}: compile:error (2)'])
            with contextlib.redirect_stderr(diagnostics):
                check([dataclasses.replace(first, corpus='fixtures')])
            self.assertIn('source compilation failed', diagnostics.getvalue())

    def test_a_failing_case_stops_cases_that_have_not_started(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            files = CorpusFiles(directory)
            template, = files.load()
            cases = [dataclasses.replace(template, modules=(score.Module(str(i), files.source),)) for i in range(50)]
            started = []

            def check(build: list[score.Case]) -> list[score.Record]:
                started.extend(build)
                raise score.ScoreError('first case fails')

            with self.assertRaisesRegex(score.ScoreError, 'first case fails'):
                score.score(cases, check, 1, verify=score.verify_source, key=score.build_key)
            self.assertLess(len(started), len(cases))

    def test_sibling_entries_share_compilation_but_retain_individual_judgments(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            case, = CorpusFiles(directory).load()
            cases = [case, dataclasses.replace(case, id='sibling', entry='all', expect='invalid'),
                     dataclasses.replace(case, id='libc', libc=True)]
            builds = []

            def check(build: list[score.Case]) -> list[score.Record]:
                builds.append([item.id for item in build])
                return [score.case_record(item, root=item.entry, verdict='accepted') for item in build]

            rows, summary = score.score(cases, check, 1, verify=score.verify_source, key=score.build_key)
            self.assertEqual(builds, [['case', 'sibling'], ['libc']])
            self.assertEqual([row.id for row in rows], [case.id for case in cases])
            self.assertEqual(rows[1].root, 'all')
            self.assertEqual(sum(group['wrong_acceptances'] for group in summary.values()), 1)

    def test_invalid_shared_export_fails_each_entry_and_keeps_other_results(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            files = CorpusFiles(directory)
            first, = files.load()
            second = dataclasses.replace(first, id='sibling')
            stream = files.root / 'facts'
            stream.write_bytes(b'{"kind":"header"}\n')
            rows = score.check_roots([first, second], stream, files.root, 100, {'export_bytes': stream.stat().st_size}, {}, False)
            self.assertEqual([(r.id, r.verdict, r.reasons, r.export_bytes) for r in rows],
                             [(case.id, 'unproven', ('export:invalid-stream',), stream.stat().st_size)
                              for case in (first, second)])
            rows.append(score.case_record(first, root='main', verdict='accepted'))
            summary = score.summarize(rows)
            self.assertEqual(sum(group['records'] for group in summary.values()), 3)
            self.assertTrue(score.failures(summary))

    def test_group_memory_limit_preserves_independent_entry_results(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            files = CorpusFiles(directory)
            first, = files.load()
            second = dataclasses.replace(first, id='sibling')
            observed = []

            def capped(argv: list[str], out: Path, err: Path) -> tuple[int, float]:
                cases = [json.loads(line)['id'] for line in Path(argv[argv.index('--check-export') + 2]).read_text().splitlines()]
                observed.append(cases)
                if first.id in cases:
                    raise score.MemoryLimitExceeded('entry exceeds limit')
                out.write_text('[[]]')
                return 0, 0.0

            with patch.object(score, 'run_capped', side_effect=capped):
                records = score.check_roots([first, second], files.source, files.root, 100, {}, {}, False)
            self.assertEqual(observed, [[first.id, second.id], [first.id], [second.id]])
            self.assertEqual([(r.id, r.reasons) for r in records],
                             [(first.id, ('checker:memory-limit',)), (second.id, ('export:no-root-instance',))])

    def test_an_external_checkout_at_another_revision_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory, 'checkout')
            checkout.mkdir()
            git = ['git', '-C', str(checkout), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid']
            subprocess.run([*git, 'init', '--quiet'], check=True)
            subprocess.run([*git, 'commit', '--quiet', '--allow-empty', '-m', 'one'], check=True)
            lock = Path(directory, 'lock.json')
            lock.write_text(json.dumps({'inputs': {'bpoz': {'revision': '0' * 40}}, 'corpora': {}}))
            with self.assertRaisesRegex(score.ScoreError, 'pinned 0000'):
                score.verify_inputs({'bpoz': checkout}, lock)


class ModuleGraphTest(unittest.TestCase):
    def test_module_score_includes_sibling_files_and_excludes_runner_and_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory, 'package')
            root.mkdir()
            third_party = Path(directory, 'other', 'helper.zig')
            third_party.parent.mkdir()
            third_party.write_text('pub fn separate() void {}')
            source = root / 'root.zig'
            source.write_text('pub const helper = @import("helper.zig");')
            helper = root / 'helper.zig'
            helper.write_text('pub fn call() void {}')
            records = [{'kind': 'header', 'schema': 'zig-ownership-export', 'version': 5,
                        'compiler_build_id': 'a' * 64, 'inputs_sha256': 'b' * 64,
                        'target': 'x86_64-linux', 'optimize': 'debug', 'strip': True}]
            for module, file in (('root', source), ('root', helper), ('dep/library', helper),
                                 ('test_runner/ubsan_rt', helper), ('dep/external', third_party)):
                records.append({'kind': 'unsupported_identity', 'decl': f'{module}:{file.name}::@0',
                                'file': file.name, 'source_digest': hashlib.sha256(file.read_bytes()).hexdigest()})
            stream = b''.join((json.dumps(row) + '\n').encode() for row in records)
            footer = {'kind': 'complete', 'functions': 5, 'sha256': hashlib.sha256(stream).hexdigest()}
            export = root / 'facts.jsonl'
            export.write_bytes(stream + (json.dumps(footer) + '\n').encode())
            case = score.Case('bpoz-modules', 'library', source, '', 'test', 'all', 'valid')
            self.assertCountEqual([row['root'] for row in score.check_entries(export, [case], 100)[0]],
                                  ['root:root.zig::@0', 'root:helper.zig::@0'])
            package_case = dataclasses.replace(case, package=root, modules=(
                score.Module('owned', helper), score.Module('foreign', third_party),
            ), root_imports=('z=owned', 'library=owned', 'external=foreign'))
            worker_case = score.decode_case(score.encode_case(package_case, Path(directory)))
            rows, = score.check_entries(export, [worker_case], 100)
            self.assertCountEqual([row['root'] for row in rows],
                                  ['root:root.zig::@0', 'root:helper.zig::@0', 'dep/library:helper.zig::@0'])
            folded = score.fold(rows)
            self.assertEqual(set(folded['reached']), {'corpus'})
            self.assertEqual(len(folded['reached']['corpus']), 3)
            self.assertEqual(folded['trusted'], {})
            helper.write_text('pub fn changed() void {}')
            with self.assertRaisesRegex(ValueError, 'source digest mismatch'):
                score.check_entries(export, [case], 100)[0]

    def test_each_module_receives_only_its_own_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            case = score.Case(corpus='c', id='i', source=work / 'root.zig', sha256='', build='test', entry='all', expect='valid',
                              root_imports=('a',), modules=(
                                  score.Module('a', work / 'a.zig', ('b', 'options')),
                                  score.Module('b', work / 'b.zig'),
                                  score.Module('options', None, (), 'pub const fast = true;\n')))
            argv = score.compile_argv(Path('zig'), case, work, False)
            graph = argv[argv.index('--dep'):]
            generated = work / 'generated/options.zig'
            self.assertEqual(graph, ['--dep', 'a', f'-Mroot={work / "root.zig"}', '--dep', 'b', '--dep', 'options',
                                     f'-Ma={work / "a.zig"}', f'-Mb={work / "b.zig"}', f'-Moptions={generated}'])
            self.assertEqual(generated.read_text(), 'pub const fast = true;\n')


class MemoryLimitTest(unittest.TestCase):
    def test_a_process_above_the_limit_is_killed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            hog = [sys.executable, '-c', 'import time; block = bytearray(400 << 20); time.sleep(60)']
            with self.assertRaises(score.MemoryLimitExceeded):
                score.run_capped(hog, Path(directory, 'out'), Path(directory, 'err'), limit_bytes=100 << 20)

    def test_a_process_under_the_limit_reports_its_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            status, _ = score.run_capped([sys.executable, '-c', 'raise SystemExit(3)'], Path(directory, 'out'), Path(directory, 'err'))
            self.assertEqual(status, 3)


if __name__ == '__main__':
    unittest.main()
