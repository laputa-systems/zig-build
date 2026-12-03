from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from check_compiler_export import command
from checker import Checker, State, Value
from parser import Function, Instruction, Operand
from structured import read_export


def function(functions: dict[str, list[Function]], source: Path, name: str) -> Function:
    offset = source.read_bytes().index(f'noinline fn {name}('.encode())
    declaration = f'root:{source.name}::@{offset}'
    matches = [body[0] for body in functions.values() if body[0].declaration == declaration]
    if len(matches) != 1:
        raise ValueError(f'{name}: expected one function, got {len(matches)}')
    return matches[0]


def instruction(body: Function, tag: str, result_type: str, operands: tuple[Operand, ...]) -> Instruction:
    matches = [node for node in body.body
               if node.tag == tag and node.result_type == result_type and node.operands == operands]
    if len(matches) != 1:
        observed = [node for node in body.body if node.tag == tag]
        raise ValueError(f'{body.declaration}: expected one {tag} with {result_type} {operands}; got {observed}')
    return matches[0]


def check_return(body: Function, value: Instruction) -> None:
    matches = [node for node in body.body if node.tag in ('ret', 'ret_safe')]
    if len(matches) != 1 or matches[0].operands != (Operand('ref', value.number),):
        raise ValueError(f'{body.declaration}: return does not use {value.tag}')


def check_functions(functions: dict[str, list[Function]], source: Path) -> None:
    for name, tag, types, result in (
        ('widen', 'int_cast_safe', ('u8',), 'u64'),
        ('narrow', 'int_cast_safe', ('u16',), 'u8'),
        ('masked', 'bit_and', ('usize', 'usize'), 'usize'),
        ('either', 'bit_or', ('u8', 'u8'), 'u8'),
        ('invert', 'not', ('bool',), 'bool'),
    ):
        body = function(functions, source, name)
        args = [node for node in body.body if node.tag == 'arg']
        if tuple(arg.result_type for arg in args) != types:
            raise ValueError(f'{name}: incorrect argument types')
        op = instruction(body, tag, result, tuple(Operand('ref', arg.number) for arg in args))
        check_return(body, op)
        if tag == 'not':
            line = next(i for i, text in enumerate(source.read_text().splitlines(), 1) if text.strip() == 'return !value;')
            if op.source is None or op.source.file != f'root:{source.name}' or op.source.line != line:
                raise ValueError(f'{name}: incorrect not source: {op.source}')
    body = function(functions, source, 'isReady')
    argument, = (node for node in body.body if node.tag == 'arg')
    enum_type = f'{source.stem}.Phase'
    phase = instruction(body, 'bit_cast_safe', enum_type, (Operand('ref', argument.number),))
    ready = instruction(body, 'cmp_eq', 'bool', (Operand('ref', phase.number), Operand('constant', 9, enum_type)))
    check_return(body, ready)
    if phase.integer_cast is not None:
        raise ValueError('isReady: exhaustive enum conversion requires a validity check')
    body = function(functions, source, 'roundTrip')
    for argument in (-32768, -1, 0, 32767):
        checker = Checker(functions, [], lambda _: '')
        checker.active = [body.name]
        returns, errors = checker.function(body, State(), [Value(constant=argument)], body.name)
        if [value.constant for _, value in returns] != [argument] or errors or checker.unproven or checker.violations:
            raise ValueError(f'roundTrip({argument}): signed enum backing value was lost')
    body = function(functions, source, 'classify')
    for argument, expected in ((-3, {17}), (3, {17}), (5, {33}), (6, {17}), (9, {17}),
                               (10, {33}), (42, {21}), (None, {17, 21, 33})):
        checker = Checker(functions, [], lambda _: '')
        checker.active = [body.name]
        returns, errors = checker.function(body, State(), [Value(constant=argument)], body.name)
        actual = {value.constant for _, value in returns}
        if actual != expected or errors or checker.unproven or checker.violations:
            raise ValueError(f'classify({argument}): expected {expected}, got {actual}, {checker.unproven}')
    body = function(functions, source, 'maximum')
    args = [node for node in body.body if node.tag == 'arg']
    if tuple(arg.result_type for arg in args) != ('usize', 'usize'):
        raise ValueError('maximum: incorrect argument types')
    left, right = (instruction(body, 'bit_cast', 'u64', (Operand('ref', arg.number),)) for arg in args)
    maximum = instruction(body, 'max', 'u64', (Operand('ref', left.number), Operand('ref', right.number)))
    converted = instruction(body, 'bit_cast', 'usize', (Operand('ref', maximum.number),))
    check_return(body, converted)

    narrow = function(functions, source, 'narrow')
    narrow_id = next(identity for identity, entries in functions.items() if entries[0] is narrow)
    offset = source.read_bytes().index(b'export fn operands(')
    declaration = f'root:{source.name}::@{offset}'
    roots = [entries[0] for entries in functions.values() if entries[0].declaration == declaration]
    if len(roots) != 1:
        raise ValueError('operands: expected one exported function')
    root = roots[0]
    args = [node for node in root.body if node.tag == 'arg']
    if len(args) != 7 or args[5].result_type != 'u16':
        raise ValueError('operands: incorrect argument types')
    call = instruction(root, 'call', 'u8', (Operand('function', narrow_id), Operand('ref', args[5].number)))
    widened = instruction(root, 'int_cast', 'usize', (Operand('ref', call.number),))
    if not any(node.tag == 'add_wrap' and node.operands is not None
               and Operand('ref', widened.number) in node.operands for node in root.body):
        raise ValueError('operands: widened result is not used by addition')

    body = function(functions, source, 'view')
    args = [node for node in body.body if node.tag == 'arg']
    if tuple(arg.result_type for arg in args) != ('[*]u8', 'usize', 'usize'):
        raise ValueError('view: incorrect argument types')
    pointer = instruction(body, 'ptr_add', '[*]u8', tuple(Operand('ref', arg.number) for arg in args[:2]))
    stores = [node for node in body.body if node.tag in ('store', 'store_safe') and node.operands is not None
              and len(node.operands) == 2 and node.operands[1] == Operand('ref', pointer.number)]
    if len(stores) != 1 or stores[0].operands[0].kind != 'ref':
        raise ValueError('view: pointer is not stored into one temporary')
    temporary = stores[0].operands[0]
    const_ptr = instruction(body, 'ptr_cast', '*const [*]u8', (temporary,))
    loaded = instruction(body, 'load', '[*]u8', (Operand('ref', const_ptr.number),))
    zero = Operand('constant', 0, 'usize')
    base = instruction(body, 'ptr_add', '[*]u8', (Operand('ref', loaded.number), zero))
    length = instruction(body, 'sub', 'usize', (Operand('ref', args[2].number), zero))
    view = instruction(body, 'slice', '[]u8', (Operand('ref', base.number), Operand('ref', length.number)))
    check_return(body, view)
    body = function(functions, source, 'sumSlice')
    line = next(i for i, text in enumerate(source.read_text().splitlines(), 1) if text.strip() == 'for (values) |value| {')
    counters = [node for node in body.body if node.tag == 'alloc' and node.result_type == '*usize'
                and node.source is not None and node.source.file == f'root:{source.name}' and node.source.line == line]
    if len(counters) != 1:
        raise ValueError(f'sumSlice: expected one loop counter at line {line}, got {counters}')
    stores = [node for node in body.body if node.tag in ('store', 'store_safe')
              and node.operands == (Operand('ref', counters[0].number), Operand('constant', 0, 'usize'))
              and node.source is not None and node.source.file == f'root:{source.name}' and node.source.line == line]
    if len(stores) != 1:
        raise ValueError(f'sumSlice: expected one loop counter initialization at line {line}, got {stores}')


def check_unrelated_missing_source() -> None:
    checker = Checker({}, [], lambda _: '')
    state = State()
    checker.instruction(state, Instruction('0', 'alloc', '', [], operands=(), result_type='*usize'), 'negative', 1)
    if 'missing-source' not in checker.unproven:
        raise ValueError('source-less unrelated allocation was not marked unproven')
    checker.unproven.clear()
    store = Instruction('1', 'store_safe', '', [], operands=(Operand('ref', '0'), Operand('constant', 0, 'usize')))
    checker.instruction(state, store, 'negative', 1)
    if 'missing-source' not in checker.unproven:
        raise ValueError('source-less unrelated store was not marked unproven')


def main() -> None:
    compiler = Path(sys.argv[1]).resolve(strict=True)
    source = (Path(__file__).with_name('regressions') / 'export_intern_operands.zig').resolve(strict=True)
    scratch = Path('.work/tmp').resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    check_unrelated_missing_source()
    with TemporaryDirectory(dir=scratch, prefix='intern-operands-') as directory:
        work = Path(directory)
        for strip in (False, True):
            result = subprocess.run(command(compiler, source, work / str(strip), strip=strip),
                                    cwd=work, capture_output=True, timeout=120)
            if result.returncode:
                raise RuntimeError(result.stderr.decode(errors='replace'))
            stream = work / 'facts.jsonl'
            stream.write_bytes(result.stdout)
            functions, _ = read_export(stream)
            check_functions(functions, source)
            print(f'strip={strip}: cast, enum, switch, max, bit-or, not, pointer, slice and loop sources verified')


if __name__ == '__main__':
    main()
