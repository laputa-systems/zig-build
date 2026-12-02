import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate

COUNT = 30


class GenerateTests(unittest.TestCase):
    def test_same_seed_is_byte_identical(self):
        first, first_index = generate.generate(11, COUNT)
        second, second_index = generate.generate(11, COUNT)
        self.assertEqual(first, second)
        self.assertEqual(first_index, second_index)

    def test_output_does_not_depend_on_hash_seed(self):
        digests = []
        for hash_seed in ('1', '4242'):
            with tempfile.TemporaryDirectory() as out:
                env = dict(os.environ, PYTHONHASHSEED=hash_seed)
                subprocess.run([sys.executable, '-B', str(HERE / 'generate.py'), '--seed', '5', '--count', '12', '--out', out],
                               check=True, env=env)
                digests.append({p.name: generate.sha256(p.read_text()) for p in sorted(Path(out).iterdir())})
        self.assertEqual(digests[0], digests[1])

    def test_different_seed_changes_programs(self):
        first, _ = generate.generate(11, COUNT)
        second, _ = generate.generate(12, COUNT)
        valid = [stem for stem in first if stem.endswith('_valid')]
        differing = [stem for stem in valid if first[stem] != second.get(stem)]
        self.assertGreater(len(differing), len(valid) * 9 // 10)

    def test_every_mutant_differs_from_its_parent(self):
        files, index = generate.generate(11, COUNT)
        mutants = [row for row in index if row['parent']]
        self.assertTrue(mutants)
        for row in mutants:
            body = files[row['id']].split('\n', 4)[4]
            parent = files[row['parent']].split('\n', 4)[4]
            self.assertNotEqual(body, parent, row['id'])

    def test_mutants_name_their_operator_and_rule(self):
        _, index = generate.generate(11, COUNT)
        for row in index:
            if row['parent']:
                self.assertEqual(row['rule'], generate.OPERATORS[row['op']][0])
                self.assertTrue(row['id'].endswith('_' + row['op']))

    def test_sources_carry_only_the_four_header_comments(self):
        files, _ = generate.generate(11, COUNT)
        for stem, text in files.items():
            self.assertEqual(text.count('pub fn main('), 1, stem)
            self.assertEqual(text.count('//'), 4, stem)
            self.assertTrue(all(line.startswith('// ') for line in text.splitlines()[:4]), stem)

    def test_cases_option_rejects_a_changed_hash(self):
        files, _ = generate.generate(11, 4)
        stem = next(iter(files))
        with tempfile.TemporaryDirectory() as tmp:
            cases = Path(tmp) / 'cases.jsonl'
            cases.write_text(json.dumps({'id': stem, 'sha256': '0' * 64}) + '\n')
            result = subprocess.run([sys.executable, '-B', str(HERE / 'generate.py'), '--seed', '11', '--count', '4',
                                     '--out', str(Path(tmp) / 'out'), '--cases', str(cases)], capture_output=True)
            self.assertEqual(result.returncode, 1)


if __name__ == '__main__':
    unittest.main()
