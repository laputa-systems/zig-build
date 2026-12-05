from collections.abc import Iterator
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker
from parser import Instruction, Operand
from structured import read_export, select_roots
from structured_corpus import compile_export


def instructions(body: list[Instruction]) -> Iterator[Instruction]:
    for node in body:
        yield node
        for arm in node.arms:
            yield from instructions(arm)


def check(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    for name, tag, success, failure in (('strong', 'cmpxchg_strong', 'acq_rel', 'acquire'),
                                       ('weak', 'cmpxchg_weak', 'acquire', 'monotonic'),
                                       ('shared', 'cmpxchg_strong', 'seq_cst', 'seq_cst')):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        nodes = {node.number: node for node in instructions(functions[root][0].body)}
        operation, = (node for node in nodes.values() if node.tag == tag)
        if (operation.atomic_order is None or (operation.atomic_order.success, operation.atomic_order.failure) != (success, failure)
                or operation.result_type != '?u32' or not operation.operands or len(operation.operands) != 3):
            raise ValueError(f'{name}: compare-exchange lost its orders, result type or operands')
        cell, expected, replacement = operation.operands
        if (cell.kind != 'ref' or not isinstance(cell.value, str) or nodes[cell.value].result_type != '*u32'
                or expected != Operand('constant', 7, 'u32') or replacement != Operand('constant', 11, 'u32')):
            raise ValueError(f'{name}: expected the cell address, expected value 7 and replacement 11')
        if name == 'shared':
            for strict in (False, True):
                result = Checker(functions, [], lambda _: '', strict).check(root)
                if result['verdict'] != 'unproven':
                    raise ValueError('a caller-provided address needs evidence about concurrent access')


def main(compiler: Path) -> None:
    source = Path(__file__).with_name('regressions').resolve() / 'compare_exchange.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, {}, Path(directory), strip)
            check(stream, source)
        print(f'strip={strip}: compare-exchange operands and orders matched', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
