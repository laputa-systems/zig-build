import tempfile
import unittest
from pathlib import Path

from package_builds import PackageBuildError, read_test_invocations


class ConfiguredBuildTests(unittest.TestCase):
    def test_preserves_module_flags_objects_and_quoted_paths(self) -> None:
        log = ('ownership-test-count 1\ninfo(verbose): /seed/zig build-obj dep.zig\n'
               'info(verbose): /seed/zig test -fno-llvm /gen/cpu.o -I "/gen/include files" '
               '--dep lib=vendor "-Mroot=tests/with space.zig" -Odebug -Mvendor=src/lib.zig '
               '-fno-emit-bin --cache-dir /old --global-cache-dir /global --zig-lib-dir /seed/lib '
               '-fno-incremental --listen=-\n')
        command, = read_test_invocations(log, Path('/package'))
        self.assertEqual(command.arguments, ('-fno-llvm', '/gen/cpu.o', '-I', '/gen/include files',
                                            '--dep', 'lib=vendor', '-Mroot=tests/with space.zig',
                                            '-Odebug', '-Mvendor=src/lib.zig', '-fno-emit-bin', '-fno-incremental'))
        self.assertEqual(command.modules, (('root', Path('/package/tests/with space.zig'), ('lib=vendor',)),
                                           ('vendor', Path('/package/src/lib.zig'), ())))

    def test_reads_maker_response_file_without_losing_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp)
            (package / 'args').write_text('"-Mroot=a b.zig" "--test-filter" "line\\"quoted" "--listen=-"')
            command, = read_test_invocations('ownership-test-count 1\ninfo(verbose): /seed/zig test @args', package)
            self.assertEqual(command.arguments, ('-Mroot=a b.zig', '--test-filter', 'line"quoted'))

    def test_response_file_backslashes_follow_the_compiler_iterator(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp)
            (package / 'args').write_bytes(br'"-Mroot=lib.zig" "--test-filter" "one\\two" "--listen=-"')
            command, = read_test_invocations('ownership-test-count 1\ninfo(verbose): /seed/zig test @args', package)
            self.assertEqual(command.arguments, ('-Mroot=lib.zig', '--test-filter', r'one\\two'))

    def test_missing_test_commands_fail_preparation(self) -> None:
        with self.assertRaises(PackageBuildError):
            read_test_invocations('ownership-test-count 2\ninfo(verbose): /seed/zig build-exe configure.zig', Path('/package'))

    def test_filter_and_c_compiler_arguments_cannot_declare_zig_modules(self) -> None:
        log = ('ownership-test-count 1\ninfo(verbose): /seed/zig test -cflags -Mfoo=wrong -- header.c '
               '-Mroot=lib.zig --test-filter --cache-dir --listen=-')
        command, = read_test_invocations(log, Path('/package'))
        self.assertEqual(command.modules, (('root', Path('/package/lib.zig'), ()),))
        self.assertEqual(command.arguments[-2:], ('--test-filter', '--cache-dir'))
