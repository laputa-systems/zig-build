import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from compression import zstd
from pathlib import Path

import summary_diff
from summary_diff import classify, compare

AIR = Path(__file__).resolve().parent
ROOT_ID = 'a' * 64
READ_ID = 'b' * 64


def observation(**fields) -> dict:
    base = {'verdict': 'accepted', 'violations': [], 'unproven': [], 'unresolved': [], 'requirements': [], 'missing': [],
            'contracts': [], 'contract_instances': [], 'trusted_only_instances': [], 'reached_instances': ['root'],
            'returned': [], 'failed': []}
    return base | fields


R1 = ['R1', [3, 1], [4, 1], [5, 1]]


def node(index: int, tag: str, result_type: str | None, *operands: dict) -> dict:
    return {'index': index, 'tag': tag, 'operands': list(operands), 'arms': [],
            'source': {'file': 'main.zig', 'line': index + 1, 'column': 1},
            'result_type': result_type, 'origin': None}


def synthetic_export() -> bytes:
    rows = [{'kind': 'header', 'schema': 'zig-ownership-export', 'version': 9, 'compiler_build_id': 'c' * 64,
             'inputs_sha256': 'd' * 64, 'target': 'x86_64-linux', 'optimize': 'Debug', 'strip': True},
            {'kind': 'func', 'id': ROOT_ID, 'decl': 'root:main.zig::@0', 'file': 'main.zig', 'binding': None, 'body': [
                node(0, 'alloc', '*u8'), node(1, 'store_safe', 'void', {'ref': 0}, {'constant': 7, 'type': 'u8'}),
                node(2, 'call', 'u8', {'function': READ_ID}, {'ref': 0}), node(3, 'ret_safe', 'noreturn', {'ref': 2})]},
            {'kind': 'func', 'id': READ_ID, 'decl': 'root:main.zig::@40', 'file': 'main.zig', 'binding': None, 'body': [
                node(0, 'arg', '*u8'), node(1, 'load', 'u8', {'ref': 0}), node(2, 'ret_safe', 'noreturn', {'ref': 1})]}]
    data = ''.join(json.dumps(row) + '\n' for row in rows)
    return (data + json.dumps({'kind': 'complete', 'functions': 2, 'sha256': hashlib.sha256(data.encode()).hexdigest()}) + '\n').encode()


def write_bundle(directory: Path) -> Path:
    export = synthetic_export()
    digest = hashlib.sha256(export).hexdigest()
    bundle = directory / 'bundle'
    bundle.mkdir()
    (bundle / f'{digest}.jsonl.zst').write_bytes(zstd.compress(export))
    selection = {'roots': [ROOT_ID, READ_ID], 'package_roots': False}
    manifest = {'compiler_sha256': 'c' * 64, 'corpora': {}, 'inputs': {}, 'slice': 'dev', 'builds': [{
        'cases': [{'corpus': 'synthetic', 'id': 'read', 'slice': 'dev', 'source_sha256': 'e' * 64}],
        'module': {'timing': {}, 'reason': None, 'export_sha256': digest, 'selections': {'synthetic/read': selection}},
        'package': None}]}
    (bundle / 'manifest.json').write_text(json.dumps(manifest))
    return bundle


class ClassifierTests(unittest.TestCase):
    def test_identical_observations_are_not_a_difference(self):
        self.assertEqual(classify(observation(), observation()), (None, []))

    def test_reference_budget_exhaustion_against_a_decision_is_class_a(self):
        budget = observation(verdict='unproven', unproven=['budget:visits'])
        self.assertEqual(classify(budget, observation())[0], 'a')
        self.assertEqual(classify(budget, observation(verdict='rejected', violations=[R1]))[0], 'a')
        self.assertEqual(classify(observation(verdict='unproven', unproven=['budget:loop', 'budget:visits']), observation())[0], 'a')

    def test_acceptance_without_a_budget_only_reference_is_class_b(self):
        for reference in (observation(verdict='rejected', violations=[R1]),
                          observation(verdict='unproven', unproven=['budget:visits', 'unknown-provenance']),
                          observation(verdict='unproven', unproven=['unknown-provenance'])):
            kind, fields = classify(reference, observation())
            self.assertEqual(kind, 'b')
            self.assertIn('verdict', fields)

    def test_rejection_differences_are_class_c(self):
        rejected = observation(verdict='rejected', violations=[R1])
        self.assertEqual(classify(observation(), rejected)[0], 'c')
        other_span = observation(verdict='rejected', violations=[['R1', [3, 1], [4, 1], [6, 1]]])
        self.assertEqual(classify(rejected, other_span), ('c', ['violations']))
        self.assertEqual(classify(rejected, observation(verdict='unproven', unproven=['budget:visits']))[0], 'c')
        self.assertEqual(classify(observation(verdict='unproven', unproven=['maybe-dead']), rejected)[0], 'c')

    def test_other_differences_are_class_d_and_list_their_fields(self):
        self.assertEqual(classify(observation(), observation(reached_instances=['root', 'callee'], requirements=[['live']])),
                         ('d', ['requirements', 'reached_instances']))
        self.assertEqual(classify(observation(), observation(verdict='unproven', unproven=['budget:visits'])),
                         ('d', ['verdict', 'unproven']))
        self.assertEqual(classify(observation(verdict='unproven', unproven=['a']), observation(verdict='unproven', unproven=['b'])),
                         ('d', ['unproven']))

    def test_compare_orders_rows_and_reports_incomplete_runs(self):
        def line(observed):
            return {'name': 'n', 'visits': 1, 'observed': observed}
        reference = {('x', 'r2', 'strict'): line(observation()), ('x', 'r1', 'default'): line(observation()),
                     ('x', 'r0', 'default'): line(observation())}
        candidate = {('x', 'r2', 'strict'): line(observation(verdict='rejected', violations=[R1])),
                     ('x', 'r1', 'default'): 'checker:memory-limit', ('x', 'r0', 'default'): line(observation())}
        rows = compare(reference, candidate)
        self.assertEqual([(row['root'], row['class']) for row in rows], [('r1', 'incomplete'), ('r2', 'c')])
        self.assertEqual(rows[0]['candidate'], 'checker:memory-limit')

    def test_configurations_reject_unknown_names(self):
        export = summary_diff.Export('x', 'f' * 64, Path('x'), False, ('r',), None, False, None)
        with self.assertRaises(ValueError):
            summary_diff.worker_request(export, False, 10, 4, 'unbounded')


class ProfileAggregateTests(unittest.TestCase):
    def test_budget_roots_name_their_heaviest_callee_and_names_merge_instances(self):
        import visit_profile

        def counts(name, inclusive, exclusive, calls, contexts):
            return {'name': name, 'inclusive': inclusive, 'exclusive': exclusive, 'calls': calls, 'contexts': contexts,
                    'argument_contexts': 1}
        lines = [
            {'export': 'e', 'root': 'r1', 'name': 'main', 'visits': 100, 'unproven': ['budget:visits'], 'instances': {
                'r1': counts('main', 100, 10, 1, 1), 'c1': counts('copy', 60, 60, 4, 4), 'c2': counts('grow', 30, 30, 2, 1)}},
            {'export': 'e', 'root': 'r2', 'name': 'other', 'visits': 20, 'unproven': [], 'instances': {
                'r2': counts('other', 20, 5, 1, 1), 'c3': counts('copy', 15, 15, 4, 2)}},
        ]
        data = visit_profile.aggregate(lines)
        self.assertEqual(data['visits_per_root'], {'roots': 2, 'min': 20, 'median': 20, 'p90': 100, 'p99': 100, 'max': 100, 'total': 120})
        self.assertEqual(data['top_exclusive'][0], {'instance': 'copy', 'exclusive': 75, 'share': 75 / 120, 'inclusive': 75,
                                                    'instances': 2, 'roots': 2})
        self.assertEqual(data['top_calls'][0]['reuse'], 1 - 6 / 8)
        self.assertEqual(data['budget_roots'], [{'export': 'e', 'root': 'main', 'visits': 100,
                                                 'top_callee_inclusive': ['copy', 60], 'top_instance_exclusive': ['copy', 60]}])
        self.assertNotIn('engine', data)

    def test_engine_visits_split_by_frame_and_fallback_reason(self):
        import visit_profile

        def line(root, engine):
            return {'export': 'e', 'root': root, 'name': root, 'visits': 10, 'unproven': [], 'instances': {}, 'engine': engine}
        lines = [
            line('r1', {'applied': 3, 'frames': [['main', 'root', 4], ['eql', 'fallback:shape', 5], ['panic', 'replay', 1]],
                        'fallbacks': [['eql', 'shape', 2]]}),
            line('r2', {'applied': 1, 'frames': [['other', 'root', 2], ['eql', 'fallback:shape', 7], ['assert', 'fallback:opaque:x', 1]],
                        'fallbacks': [['eql', 'shape', 1], ['assert', 'opaque:x', 1]]}),
        ]
        engine = visit_profile.aggregate(lines)['engine']
        self.assertEqual(engine['applied'], 4)
        self.assertEqual(engine['visits_by_frame'], {'fallback:shape': 12, 'root': 6, 'fallback:opaque:x': 1, 'replay': 1})
        self.assertEqual(engine['fallbacks'], {'shape': 3, 'opaque:x': 1})
        self.assertEqual(engine['top_fallback_visits'][0], {'instance': 'eql', 'frame': 'fallback:shape', 'visits': 12})
        self.assertEqual(engine['top_fallback_calls'][0], {'instance': 'eql', 'reason': 'shape', 'calls': 3})


class SummaryFlagTests(unittest.TestCase):
    def test_off_interprets_every_callee_and_patterns_is_the_default(self):
        from checker import Checker
        from structured import read_export

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'facts.jsonl'
            path.write_bytes(synthetic_export())
            functions, _ = read_export(path)
        reports = {}
        for options in ({}, {'summaries': 'patterns'}, {'summaries': 'off'}):
            checker = Checker(functions, [], lambda _: '', **options)
            reports[options.get('summaries', 'default')] = checker.check(ROOT_ID), checker.summaries[READ_ID]
        self.assertIsNotNone(reports['default'][1])
        self.assertEqual(reports['default'], reports['patterns'])
        self.assertIsNone(reports['off'][1])
        self.assertEqual(reports['off'][0]['verdict'], reports['patterns'][0]['verdict'])
        with self.assertRaises(ValueError):
            Checker(functions, [], lambda _: '', summaries='unbounded')


class BundleTests(unittest.TestCase):
    def test_score_bundle_runs_end_to_end(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = write_bundle(Path(directory))
            output = Path(directory) / 'diff.json'
            result = subprocess.run([sys.executable, '-B', str(AIR / 'summary_diff.py'), str(bundle), '--jobs', '2',
                                     '--json', str(output)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            summary = json.loads(output.read_text())
            self.assertEqual((summary['format'], summary['reference'], summary['candidate'], summary['observations']),
                             ('score', 'off', 'patterns', 4))
            self.assertEqual(summary['differences'], [])
            self.assertEqual(summary['summarized'], {'off': {'roots': 0, 'instances': 0}, 'patterns': {'roots': 4, 'instances': 2}})
            self.assertFalse(summary['failed'])
            self.assertTrue(result.stdout.rstrip().endswith('PASS'))
            profile_output = Path(directory) / 'profile.json'
            result = subprocess.run([sys.executable, '-B', str(AIR / 'visit_profile.py'), str(bundle), '--configuration', 'off',
                                     '--json', str(profile_output)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            profile = json.loads(profile_output.read_text())
            for mode in ('default', 'strict'):
                data = profile['modes'][mode]
                self.assertEqual(data['visits_per_root']['roots'], 2)
                self.assertAlmostEqual(sum(row['share'] for row in data['top_exclusive']), 1.0)
                calls = {row['instance']: row['calls'] for row in data['top_calls']}
                self.assertEqual(calls, {'root:main.zig::@40': 2, 'root:main.zig::@0': 1})
                self.assertEqual(data['budget_roots'], [])

    def test_a_missing_manifest_fails_with_a_message(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, '-B', str(AIR / 'summary_diff.py'), directory],
                                    capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('no manifest.json', result.stderr)


if __name__ == '__main__':
    unittest.main()
