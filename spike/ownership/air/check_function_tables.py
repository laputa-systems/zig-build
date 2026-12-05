from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker
from parser import FunctionTable
from structured import read_export, select_roots


def observe(compiler: Path, source: Path, work: Path, strip: bool) -> None:
    stream = work / 'facts.jsonl'
    errors = work / 'stderr'
    argv = command(compiler, source, work / 'cache', strip=strip)
    status, _, _ = run_measured(argv, stream, errors, work)
    if status:
        raise RuntimeError(errors.read_text(errors='replace'))
    functions, _ = read_export(stream)
    for name, targets in (('original', ('keep', 'increment')), ('swapped', ('increment', 'keep')),
                          ('mismatched', ())):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        tables = [operand.value for node in functions[root][0].body for operand in node.operands or ()
                  if isinstance(operand.value, FunctionTable)]
        result = Checker(functions, [], lambda _: '').check(root)
        if not targets:
            if tables or result['verdict'] != 'unproven':
                raise ValueError(f'{name}: incompatible callback acquired a target')
            continue
        if len(tables) != 1 or result['verdict'] != 'accepted':
            raise ValueError(f'{name}: expected one returned table, got {tables!r} and {result["verdict"]}')
        table = tables[0]
        expected = [select_roots(functions, source, f'fn {target}('.encode())[0] for target in targets]
        if [field.target for field in table.fields] != expected:
            raise ValueError(f'{name}: callback targets disagree with the initializer')
        if table.pointer_type != '*const function_table.Actions' or any(
                field.pointer_type != '*const fn (u32) u32' for field in table.fields):
            raise ValueError(f'{name}: incorrect function table types')

    for name, target in (('known', 'keep'), ('reordered', 'increment'), ('unknown', None),
                         ('incompatible', None), ('reinterpreted', None), ('selected', None)):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        for strict in (False, True):
            result = Checker(functions, [], lambda _: '', strict=strict).check(root)
            reached = {functions[key][0].binding.qualified_name for key in result['interpreted_instances']}
            callbacks = reached & {'function_table.keep', 'function_table.increment', 'function_table.wide'}
            if target:
                if result['verdict'] != 'accepted' or callbacks != {'function_table.' + target}:
                    raise ValueError(f'{name}: callback interpretation disagrees with provider: {result}')
            elif callbacks or 'unresolved-callee' not in result['unproven']:
                raise ValueError(f'{name}: unproven provider acquired a target: {result}')


def main(compiler: Path) -> None:
    source = Path(__file__).resolve().with_name('regressions') / 'function_table.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            observe(compiler, source, Path(directory), strip)
        print(f'strip={strip}: table order, target identity, signature and cast control verified')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
