from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, State, Value
from parser import FunctionTable
from structured import read_export, select_roots
from structured_corpus import compile_export


def check(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    for name, fixed in (('fixedProvider', True), ('mutableProvider', False)):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        store, = (node for node in functions[root][0].body if node.tag in ('store', 'store_safe'))
        operand = store.operands[1]
        declaration = 'root:named_table.zig::@' + str(source.read_bytes().index(
            b'const fixed:' if fixed else b'var replaceable:'))
        if not fixed:
            if operand.kind != 'static_address' or operand.value != declaration:
                raise ValueError('mutable table must preserve its address and runtime contents')
            continue
        table = operand.value
        if not isinstance(table, FunctionTable) or table.declaration != declaration:
            raise ValueError('immutable table lost its declaration or callbacks')
        if table.pointer_type != '*const named_table.Actions':
            raise ValueError('immutable table lost its pointer type')
        targets = tuple(select_roots(functions, source, f'fn {method}('.encode())[0] for method in ('toggle', 'keep'))
        if tuple(field.target for field in table.fields) != targets or any(
                field.pointer_type != '*const fn (u32) u32' for field in table.fields):
            raise ValueError('immutable table callbacks disagree with their declared order or types')

    root, = select_roots(functions, source, b'export fn observeFixed(')
    toggle, = select_roots(functions, source, b'fn toggle(')
    for strict in (False, True):
        checker = Checker(functions, [], lambda _: '', strict)
        checker.active = [root]
        exits, errors = checker.function(functions[root][0], State(), [Value(constant=5)], root)
        if (errors or checker.violations or checker.unproven or toggle not in checker.interpreted_instances
                or not exits or any(value.poison or value.constant != 6 for _, value in exits)):
            raise ValueError(f'named table failed to call toggle: {checker.unproven}')


def main(compiler: Path) -> None:
    source = Path(__file__).with_name('regressions').resolve() / 'named_table.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, {}, Path(directory), strip)
            check(stream, source)
        print(f'strip={strip}: named immutable and mutable table bindings verified', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
