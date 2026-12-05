import dataclasses
import hashlib
import re
import sys
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'air'))

from parser import Function
from structured import read_export

PLAIN = re.compile(rb'[\x20\x21\x23-\x5b\x5d-\x7e]*')


def text(value: str) -> bytes:
    data = value.encode('utf-8', 'surrogatepass')
    if PLAIN.fullmatch(data):
        return b'"' + data + b'"'
    return b'"' + b''.join(bytes((byte,)) if PLAIN.fullmatch(bytes((byte,))) else b'\\x%02x' % byte for byte in data) + b'"'


def lines(path: bytes, value: object) -> Iterator[bytes]:
    if value is None:
        yield path + b' null\n'
    elif value is True:
        yield path + b' true\n'
    elif value is False:
        yield path + b' false\n'
    elif type(value) is int:
        yield path + b' ' + str(value).encode() + b'\n'
    elif type(value) is str:
        yield path + b' ' + text(value) + b'\n'
    elif type(value) in (list, tuple):
        yield path + b'# ' + str(len(value)).encode() + b'\n'
        for index, item in enumerate(value):
            yield from lines(path + b'[' + str(index).encode() + b']', item)
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        for field in dataclasses.fields(value):
            yield from lines(path + b'.' + field.name.encode(), getattr(value, field.name))
    else:
        raise TypeError(f'{path.decode()}: no canonical form for {type(value).__name__}')


def function_block(name: str, entries: list[Function]) -> bytes:
    block = [b'function ' + name.encode('ascii') + b'\n', b'entries# ' + str(len(entries)).encode() + b'\n']
    for index, entry in enumerate(entries):
        block.extend(lines(b'[' + str(index).encode() + b']', entry))
    return b''.join(block)


def header(functions: dict[str, list[Function]], export_sha256: str) -> bytes:
    return b'export_sha256 ' + text(export_sha256) + b'\nfunctions# ' + str(len(functions)).encode() + b'\n'


def blocks(functions: dict[str, list[Function]]) -> Iterator[tuple[str, bytes]]:
    for name in sorted(functions):
        yield name, function_block(name, functions[name])


def facts_digest(functions: dict[str, list[Function]], export_sha256: str) -> tuple[str, list[tuple[str, str]]]:
    total = hashlib.sha256(header(functions, export_sha256))
    per_function = []
    for name, block in blocks(functions):
        total.update(block)
        per_function.append((name, hashlib.sha256(block).hexdigest()))
    return total.hexdigest(), per_function


def main(argv: list[str]) -> int:
    modes = [argument for argument in argv if argument.startswith('--')]
    paths = [argument for argument in argv if not argument.startswith('--')]
    if len(paths) != 1 or len(modes) > 1 or modes and modes[0] not in ('--canonical', '--functions') and not modes[0].startswith('--function='):
        print('usage: facts_digest.py [--canonical | --functions | --function=NAME] EXPORT', file=sys.stderr)
        return 2
    functions, export_sha256 = read_export(paths[0])
    out = sys.stdout.buffer
    mode = modes[0] if modes else ''
    if mode == '--canonical':
        out.write(header(functions, export_sha256))
        for _, block in blocks(functions):
            out.write(block)
    elif mode.startswith('--function='):
        name = mode.removeprefix('--function=')
        if name not in functions:
            print(f'no function {name}', file=sys.stderr)
            return 2
        out.write(function_block(name, functions[name]))
    else:
        digest, per_function = facts_digest(functions, export_sha256)
        out.write(f'facts {digest}\n'.encode())
        if mode == '--functions':
            out.write(''.join(f'function {name} {value}\n' for name, value in per_function).encode())
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
