import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def answer(command: list[str]) -> int:
    run = subprocess.run([*command, '--ownership-probe'], capture_output=True, text=True, check=True)
    roots = [
        record for line in run.stderr.splitlines() if line.startswith('{')
        if (record := json.loads(line)).get('name') == 'input.answer'
    ]
    (root,) = roots
    (value,) = [
        operand['constant'] for instruction in root['body'] for operand in instruction['operands']
        if type(operand.get('constant')) is int
    ]
    return value


def check(zig: Path, work: Path) -> None:
    source = work / 'input.zig'
    source.write_text('export fn answer() u8 { return 41; }\n')
    cache = work / 'local'
    cmd = [
        str(zig), 'build-obj', '-target', 'x86_64-linux', '-O', 'Debug', '-fno-llvm',
        '-fno-emit-bin', '-fno-incremental', '--cache-dir', str(cache),
        '--global-cache-dir', str(work / 'global'), str(source),
    ]
    subprocess.run(cmd, check=True)
    if not any(path.is_file() for path in (cache / 'z').iterdir()):
        raise ValueError('ordinary compilation failed to populate the ZIR cache')
    before = answer(cmd)
    stat = source.stat()
    source.write_text('export fn answer() u8 { return 42; }\n')
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    after_stat = source.stat()
    if (stat.st_size, stat.st_ino, stat.st_mtime_ns) != (after_stat.st_size, after_stat.st_ino, after_stat.st_mtime_ns):
        raise ValueError('source metadata changed during the fixture')
    after = answer(cmd)
    print(f'warm ZIR cache: before={before} after={after}')
    if (before, after) != (41, 42):
        raise ValueError('probe did not analyze the current source bytes')


if __name__ == '__main__':
    scratch = Path(__file__).resolve().parents[4] / '.work' / 'tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch, prefix='ownership-inputs-') as folder:
        check(Path(sys.argv[1]).resolve(strict=True), Path(folder))
