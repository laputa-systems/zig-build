import unittest

from liveness import live_after
from parser import Instruction


def ins(number, tag='value', uses=(), arms=(), target=None):
    node = Instruction(str(number), tag, '', list(arms))
    node.operands = tuple(str(value) for value in uses)
    node.target = None if target is None else str(target)
    return node


def analyze(body):
    return live_after(body, lambda node: node.operands, lambda node: node.target)


class LivenessTests(unittest.TestCase):
    def test_diamond_keeps_each_arm_and_drops_unrelated_value(self):
        body = [ins(1), ins(2), ins(3), ins(4, 'cond_br', [1], [
            [ins(5, uses=[2])], [ins(6, uses=[3])],
        ]), ins(7, 'ret')]
        live = analyze(body)
        self.assertEqual(live['3'], frozenset({'1', '2', '3'}))
        self.assertEqual(live['5'], frozenset())
        self.assertEqual(live['4'], frozenset())

    def test_loop_backedge_preserves_later_iteration_uses(self):
        body = [ins(1), ins(2), ins(3, 'loop', arms=[[
            ins(4, uses=[1]), ins(5, 'cond_br', [2], [
                [ins(6, 'repeat', target=3)], [ins(7, 'br', target=3)],
            ]),
        ]]), ins(8, 'ret')]
        live = analyze(body)
        self.assertEqual(live['4'], frozenset({'1', '2'}))
        self.assertEqual(live['6'], frozenset({'1', '2'}))
        self.assertEqual(live['7'], frozenset())

    def test_block_result_and_branch_operand(self):
        body = [ins(1), ins(2, 'block', arms=[[
            ins(3, 'br', [1], target=2),
        ]]), ins(4, 'ret', [2])]
        live = analyze(body)
        self.assertEqual(live['1'], frozenset({'1'}))
        self.assertEqual(live['3'], frozenset())
        self.assertEqual(live['2'], frozenset({'2'}))

    def test_try_error_early_return_and_success(self):
        body = [ins(1), ins(2), ins(3, 'try', [1], [[ins(4, 'ret', [2])]]),
                ins(5, 'ret', [3])]
        live = analyze(body)
        self.assertEqual(live['2'], frozenset({'1', '2'}))
        self.assertEqual(live['3'], frozenset({'3'}))
        self.assertEqual(live['4'], frozenset())

    def test_unknown_control_and_target_fail_closed(self):
        with self.assertRaises(ValueError):
            analyze([ins(1, 'unparsed')])
        with self.assertRaises(ValueError):
            analyze([ins(1, 'br', target=9)])
        with self.assertRaises(ValueError):
            analyze([ins(1, 'other', arms=[[]])])


if __name__ == '__main__':
    unittest.main()
