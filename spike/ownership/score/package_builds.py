import dataclasses
import os
import re
from pathlib import Path


class PackageBuildError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class TestInvocation:
    arguments: tuple[str, ...]
    modules: tuple[tuple[str, Path, tuple[str, ...]], ...]


_WORD = re.compile(r'"((?:[^"\\]|\\.)*)"|([^ "\\]*)')
_ESCAPE = re.compile(rb'\\(?:([0-7]{3})|(.))', re.DOTALL)
_ESCAPES = dict(zip(b'abtnvfrE!"$`\\', b'\a\b\t\n\v\f\r\x1b!"$`\\', strict=True))


def _unescape(match: re.Match[bytes]) -> bytes:
    octal, escaped = match.groups()
    if octal:
        value = int(octal, 8)
    elif escaped[0] in _ESCAPES:
        value = _ESCAPES[escaped[0]]
    else:
        raise PackageBuildError('unknown Zig verbose command escape')
    if not 0 < value <= 255:
        raise PackageBuildError('invalid Zig verbose command byte')
    return bytes([value])


def _words(command: str) -> list[str]:
    words = []
    offset = 0
    while True:
        match = _WORD.match(command, offset)
        if match is None:
            raise PackageBuildError('invalid Zig verbose command')
        quoted, bare = match.groups()
        words.append(bare if quoted is None else os.fsdecode(_ESCAPE.sub(_unescape, os.fsencode(quoted))))
        offset = match.end()
        if offset == len(command):
            return words
        if command[offset] != ' ':
            raise PackageBuildError('invalid Zig verbose command separator')
        offset += 1


def _response_arguments(path: Path) -> list[str]:
    command = os.fsdecode(path.read_bytes()).partition('\0')[0]
    arguments = []
    offset = 0
    while offset < len(command):
        if command[offset] in ' \t\r\n':
            offset += 1
            continue
        if command[offset] == '#':
            newline = command.find('\n', offset)
            offset = len(command) if newline == -1 else newline + 1
            continue
        quoted = False
        word = []
        while offset < len(command):
            start = offset
            while offset < len(command) and command[offset] == '\\':
                offset += 1
            backslashes = offset - start
            char = command[offset:offset + 1]
            if char in ('"', "'"):
                word.append('\\' * (backslashes // 2))
                if backslashes % 2:
                    word.append('"')
                else:
                    quoted = not quoted
            else:
                word.append('\\' * backslashes)
                if not char or (not quoted and char in ' \t\r\n'):
                    break
                word.append(char)
            offset += 1
        arguments.append(''.join(word))
    return arguments


def read_test_invocations(log: str, directory: Path) -> list[TestInvocation]:
    counts = re.findall(r'^ownership-test-count ([0-9]+)$', log, re.MULTILINE)
    if len(counts) != 1 or int(counts[0]) == 0:
        raise PackageBuildError('package omitted its configured test count')
    builds = []
    for line in log.splitlines():
        prefix = 'info(verbose): '
        if not line.startswith(prefix) or ' test ' not in line:
            continue
        argv = _words(line[len(prefix):])
        if len(argv) < 3 or argv[1] != 'test':
            continue
        arguments = argv[2:]
        if len(arguments) == 1 and arguments[0].startswith('@'):
            try:
                arguments = _response_arguments(directory / arguments[0][1:])
            except (OSError, ValueError) as exc:
                raise PackageBuildError('unreadable Zig response file') from exc
        if arguments[-1:] != ['--listen=-']:
            raise PackageBuildError('test invocation lacks Zig build protocol')
        flags = []
        imports = []
        modules = []
        tokens = iter(arguments[:-1])
        for token in tokens:
            if token in ('--cache-dir', '--global-cache-dir', '--zig-lib-dir'):
                if next(tokens, None) is None:
                    raise PackageBuildError(f'missing {token} argument')
                continue
            flags.append(token)
            if token in ('-cflags', '-rcflags'):
                for argument in tokens:
                    flags.append(argument)
                    if argument == '--':
                        break
                else:
                    raise PackageBuildError(f'unterminated {token}')
            elif token in ('--dep', '--test-filter', '--test-runner', '--name', '--build-root', '--debug-log',
                           '--force_undefined', '--sysroot', '-target', '-mcpu', '-I', '-L', '-F', '-rpath',
                           '-isystem', '-idirafter', '-iframework', '-framework', '-x', '-z'):
                argument = next(tokens, None)
                if argument is None:
                    raise PackageBuildError(f'missing {token} argument')
                flags.append(argument)
                if token == '--dep':
                    imports.append(argument)
            elif token.startswith('-M'):
                name, separator, path = token[2:].partition('=')
                if not (name and separator and path):
                    raise PackageBuildError('missing module root source')
                modules.append((name, (directory / path).resolve(), tuple(imports)))
                imports.clear()
        if imports or not modules or modules[0][0] != 'root':
            raise PackageBuildError('test invocation lacks a complete root module graph')
        builds.append(TestInvocation(tuple(flags), tuple(modules)))
    if len(builds) != int(counts[0]):
        raise PackageBuildError('incomplete configured test invocations')
    return builds

