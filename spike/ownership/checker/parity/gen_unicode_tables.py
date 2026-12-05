import re
import sys
import unicodedata
from collections.abc import Callable
from pathlib import Path

OUTPUT = Path(__file__).resolve().parents[1] / 'facts' / 'unicode_tables.zig'
WORD = re.compile(r'\w')
DIGIT = re.compile(r'\d')


def ranges(member: Callable[[str], bool]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for point in range(0x110000):
        if not member(chr(point)):
            continue
        if result and result[-1][1] == point - 1:
            result[-1] = (result[-1][0], point)
        else:
            result.append((point, point))
    return result


def table(name: str, entries: list[tuple[int, int]]) -> str:
    rows = ''.join(f'    .{{ 0x{low:x}, 0x{high:x} }},\n' for low, high in entries)
    return f'pub const {name} = [_][2]u21{{\n{rows}}};\n'


def render() -> str:
    return (f'pub const unicode_version = "{unicodedata.unidata_version}";\n\n'
            + table('word', ranges(lambda char: WORD.match(char) is not None)) + '\n'
            + table('space', ranges(str.isspace)) + '\n'
            + table('digit', ranges(lambda char: DIGIT.match(char) is not None)))


def main(argv: list[str]) -> int:
    expected = render()
    if argv == ['--check']:
        if OUTPUT.read_text() != expected:
            print(f'{OUTPUT} is stale for Python {sys.version.split()[0]}', file=sys.stderr)
            return 1
        return 0
    if argv:
        print('usage: gen_unicode_tables.py [--check]', file=sys.stderr)
        return 2
    OUTPUT.write_text(expected)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
