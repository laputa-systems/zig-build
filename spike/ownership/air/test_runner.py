import unittest

from runner import gate_failures


class GateTests(unittest.TestCase):
    def test_matching_fixtures_pass(self):
        rows = [('a', 'accepted', 'accepted'), ('b', 'rejected', 'rejected'), ('c', 'unproven', 'unproven')]
        self.assertEqual(gate_failures(rows), [])

    def test_disagreement_fails(self):
        self.assertEqual(gate_failures([('a', 'rejected', 'accepted')]), ['a: expected rejected, observed accepted'])

    def test_unexpected_unproven_fails(self):
        self.assertEqual(gate_failures([('a', 'accepted', 'unproven')]), ['a: expected accepted, observed unproven'])

    def test_empty_selection_fails(self):
        self.assertEqual(gate_failures([]), ['empty selection'])

    def test_module_function_must_be_accepted(self):
        rows = [('m.ok', None, 'accepted'), ('m.bad', None, 'rejected'), ('m.open', None, 'unproven')]
        self.assertEqual(gate_failures(rows), ['m.bad: rejected', 'm.open: unproven'])


if __name__ == '__main__':
    unittest.main()
