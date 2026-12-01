import hashlib
import io
import json
import tempfile
import unittest
from types import SimpleNamespace
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from parser import Function
from structured_corpus import TARGET, check_export, compile_export, run, select_roots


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
            with patch('structured_corpus.subprocess.Popen') as run, patch('structured_corpus.os.wait4', return_value=(1, 256, SimpleNamespace(ru_maxrss=1))):
                run.return_value.pid = 1
                with self.assertRaisesRegex(RuntimeError, 'compiler exit 1'):
                    compile_export(Path('/compiler'), Path('/client.zig'), {}, work, True, client=True)
                command = run.call_args.args[0]
                self.assertEqual(command[1], 'build-exe')
                self.assertIn('--ownership-export', command)
                self.assertIn('-fstrip', command)
                self.assertNotIn('--verbose-air', command)
                self.assertIn(TARGET, command)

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
            def check_fake(*_args):
                return 'digest', ['identity'], {'default': {'verdict': 'accepted', 'records': [record], 'check_seconds': 0.1}}
            with patch('structured_corpus.compile_export', side_effect=compile_fake), patch('structured_corpus.check_export', side_effect=check_fake), redirect_stdout(io.StringIO()) as output:
                run(compiler, 'fixtures', None, 'escape/stack_valid', False)
                run(compiler, 'fixtures', None, 'escape/stack_valid', False)
            self.assertEqual(len(set(directories)), 4)
            self.assertTrue(all(not path.exists() for path in directories))
            rows = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertTrue(all(row['export_peak_rss_bytes'] == 42 and row['checker_sha256'] and row['contracts_sha256'] for row in rows))

    def test_client_only_checks_default_and_sqlite_follows_dependencies(self):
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
                _, _, modes = check_export(export, 'a' * 64, source, True, False, False)
                self.assertEqual(list(modes), ['default'])
                self.assertFalse(checker.call_args.kwargs['sqlite'])
                check_export(export, 'a' * 64, source, True, False, True)
                self.assertTrue(checker.call_args.kwargs['sqlite'])
                for field, value in (('target', 'x86_64-linux'), ('optimize', 'release_fast')):
                    bad = dict(metadata, **{field: value})
                    export.write_text(json.dumps(bad) + '\n')
                    with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                        check_export(export, 'a' * 64, source, True, False, False)


if __name__ == '__main__':
    unittest.main()
