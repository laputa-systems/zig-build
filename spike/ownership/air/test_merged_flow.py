"""merge_states keeps the control flow its alternatives share. Alternatives
merged past the join bound while they branch out of a block must skip the code
the branch skips; before, the merged state ran through it."""

import unittest
from pathlib import Path

from checker import Checker, State, merge_states
from structured import read_export

FIXTURE = Path(__file__).resolve().parents[1] / 'checker' / 'parity' / 'fixtures' / 'merged-flow.jsonl'
CHAIN = 'b2' * 32
ESCAPE = 'a7' * 32


class MergedFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.functions, _ = read_export(FIXTURE)

    def check(self, root: str, alternatives: int = 4) -> dict:
        return Checker(self.functions, [], lambda _: '', False, 2000000, alternatives).check(root)

    def test_merged_state_keeps_the_pending_branch(self):
        merged = merge_states([State(flow='br:9'), State(flow='br:9', loc=(2, 1))], 'test:flow')
        self.assertEqual(merged.flow, 'br:9')

    def test_alternatives_with_different_flows_are_not_merged(self):
        with self.assertRaises(ValueError):
            merge_states([State(flow='br:9'), State(flow='')], 'test:flow')

    def test_loop_exits_branching_out_of_the_block_stay_one_group(self):
        # The exits that leave block 39 are merged at the loop's exit join and
        # must stay apart from the exits that fall out of the loop: before the
        # fix the merged state lost its flow and was merged a second time.
        result = self.check(CHAIN)
        self.assertEqual(result['merges'], [f'loop:{CHAIN}:40:exit:br:39'])
        self.assertEqual((result['verdict'], result['unproven']), ('unproven', ['budget:loop']))

    def test_skipped_store_does_not_hide_an_escape(self):
        # out.* = &x, then six paths break out of the outer block past the
        # store out.* = q. The merged state used to run that store and the
        # function was accepted although x escapes through out on those paths.
        unbounded = self.check(ESCAPE, alternatives=8)
        self.assertEqual(unbounded['verdict'], 'rejected')
        self.assertEqual({rule for rule, *_ in unbounded['violations']}, {'R3'})
        merged = self.check(ESCAPE)
        self.assertEqual(merged['verdict'], 'unproven')
        self.assertEqual(merged['unproven'], [f'merged-alternatives:branch:{ESCAPE}:11:br:9'])


if __name__ == '__main__':
    unittest.main()
