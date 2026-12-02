import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from capped_process import run_measured
from check_compiler_export import command
from checker import Checker
from parser import ExternalFunction
from structured import read_export, select_roots


def observe(compiler: Path, source: Path, work: Path) -> ExternalFunction:
    stream = work / 'external.jsonl'
    errors = work / 'stderr'
    argv = command(compiler, source, work / 'cache', strip=True)
    status, _, _ = run_measured([*argv, '-lc'], stream, errors, work)
    if status:
        raise RuntimeError(errors.read_text(errors='replace'))
    functions, _ = read_export(stream)
    (root,) = select_roots(functions, source, b'export fn destroy(')
    (call,) = (node for node in functions[root][0].body if node.tag == 'call')
    target = call.operands[0].value
    if not isinstance(target, ExternalFunction) or (target.library, target.symbol) != ('c', 'release'):
        raise ValueError(f'unexpected external callee {target!r}')
    result = Checker(functions, [], lambda _: '', False).check(root)
    if result['verdict'] != 'unproven' or 'undeclared-external' not in result['unproven']:
        raise ValueError(f'external call without a contract: {result}')
    (callback,) = select_roots(functions, source, b'export fn callback(')
    (local,) = select_roots(functions, source, b'noinline fn local(')
    (call,) = (node for node in functions[callback][0].body if node.tag == 'call')
    if (call.operands[0].kind, call.operands[0].value) != ('function', local):
        raise ValueError('a matching callback lost its noinline declaration')
    for marker in (b'export fn converted(', b'export fn castLocal('):
        (converted,) = select_roots(functions, source, marker)
        (call,) = (node for node in functions[converted][0].body if node.tag == 'call')
        operand = call.operands[0]
        if operand.kind != 'unsupported' or operand.value != 'callee signature mismatch':
            raise ValueError(f'cast call bound to a declaration: {operand}')
        result = Checker(functions, [], lambda _: '', False).check(converted)
        if result['verdict'] != 'unproven':
            raise ValueError(f'cast call needs proof of its signature: {result}')
    return target


def main(compiler: Path) -> None:
    with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
        work = Path(directory)
        source = work / 'handles.zig'
        program = ('extern "c" fn release(ptr: ?*anyopaque) void;\n'
                   'export fn destroy(ptr: ?*anyopaque) void { release(ptr); }\n'
                   'noinline fn local(ptr: ?*anyopaque) callconv(.c) void { _ = ptr; }\n'
                   'export fn callback(ptr: ?*anyopaque) void {\n'
                   '    const f: *const fn (?*anyopaque) callconv(.c) void = &local;\n'
                   '    f(ptr);\n'
                   '}\n'
                   'export fn converted(ptr: usize) void {\n'
                   '    const f: *const fn (usize) callconv(.c) void = @ptrCast(&release);\n'
                   '    f(ptr);\n'
                   '}\n'
                   'export fn castLocal(ptr: usize) void {\n'
                   '    const f: *const fn (usize) callconv(.c) void = @ptrCast(&local);\n'
                   '    f(ptr);\n'
                   '}\n')
        source.write_text(program)
        original = observe(compiler, source, work)
        source.write_text('\n' + program)
        if observe(compiler, source, work) != original:
            raise ValueError('moving an external declaration changed its binding')
        source.write_text(program.replace('release(ptr:', 'release(buffer:'))
        edited = observe(compiler, source, work)
        if edited.declaration_sha256 == original.declaration_sha256 or edited.signature != original.signature:
            raise ValueError(f'editing the parameter name changed the wrong binding fields: {original!r}, {edited!r}')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
