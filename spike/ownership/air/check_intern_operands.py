from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from check_compiler_export import command
from checker import Checker, State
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
    matches = [node for node in body.body if node.tag == tag]
    if len(matches) != 1:
        raise ValueError(f'{body.declaration}: expected one {tag}, got {len(matches)}')
    node = matches[0]
    if node.result_type != result_type or node.operands != operands:
        raise ValueError(f'{body.declaration}: incorrect {tag}: {node}')
    return node


def check_return(body: Function, value: Instruction) -> None:
    matches = [node for node in body.body if node.tag in ('ret', 'ret_safe')]
    if len(matches) != 1 or matches[0].operands != (Operand('ref', value.number),):
        raise ValueError(f'{body.declaration}: return does not use {value.tag}')


def check_functions(functions: dict[str, list[Function]], source: Path) -> None:
    for name, tag, types, result in (
        ('widen', 'int_cast', ('u8',), 'u64'),
        ('narrow', 'int_cast_safe', ('u16',), 'u8'),
        ('maximum', 'max', ('usize', 'usize'), 'usize'),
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
    body = function(functions, source, 'view')
    args = [node for node in body.body if node.tag == 'arg']
    if tuple(arg.result_type for arg in args) != ('[*]u8', 'usize', 'usize'):
        raise ValueError('view: incorrect argument types')
    pointer = instruction(body, 'ptr_add', '[*]u8', tuple(Operand('ref', arg.number) for arg in args[:2]))
    view = instruction(body, 'slice', '[]u8', (Operand('ref', pointer.number), Operand('ref', args[2].number)))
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
            print(f'strip={strip}: cast, max, bit-or, not, pointer, slice and loop sources verified')


if __name__ == '__main__':
    main()
