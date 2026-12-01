from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from checker import Checker
from check_compiler_export import command
from parser import Function
from structured import read_export


CASES = {
    'export_reified_types.zig': (
        ('reifiedEnums', (('useType', 2),)),
        ('reifiedContainers', (('useContainer', 4),)),
        ('anonymousStructs', (('useAnonymous', 3),)),
    ),
    'export_error_owners.zig': (
        ('errorOwners', (('first', 1), ('second', 1), ('consume', 2))),
        ('floatTypes', (('useFloat', 6),)),
    ),
}


def declaration_ids(functions: dict[str, list[Function]], source: Path, signature: bytes) -> set[str]:
    offset = source.read_bytes().index(signature)
    declaration = f'root:{source.name}::@{offset}'
    return {identity for identity, bodies in functions.items()
            if bodies[0].declaration == declaration}


def check_case(functions: dict[str, list[Function]], source: Path, root: str,
               groups: tuple[tuple[str, int], ...], strip: bool) -> None:
    roots = declaration_ids(functions, source, f'export fn {root}('.encode())
    if len(roots) != 1:
        raise ValueError(f'{root}, strip={strip}: expected one root, got {len(roots)}')
    identity = next(iter(roots))
    expected = set()
    for name, count in groups:
        ids = declaration_ids(functions, source, f'noinline fn {name}('.encode())
        if len(ids) != count:
            raise ValueError(f'{name}, strip={strip}: expected {count} distinct IDs, got {len(ids)}')
        expected.update(ids)
    calls = [node.operands[0].value for node in functions[identity][0].body
             if node.tag == 'call' and node.operands]
    if len(calls) != len(expected) or set(calls) != expected:
        raise ValueError(f'{root}, strip={strip}: call targets {calls}, expected {expected}')
    result = Checker(functions, [], lambda _: '', False, alternatives=4).check(identity)
    if result['verdict'] != 'accepted' or result['unproven']:
        raise ValueError(f'{root}, strip={strip}: {result}')
    print(f'{source.name} strip={strip} {root}: accepted; {len(expected)} distinct call targets')


def main() -> None:
    compiler = Path(sys.argv[1]).resolve(strict=True)
    scratch = Path('.work/tmp').resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    fixtures = Path(__file__).with_name('regressions')
    with TemporaryDirectory(dir=scratch, prefix='identity-controls-') as directory:
        work = Path(directory)
        failures = []
        for filename, cases in CASES.items():
            source = (fixtures / filename).resolve(strict=True)
            for strip in (False, True):
                cache = work / filename / str(strip)
                result = subprocess.run(command(compiler, source, cache, strip=strip),
                                        cwd=work, capture_output=True, timeout=120)
                if result.returncode != 0:
                    raise RuntimeError(f'{filename}, strip={strip}: export failed: '
                                       f'{result.stderr.decode(errors="replace")}')
                stream = work / 'facts.jsonl'
                stream.write_bytes(result.stdout)
                functions, _ = read_export(stream)
                for root, groups in cases:
                    try:
                        check_case(functions, source, root, groups, strip)
                    except ValueError as error:
                        failures.append(str(error))
        if failures:
            raise ValueError('\n'.join(failures))


if __name__ == '__main__':
    main()
