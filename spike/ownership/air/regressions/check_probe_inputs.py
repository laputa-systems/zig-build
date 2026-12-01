from collections.abc import Iterator
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile


def command(zig: Path, source: Path) -> list[str]:
    return [
        str(zig), 'build-obj', '-target', 'x86_64-linux', '-O', 'Debug', '-fno-llvm',
        '-fno-emit-bin', '-fno-incremental', '--cache-dir', str(source.parent / 'local'),
        '--global-cache-dir', str(source.parent / 'global'), str(source),
    ]


def records(stderr: str) -> list[dict]:
    return [json.loads(line) for line in stderr.splitlines() if line.startswith('{')]


def answer(probe_records: list[dict]) -> int:
    (root,) = [record for record in probe_records if record.get('name') == 'input.answer']
    (value,) = [
        operand['constant'] for instruction in root['body'] for operand in instruction['operands']
        if type(operand.get('constant')) is int
    ]
    return value


def inventory(probe_records: list[dict]) -> tuple[str, str]:
    (entry,) = [record for record in probe_records if record.get('kind') == 'ownership-input-inventory']
    if entry.get('complete') is not False or entry.get('scope') != 'content-only':
        raise ValueError('inventory record must identify its diagnostic scope')
    content, configuration = (entry[key] for key in ('sha256', 'module_configuration_sha256'))
    if not all(re.fullmatch(r'[0-9a-f]{64}', value) for value in (content, configuration)):
        raise ValueError('inventory returned an invalid digest')
    return content, configuration


def check_fresh_source(zig: Path, work: Path) -> None:
    work.mkdir()
    source = work / 'input.zig'
    source.write_text('export fn answer() u8 { return 41; }\n')
    cache = work / 'local'
    cmd = command(zig, source)
    probe = [*cmd, '--ownership-probe']
    subprocess.run(cmd, check=True)
    if not any(path.is_file() for path in (cache / 'z').iterdir()):
        raise ValueError('ordinary compilation failed to populate the ZIR cache')
    before_records = records(subprocess.run(probe, capture_output=True, text=True, check=True).stderr)
    stat = source.stat()
    source.write_text('export fn answer() u8 { return 42; }\n')
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    after_stat = source.stat()
    if (stat.st_size, stat.st_ino, stat.st_mtime_ns) != (after_stat.st_size, after_stat.st_ino, after_stat.st_mtime_ns):
        raise ValueError('source metadata changed during the fixture')
    after_records = records(subprocess.run(probe, capture_output=True, text=True, check=True).stderr)
    before, after = answer(before_records), answer(after_records)
    print(f'warm ZIR cache: before={before} after={after}')
    if (before, after) != (41, 42):
        raise ValueError('probe did not analyze the current source bytes')
    previous_content, previous_config = inventory(before_records)
    content, configuration = inventory(after_records)
    if content == previous_content or configuration != previous_config:
        raise ValueError('inventory did not isolate the changed source bytes')


def check_inventory(zig: Path, first: Path, relocated: Path) -> None:
    for folder in (first, relocated):
        folder.mkdir()
        (folder / 'input.zig').write_text('export fn answer() u8 { return @embedFile("data")[0]; }\n')
        (folder / 'data').write_bytes(b'A\x00')

    def observe(folder: Path, *options: str) -> tuple[str, str, int]:
        run = subprocess.run([*command(zig, folder / 'input.zig'), '--ownership-probe', *options],
                             capture_output=True, text=True, check=True)
        probe_records = records(run.stderr)
        content, configuration = inventory(probe_records)
        return content, configuration, answer(probe_records)

    original = observe(first)
    if observe(first) != original or observe(relocated) != original or original[2] != ord('A'):
        raise ValueError('inventory changed across identical source trees')
    if observe(first, '-fstrip')[1] == original[1]:
        raise ValueError('module configuration did not reflect strip')
    (first / 'data').write_bytes(b'A\x01')
    changed = observe(first)
    if changed[0] == original[0] or changed[1:] != original[1:]:
        raise ValueError('inventory missed the changed unused byte in @embedFile')

    source = first / 'input.zig'
    source.write_text('export fn answer() u8 { return missing; }\n')
    failed = subprocess.run([*command(zig, source), '--ownership-probe'], capture_output=True, text=True)
    if failed.returncode != 1 or any(record.get('kind') == 'ownership-input-inventory'
                                     for record in records(failed.stderr)):
        raise ValueError('Sema failure produced a diagnostic inventory')
    print('input inventory passed repeat, relocation, embed, option and error checks')


def instructions(body: list[dict]) -> Iterator[dict]:
    for instruction in body:
        yield instruction
        for arm in instruction['arms']:
            yield from instructions(arm)


def check_inline_frames(zig: Path, work: Path) -> None:
    work.mkdir()
    source = work / 'export_frames.zig'
    source.write_bytes(Path(__file__).with_name(source.name).read_bytes())
    for mode in ('-fno-strip', '-fstrip'):
        run = subprocess.run([*command(zig, source), '--ownership-probe', mode],
                             capture_output=True, text=True, check=True)
        (root,) = [record for record in records(run.stderr) if record.get('name') == 'export_frames.inspect']
        (load,) = [node for node in instructions(root['body'])
                   if node['tag'] == 'load' and node['result_type'] == 'u8']
        location = load['source']
        if location['line'] != 2 or [site['line'] for site in location['context']['inline_calls']] != [6, 10]:
            raise ValueError(f'inline source stack was incomplete under {mode}')
    print('nested inline source spans passed debug and stripped checks')


if __name__ == '__main__':
    scratch = Path(__file__).resolve().parents[4] / '.work' / 'tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch, prefix='ownership-inputs-') as folder:
        compiler = Path(sys.argv[1]).resolve(strict=True)
        work = Path(folder)
        check_fresh_source(compiler, work / 'warm')
        check_inventory(compiler, work / 'first', work / 'relocated')
        check_inline_frames(compiler, work / 'frames')
