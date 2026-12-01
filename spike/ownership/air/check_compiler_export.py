import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from checker import Checker
from structured import read_export


def command(zig: Path, source: Path, cache: Path, *, strip: bool,
            force_error_tracing: bool = False) -> list[str]:
    return [
        str(zig), 'build-obj', '-target', 'x86_64-linux', '-O', 'Debug', '-fno-llvm',
        '-fno-emit-bin', '-fno-incremental', '--ownership-export',
        '-fstrip' if strip else '-fno-strip',
        *(['-ferror-tracing'] if force_error_tracing else []),
        '--cache-dir', str(cache / 'local'), '--global-cache-dir', str(cache / 'global'),
        str(source),
    ]


def check_stream(work: Path, compiler: Path, source: Path, *, strip: bool,
                 force_error_tracing: bool) -> None:
    outputs = []
    for cache in ('first', 'second'):
        argv = command(compiler, source, work / cache, strip=strip,
                       force_error_tracing=force_error_tracing)
        outputs.append(subprocess.run(argv, cwd=work, stdout=subprocess.PIPE, check=True).stdout)
    if outputs[0] != outputs[1]:
        raise ValueError('ownership export changed across fresh caches')
    stream = work / 'facts.jsonl'
    stream.write_bytes(outputs[0])
    functions, _ = read_export(stream)
    has_trace = any(node.origin == 'error_trace_bookkeeping'
                    for bodies in functions.values() for function in bodies for node in function.body)
    if has_trace != (force_error_tracing or not strip):
        raise ValueError(f'unexpected error-trace bookkeeping origin: strip={strip}, '
                         f'force_error_tracing={force_error_tracing}, has_trace={has_trace}')
    metadata = json.loads(outputs[0].split(b'\n', 1)[0])
    with compiler.open('rb') as binary:
        compiler_digest = hashlib.file_digest(binary, 'sha256').hexdigest()
    if metadata['compiler_build_id'] != compiler_digest:
        raise ValueError('ownership header does not identify the invoked compiler')
    if metadata['strip'] != strip:
        raise ValueError('ownership header does not identify the strip option')

    declaration_prefix = f'root:{source.name}::@'
    source_bytes = source.read_bytes()
    cases = (
        ('live', 'accepted', b'noinline fn tagged('),
        ('escape', 'rejected', None),
        ('wide', 'accepted', b'noinline fn fromSized('),
        ('scoped', 'accepted', b'noinline fn value('),
        ('nested', 'accepted', b'noinline fn fromSignature('),
        ('callbacks', 'accepted', b'noinline fn fromCallback('),
        ('strings', 'accepted', b'noinline fn pick('),
        ('labels', 'accepted', b'noinline fn label('),
        ('abi', 'accepted', b'noinline fn fromAbi('),
        ('members', 'accepted', b'noinline fn fieldCount('),
        ('tags', 'accepted', b'noinline fn tagOf('),
        ('coerced', 'accepted', b'noinline fn handle('),
        ('emptyContext', 'accepted', b'noinline fn withEmpty('),
        ('sentinels', 'accepted', b'noinline fn fromSentinel('),
    )
    for name, verdict, generic_declaration in cases:
        offset = source_bytes.index(f'export fn {name}('.encode())
        (identity,) = [key for key, body in functions.items()
                       if body[0].declaration == f'{declaration_prefix}{offset}']
        result = Checker(functions, [], lambda _: '', False, alternatives=4).check(identity)
        if result['verdict'] != verdict or result['unproven']:
            raise ValueError(f'{name}, strip={strip}: {result}')
        if generic_declaration is not None:
            generic_offset = source_bytes.index(generic_declaration)
            specializations = {
                key for key, body in functions.items()
                if body[0].declaration == f'{declaration_prefix}{generic_offset}'
            }
            if len(specializations) != 2:
                raise ValueError('two specializations of one declaration must have distinct IDs')
            calls = [
                node.operands[0].value for node in functions[identity][0].body
                if node.tag == 'call' and node.operands
            ]
            if len(calls) != 2 or set(calls) != specializations:
                raise ValueError('direct calls do not identify the two specializations')
        elif result['violations'] != [
            ('R3', (14, 5, f'root:{source.name}'), (15, 5, f'root:{source.name}'),
             (15, 5, f'root:{source.name}')),
        ]:
            raise ValueError(f'escape source locations changed: {result["violations"]}')
        print(f'strip={strip} trace={has_trace} {name}: {verdict}')

    if (work / f'{source.stem}.o').exists():
        raise ValueError('-fno-emit-bin produced an object')


def main() -> None:
    compiler = Path(sys.argv[1]).resolve(strict=True)
    source = Path(__file__).with_name('regressions') / 'export_specializations.zig'
    source = source.resolve(strict=True)
    scratch = Path('.work/tmp').resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch, prefix='ownership-export-') as case:
        work = Path(case)
        for strip, force_error_tracing in ((False, False), (True, False), (True, True)):
            run = work / f'{strip}-{force_error_tracing}'
            run.mkdir()
            check_stream(run, compiler, source, strip=strip, force_error_tracing=force_error_tracing)
        failed = work / 'fail.zig'
        failed.write_text('comptime { @compileError("expected failure"); }\n')
        result = subprocess.run(command(compiler, failed, work / 'fail', strip=False),
                                cwd=work, capture_output=True)
        if result.returncode == 0 or result.stdout or b'expected failure' not in result.stderr:
            raise ValueError('failed compilation produced output or did not report its error')


if __name__ == '__main__':
    main()
