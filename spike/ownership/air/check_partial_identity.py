import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from checker import Checker
from check_compiler_export import command
from check_identity_controls import declaration_ids
from structured import read_export


def check_stream(stream: Path, source: Path, *, test: bool) -> None:
    functions, _ = read_export(stream)
    for marker, count, verdict in (
        (b'noinline fn biased(', 2, 'unproven'),
        (b'export fn mixed(', 1, 'unproven'),
        (b'export fn independent(', 1, 'accepted'),
        (b'export fn escape(', 1, 'rejected'),
    ):
        roots = declaration_ids(functions, source, marker)
        if len(roots) != count:
            raise ValueError(f'{marker!r}: expected {count} instances, got {len(roots)}')
        for root in roots:
            result = Checker(functions, [], lambda _: '', False).check(root)
            if functions[root][0].unsupported_identity != (marker == b'noinline fn biased('):
                raise ValueError(f'{marker!r}: unexpected identity status')
            if marker == b'export fn mixed(':
                callees = [node.operands[0] for node in functions[root][0].body
                           if node.tag.startswith('call') and node.operands]
                if len(callees) != 2 or any(target.kind != 'unsupported' for target in callees):
                    raise ValueError(f'{marker!r}: unexpected call targets {callees}')
            if verdict == 'rejected' and [item[0] for item in result['violations']] != ['R3']:
                raise ValueError(f'{marker!r}: {result}')
            if result['verdict'] != verdict:
                raise ValueError(f'{marker!r}: {result}')
    if test and not declaration_ids(functions, source, b'test "independent entry"'):
        raise ValueError('test declaration missing from root module')


def main(compiler: Path) -> None:
    source = Path(__file__).resolve().parent / 'regressions/export_partial_identity.zig'
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
        work = Path(directory)
        for test in (False, True):
            argv = command(compiler, source, work / str(test), strip=True)
            if test:
                argv[1:2] = ['test', '--test-no-exec']
            stream = work / 'export.jsonl'
            with stream.open('wb') as output:
                subprocess.run(argv, cwd=work, stdout=output, check=True, timeout=180)
            check_stream(stream, source, test=test)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
