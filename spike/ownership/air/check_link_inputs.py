from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker
from structured import read_export, select_roots


def main(compiler: Path) -> None:
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
        work = Path(directory)
        caller = work / 'caller.zig'
        caller.write_text('extern fn number() c_int;\nexport fn caller() c_int { return number(); }\n')
        provider = work / 'provider.zig'
        obj = work / 'number.o'
        stream, errors = work / 'facts', work / 'errors'
        observations: list[tuple[bytes, str]] = []
        for index, value in enumerate((41, 41, 42)):
            provider.write_text(f'export fn number() c_int {{ return {value}; }}\n')
            status, _, _ = run_measured([str(compiler), 'build-obj', str(provider), '-target', 'x86_64-linux',
                                         '-O', 'ReleaseSmall', '-fstrip', '-fno-llvm', f'-femit-bin={obj}',
                                         '--cache-dir', str(work / 'provider-cache')], work / 'output', errors, work)
            if status:
                raise ValueError(errors.read_text(errors='replace'))
            argv = command(compiler, caller, work / str(index), strip=True)
            argv[1] = 'build-lib'
            status, _, _ = run_measured([*argv, str(obj)], stream, errors, work)
            if status:
                raise ValueError(errors.read_text(errors='replace'))
            functions, _ = read_export(stream)
            root, = select_roots(functions, caller, b'export fn caller(')
            result = Checker(functions, [], lambda _: '').check(root)
            if result['verdict'] != 'unproven' or 'undeclared-external' not in result['unproven']:
                raise ValueError('linking an object granted its caller an ownership contract')
            with stream.open() as lines:
                digest = json.loads(next(lines))['inputs_sha256']
            observations.append((obj.read_bytes(), digest))
        first, repeated, changed = observations
        if first != repeated or first[0] == changed[0] or first[1] == changed[1]:
            raise ValueError('ownership input digest did not track the linked object bytes across fresh caches')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
