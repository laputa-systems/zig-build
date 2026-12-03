from collections.abc import Iterable, Iterator
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from check_compiler_export import command
from checker import Checker, State, structured_contract
from parser import Instruction
from structured import read_export, select_roots


def instructions(body: Iterable[Instruction]) -> Iterator[Instruction]:
    for node in body:
        yield node
        for arm in node.arms:
            yield from instructions(arm)


def check_pair(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    source_bytes = source.read_bytes()
    for name, line, cleanup_line, verdict in (('live', 11, 6, 'accepted'), ('stale', 21, 17, 'rejected')):
        offset = source_bytes.index(f'export fn {name}('.encode())
        declaration = f'root:{source.name}::@{offset}'
        (root,) = [key for key, (body,) in functions.items() if body.declaration == declaration]
        releases = []
        cleanups = []
        for node in instructions(functions[root][0].body):
            if node.tag != 'call' or not node.operands or node.operands[0].kind != 'function':
                continue
            callee = functions[node.operands[0].value][0]
            contract = structured_contract(callee, node.result_type, functions)
            if contract and contract[1] == 'free-one':
                releases.append(node.source)
            if contract and contract[1] == 'allocator-deinit':
                cleanups.append(node.source)
        if not cleanups or any(site is None or not site.cleanup or
                               (site.file, site.line, site.column) != (f'root:{source.name}', cleanup_line, 27)
                               for site in cleanups):
            raise ValueError(f'{name} lost its deferred allocator cleanup site')
        if len(releases) != 1 or releases[0] is None:
            raise ValueError(f'{name} must call one reviewed deallocation inside release')
        release = releases[0]
        if ((release.file, release.line, release.column) != ('root:inline_release.zig', 4, 22)
                or not any(site.file == f'root:{source.name}' and site.line == line for site in release.inline_calls)):
            raise ValueError(f'{name} lost its inline deallocation site: {release}')

        result = Checker(functions, [], lambda _: '', False, alternatives=4).check(root)
        if result['verdict'] != verdict or result['unproven']:
            raise ValueError(f'{name}: {result}')
        if name == 'stale':
            ((rule, borrow, invalidated, used),) = result['violations']
            if (rule != 'R1' or borrow[:3] != (19, 34, f'root:{source.name}')
                    or invalidated[:3] != (4, 22, 'root:inline_release.zig')
                    or used != (22, 16, f'root:{source.name}', '', 22, 18)
                    or len(invalidated) < 4 or f'inline at root:{source.name}:21:' not in invalidated[3]):
                raise ValueError(f'stale has the wrong R1 diagnostic: {result["violations"]}')
        print(f'{name}: {verdict}', flush=True)


def check_provider(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    addresses = [node for bodies in functions.values() for fn in bodies for node in instructions(fn.body)
                 if node.tag == 'ret_addr']
    if not addresses or any(node.operands != () or node.result_type != 'usize' for node in addresses):
        raise ValueError('return address must export its usize result with zero operands')
    for name in ('checked', 'observed'):
        root, = select_roots(functions, source, f'export fn {name}('.encode())
        for strict in (False, True):
            checker = Checker(functions, [], lambda _: '', strict)
            result = checker.check(root)
            if 'std:mem/Allocator.zig::@6009' in result['contracts'] or result['verdict'] == 'rejected':
                raise ValueError(f'{name}: unchecked allocation promise or spurious diagnostic: {result}')
            if result['verdict'] == 'accepted':
                exits, errors = checker.function(functions[root][0], State(), [], root)
                if errors or not exits or any(value.poison or value.constant != 1 for _, value in exits):
                    raise ValueError(f'{name}: callback must write one before returning null')
    print('custom allocation callback requires its own effect proof', flush=True)


def main() -> None:
    compiler = Path(sys.argv[1]).resolve(strict=True)
    fixtures = Path(__file__).resolve().with_name('regressions')
    scratch = fixtures.parents[3] / '.work/tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch, prefix='allocator-export-') as path:
        for strip in (False, True):
            work = Path(path) / str(strip)
            work.mkdir()
            print(f'strip={strip}', flush=True)
            for filename, check in (('export_pair.zig', check_pair), ('allocator_provider.zig', check_provider)):
                source = fixtures / filename
                stream = work / 'facts.jsonl'
                with stream.open('wb') as output:
                    subprocess.run(command(compiler, source, work, strip=strip), cwd=work,
                                   stdout=output, check=True, timeout=120)
                check(stream, source)


if __name__ == '__main__':
    main()
