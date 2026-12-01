import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parser import Function
from structured_corpus import compile_export, select_roots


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
            with patch('structured_corpus.subprocess.run') as run:
                run.return_value.returncode = 1
                with self.assertRaisesRegex(RuntimeError, 'compiler exit 1'):
                    compile_export(Path('/compiler'), Path('/client.zig'), {}, work, True, client=True)
                command = run.call_args.args[0]
                self.assertEqual(command[1], 'build-exe')
                self.assertIn('--ownership-export', command)
                self.assertIn('-fstrip', command)
                self.assertNotIn('--verbose-air', command)


if __name__ == '__main__':
    unittest.main()
