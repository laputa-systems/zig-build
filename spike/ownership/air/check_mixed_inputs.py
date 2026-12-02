import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker
from structured import read_export, select_roots


def main(compiler: Path) -> None:
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as temp:
        work = Path(temp)
        source = work / 'entry.zig'
        source.write_text('extern fn number() c_int;\nexport fn caller() c_int { return number(); }\n')
        c_source = work / 'number.c'
        c_source.write_text('#include "number.h"\nint number(void) { return NUMBER; }\n')
        header = work / 'number.h'
        stream = work / 'facts'
        errors = work / 'errors'
        digests = []
        for index, value in enumerate((41, 41, 42)):
            header.write_text(f'#define NUMBER {value}\n')
            argv = command(compiler, source, work / str(index), strip=True)
            status, _, _ = run_measured([*argv, str(c_source)], stream, errors, work)
            if status:
                raise ValueError(errors.read_text(errors='replace'))
            functions, _ = read_export(stream)
            (root,) = select_roots(functions, source, b'export fn caller(')
            result = Checker(functions, [], lambda _: '', False).check(root)
            if result['verdict'] != 'unproven' or 'undeclared-external' not in result['unproven']:
                raise ValueError(f'uncontracted C call: {result}')
            with stream.open() as lines:
                digests.append(json.loads(next(lines))['inputs_sha256'])
        if digests[0] != digests[1] or digests[1] == digests[2]:
            raise ValueError(f'mixed input digest diverged on repeat or missed a header edit: {digests}')
        header.write_text('#error invalid input\n')
        status, _, _ = run_measured([*argv, str(c_source)], stream, errors, work)
        if not status or stream.stat().st_size:
            raise ValueError('invalid C input produced an ownership stream')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
