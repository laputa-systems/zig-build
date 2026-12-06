import copy
import hashlib
import json
from collections.abc import Iterator, Sequence

from structured import FIELD_TAGS, OPERAND_ARITY, TYPE_PREFIX_TAGS

type Json = None | bool | int | float | str | list['Json'] | dict[str, 'Json']
type Path = tuple[str | int, ...]

VERSIONS = range(4, 20)
FUNCTION_A = hashlib.sha256(b'function a').hexdigest()
FUNCTION_B = hashlib.sha256(b'function b').hexdigest()
FUNCTION_C = hashlib.sha256(b'function c').hexdigest()
CONTAINER = hashlib.sha256(b'container').hexdigest()
DECLARATION = hashlib.sha256(b'declaration').hexdigest()
SOURCE = hashlib.sha256(b'source').hexdigest()

RETYPES: list[Json] = [None, True, 0, -1, 1.5, 2 ** 64, '', 'x', [None], {'x': 1}]
NODE_MUTANT_VERSIONS = (4, 8, 11, 14, 16, 17, 18, 19)
TEXT_MUTANT_VERSIONS = (17,)
STRINGS = [
    '0' * 64, 'A' * 64, 'g' * 64, '0' * 63, 'root:main.zig::main', 'root:main.zig::@12', 'root:main.zig::@0',
    'root:main.zig::@012', 'std:heap.zig::Allocator.free', 'test_runner:main.zig::f', 'test_runner/a-b:x.zig::f',
    'dep/pkg:x.zig::f', 'dep:x.zig::f', 'root:a\\b.zig::f', 'root:./main.zig::f', 'root:a//b.zig::f',
    'root:main.zig::f.__func_12', 'root:main.zig::f__func_1x', 'root:main.zig::f\u00e9', 'root:main.zig::\u00e9',
    'root:main.zig::f\u0660', 'root:main.zig::f\ud800', 'root:main.zig:::f', 'root::main.zig::f', '[]const u8',
    '[]u8', '[] u8', '[]\u3000u8', '[]\x85u8', '[]constx', '[]const\u00e9', '[]const', '[]align(4) u8', '*const fn () void',
    '*align(8) const noinline fn () void', '*const T', '*const ', '*align() const fn () void', 'anyerror',
    'adhoc_inferred_error_set', 'error{A}', 'error{', '@typeInfo(T).error_union.error_set', 'anyerror!u8', 'error{A}!u8',
    '@typeInfo(T).error_union.error_set!u8', '!u8', 'u8!', 'u8!u8', 'error{A!u8', '?u32', '*u8', '[*]u8', 'void', '*lang.StackTrace',
    'monotonic', 'acquire', 'release', 'acq_rel', 'seq_cst', 'eq', 'gte', 'Add', 'Mul', 'add', 'u32',
    'error_trace_bookkeeping', 'call', 'call_frobnicate', 'br', 'repeat', 'try', 'arg', 'alloc', 'switch_br',
    'bit_cast', 'struct_field_ptr', 'struct_field_ptr_index_2', 'field_parent_ptr', 'errunion_payload_ptr_set',
    'cmp_vector', 'reduce', 'cmpxchg_weak', 'set_union_tag', 'agg_field_val', 'err_return_trace', 'call_never_tail',
    'struct_field_ptr_index_4', 'struct_field_ptr_index_', 'load', 'ptr_cast',
    'ret', '\ud800', '\udc00\ud800', '\U0001f600', 'x\ny', '"\\', 'header', 'func', 'complete',
    'unsupported_identity', 'zig-ownership-export',
]
INTEGERS = [
    -(2 ** 64), -(2 ** 63) - 1, -(2 ** 63), -1, 0, 1, 2, 3, 4, 5, 7, 8, 16, 17, 18, 64, 65535, 65536,
    2 ** 32 - 1, 2 ** 32, 2 ** 62, 3 * 2 ** 61, 2 ** 63, 2 ** 64 - 1, 2 ** 64, 10 ** 40,
]


def record_line(record: Json, *, ascii_only: bool = True) -> bytes:
    return json.dumps(record, separators=(',', ':'), ensure_ascii=ascii_only).encode() + b'\n'


def function_count(records: list[Json]) -> int:
    return sum(isinstance(record, dict) and record.get('kind') in ('func', 'unsupported_identity') for record in records[1:])


def finish(lines: list[bytes], count: int | None = None) -> bytes:
    if count is None:
        count = sum(b'"kind":"func"' in line or b'"kind":"unsupported_identity"' in line for line in lines[1:])
    footer = {'kind': 'complete', 'functions': count, 'sha256': hashlib.sha256(b''.join(lines)).hexdigest()}
    return b''.join(lines) + record_line(footer)


def header(version: int) -> dict[str, Json]:
    return {'kind': 'header', 'schema': 'zig-ownership-export', 'version': version,
            'compiler_build_id': hashlib.sha256(b'compiler').hexdigest(),
            'inputs_sha256': hashlib.sha256(b'inputs').hexdigest(), 'target': 'x86_64-linux', 'optimize': 'debug',
            'strip': False}


def span(line: int, column: int, end: tuple[int, int] | None = None) -> dict[str, Json]:
    result: dict[str, Json] = {'file': 'main.zig', 'line': line, 'column': column}
    if end:
        result['end_line'], result['end_column'] = end
    return result


def inst(version: int, index: int, tag: str, operands: Sequence[Json] = (), arms: Sequence[Json] = (), *,
         result_type: str | None = None, source: Json = None, origin: str | None = None,
         gated: tuple[int, str, Json] | None = None) -> dict[str, Json]:
    record: dict[str, Json] = {'index': index, 'tag': tag, 'operands': list(operands), 'arms': list(arms),
                               'source': source, 'result_type': result_type, 'origin': origin}
    if gated and version >= gated[0]:
        record[gated[1]] = gated[2]
    return record


def table(version: int) -> dict[str, Json]:
    result: dict[str, Json] = {'function_table': [{'function': FUNCTION_B, 'type': '*const fn () void'}],
                               'type': '*const T'}
    if version >= 16:
        result['declaration'] = 'root:main.zig::@40'
    return result


def aggregate(version: int) -> dict[str, Json]:
    elements: list[Json] = [
        {'constant': 1, 'type': 'u8'}, {'undefined': True, 'type': 'u8'}, {'unsupported': 'y'},
        {'byte_slice': 3, 'type': '[]const u8'}, {'void_variant': {'constant': 0, 'type': 'E'}, 'type': 'U'},
        {'void_variant': {'unsupported': 'tag'}, 'type': 'U'}, {'error': 'Oops', 'type': 'error{Oops}'},
        {'error_union': {'error': 'Oops'}, 'type': 'error{Oops}!u8'},
        {'error_union': {'payload': {'constant': 1, 'type': 'u8'}}, 'type': 'anyerror!u8'},
        {'error_union': {'payload': {'unsupported': 'p'}}, 'type': 'anyerror!u8'},
        {'static_address': 'root:main.zig::@12', 'type': '*const u8'}, {'empty_mutable_slice': True, 'type': '[]u8'},
        {'aggregate': [], 'type': 'struct {}'},
    ]
    if version >= 16:
        elements.append(table(version))
    if version >= 18:
        elements.extend(CONSTANTS)
    return {'aggregate': elements, 'type': 'S'}


ANONYMOUS_BYTES: Json = {'pointer': {'base': {'anonymous': {'bytes': 2, 'type': '[2]u8'}}, 'offset': 0}, 'type': '*const [2]u8'}
CONSTANTS: list[Json] = [
    {'float': '3c00', 'type': 'f16'}, {'float': '0' * 20, 'type': 'f80'},
    {'integer': '18446744073709551616', 'type': 'u128'}, {'integer': '-9223372036854775809', 'type': 'i128'},
    {'bytes': 3, 'type': '[3]u8'}, {'optional': {'constant': 1, 'type': 'u8'}, 'type': '?u8'},
    {'optional': {'unsupported': 'p'}, 'type': '?u8'}, {'bitpack': {'constant': 5, 'type': 'u8'}, 'type': 'Flags'},
    {'union': {'tag': None, 'payload': {'constant': 2, 'type': 'u8'}}, 'type': 'Choice'},
    {'union': {'tag': {'constant': 1, 'type': 'Tag'}, 'payload': {'float': '00000000', 'type': 'f32'}}, 'type': 'Choice'},
    {'pointer': {'base': {'integer': True}, 'offset': 8}, 'type': '*u8'},
    {'pointer': {'base': {'declaration': 'root:main.zig::@3'}, 'offset': 0}, 'type': '?*const u8'},
    {'pointer': {'base': {'comptime_field': {'constant': 1, 'type': 'u8'}}, 'offset': 0}, 'type': '*const u8'},
    {'pointer': {'base': {'optional_payload': ANONYMOUS_BYTES}, 'offset': 0}, 'type': '*const [2]u8'},
    {'pointer': {'base': {'error_union_payload': {'unsupported': 'e'}}, 'offset': 0}, 'type': '*const u8'},
    {'pointer': {'base': {'field': {'base': ANONYMOUS_BYTES, 'index': 1}}, 'offset': 1}, 'type': '*const u8'},
    {'pointer': {'base': {'element': {'base': ANONYMOUS_BYTES, 'index': 1}}, 'offset': 1}, 'type': '[*]const u8'},
    {'slice': {'pointer': ANONYMOUS_BYTES, 'length': {'constant': 2, 'type': 'usize'}}, 'type': '[]const u8'},
    {'slice': {'pointer': {'undefined': True, 'type': '[*]u8'}, 'length': {'undefined': True, 'type': 'usize'}}, 'type': '[:0]u8'},
    {'void_variant': {'integer': '18446744073709551616', 'type': 'u128'}, 'type': 'U'},
]
INVALID_CONSTANTS: list[Json] = [
    {'float': '3C00', 'type': 'f16'}, {'float': '3c0', 'type': 'f16'}, {'integer': '1', 'type': 'u8'},
    {'integer': '-0', 'type': 'i8'}, {'integer': '007', 'type': 'u8'}, {'integer': '18446744073709551615', 'type': 'u64'},
    {'bytes': 2 ** 64, 'type': '[3]u8'}, {'optional': {'constant': 1, 'type': 'u8'}, 'type': 'u8'},
    {'optional': {'constant': 1, 'type': 'u16'}, 'type': '?u8'}, {'bitpack': {'float': '0000', 'type': 'f16'}, 'type': 'F'},
    {'union': {'payload': {'constant': 2, 'type': 'u8'}}, 'type': 'C'},
    {'slice': {'pointer': {'constant': 0, 'type': 'usize'}, 'length': {'constant': 0, 'type': 'usize'}}, 'type': '[]u8'},
    {'slice': {'pointer': ANONYMOUS_BYTES, 'length': {'float': '0000', 'type': 'f16'}}, 'type': '[]u8'},
    {'slice': {'pointer': ANONYMOUS_BYTES, 'length': {'constant': 2, 'type': 'usize'}}, 'type': '*const [2]u8'},
    {'pointer': {'base': {'integer': True}, 'offset': 0}, 'type': 'usize'},
    {'pointer': {'base': {'integer': True}, 'offset': 2 ** 64}, 'type': '*u8'},
    {'pointer': {'base': {'heap': True}, 'offset': 0}, 'type': '*u8'},
    {'pointer': {'base': {}, 'offset': 0}, 'type': '*u8'},
    {'pointer': {'base': {'declaration': 'root:main.zig::main'}, 'offset': 0}, 'type': '*u8'},
    {'pointer': {'base': {'integer': 1}, 'offset': 0}, 'type': '*u8'},
    {'pointer': {'base': {'field': {'base': ANONYMOUS_BYTES}}, 'offset': 0}, 'type': '*u8'},
    {'pointer': {'base': {'element': {'base': ANONYMOUS_BYTES, 'index': 2 ** 64}}, 'offset': 0}, 'type': '*u8'},
    {'pointer': {'base': {'optional_payload': {'bytes': 2, 'type': '[2]u8'}}, 'offset': 0}, 'type': '*u8'},
]


def function_a(version: int) -> dict[str, Json]:
    callee = ({'external': {'symbol': 'write', 'library': 'c', 'signature': 'fn (i32) isize',
                            'declaration_sha256': DECLARATION}} if version >= 6 else {'function': FUNCTION_B})
    located = {**span(3, 5, (3, 9)), 'context': {'inline_calls': [span(9, 1), span(10, 2, (10, 4))], 'cleanup': True}}
    body: list[Json] = [
        inst(version, 0, 'arg', result_type='u8', source=span(1, 1), gated=(11, 'parameter_index', 0)),
        inst(version, 1, 'arg', result_type='*u8', gated=(11, 'parameter_index', 1)),
        inst(version, 2, 'alloc', result_type='*u32', gated=(14, 'alignment_bytes', 8)),
        inst(version, 3, 'store', [{'ref': 2}, {'ref': 0}], result_type='void', source=located),
        inst(version, 4, 'call', [callee], result_type='isize'),
        inst(version, 5, 'call', [{'function': FUNCTION_B}, {'constant': 1, 'type': 'u8'}, {'type': 'u8'},
                                  {'unsupported': 'x'}, {'constant': True}, {'constant': 's'}, {'constant': ''},
                                  {'constant': None}, {'constant': 2 ** 70, 'type': 'u128'},
                                  {'constant': -5, 'type': 'i8'}], result_type='void'),
        inst(version, 6, 'block', arms=[[inst(version, 7, 'br', [{'ref': 6}, {'constant': None, 'type': 'void'}])]],
             result_type='void'),
        inst(version, 8, 'switch_br', [{'ref': 0}], [[inst(version, 9, 'unreach')], [inst(version, 10, 'unreach')]],
             gated=(8, 'switch_cases', [[1, [2, 3]]])),
        inst(version, 11, 'bit_cast', [{'ref': 0}], result_type='u8',
             gated=(8, 'integer_cast', {'bits': 8, 'signed': False})),
        inst(version, 12, 'struct_field_ptr', [{'ref': 2}, {'constant': 0, 'type': 'u32'}], result_type='*u8',
             gated=(10, 'field_origin', {'container': CONTAINER, 'index': 0})),
        inst(version, 13, 'struct_field_ptr_index_1', [{'ref': 2}], result_type='*u8', gated=(10, 'field_origin', None)),
        inst(version, 14, 'errunion_payload_ptr_set', [{'ref': 2}], result_type='*u8', gated=(12, 'payload_fields', 1)),
        inst(version, 15, 'cmp_vector', [{'ref': 0}, {'ref': 1}], result_type='@Vector(2, bool)',
             gated=(13, 'vector_operation', 'lt')),
        inst(version, 16, 'reduce', [{'ref': 0}], result_type='u8', gated=(13, 'vector_operation', 'Add')),
        inst(version, 17, 'cmpxchg_strong', [{'ref': 2}, {'ref': 0}, {'ref': 0}], result_type='?u32',
             gated=(15, 'atomic_order', {'success': 'seq_cst', 'failure': 'acquire'})),
        inst(version, 18, 'set_union_tag', [{'ref': 2}, {'constant': 1, 'type': '@typeInfo(U).union.tag_type.?'}],
             result_type='void', gated=(17, 'union_field', {'index': 1, 'type': 'u8'})),
        inst(version, 19, 'agg_field_val', [{'ref': 2}, {'constant': 1, 'type': 'u32'}], result_type='u8',
             gated=(17, 'union_member', 3)),
        inst(version, 20, 'call_never_inline', [{'function': FUNCTION_B}, aggregate(version)]
             + ([table(version)] if version >= 9 else []), result_type='void'),
        inst(version, 21, 'call_never_tail', [{'function': FUNCTION_B}], result_type='void',
             origin='error_trace_bookkeeping'),
        inst(version, 22, 'err_return_trace', result_type='*lang.StackTrace', origin='error_trace_bookkeeping'),
        inst(version, 23, 'loop', arms=[[inst(version, 24, 'repeat', [{'ref': 23}])]], result_type='noreturn'),
        inst(version, 25, 'try', [{'ref': 5}], [[inst(version, 26, 'unreach')]], result_type='u8'),
        inst(version, 27, 'frobnicate', [{'type': 'u8'}], result_type='u8'),
    ]
    if version >= 18:
        body += [
            inst(version, 29, 'loop_switch_br', [{'ref': 0}],
                 [[inst(version, 30, 'switch_dispatch', [{'ref': 29}, {'ref': 0}])], [inst(version, 31, 'unreach')]],
                 result_type='noreturn', gated=(18, 'switch_cases', [[1]])),
            inst(version, 32, 'cmp_vector_optimized', [{'ref': 0}, {'ref': 1}], result_type='@Vector(2, bool)',
                 gated=(18, 'vector_operation', 'gte')),
            inst(version, 33, 'reduce_optimized', [{'ref': 0}], result_type='f32', gated=(18, 'vector_operation', 'Min')),
            inst(version, 34, 'union_init', [{'constant': 0, 'type': 'u32'}, {'ref': 0}], result_type='U'),
            inst(version, 35, 'set_union_tag', [{'ref': 2}, {'integer': '18446744073709551616', 'type': 'u128'}],
                 result_type='void', gated=(17, 'union_field', {'index': 1, 'type': 'u8'})),
        ]
    if version >= 19:
        body += [inst(version, 36, 'borrow', [{'ref': 2}], result_type='*u32', source=span(5, 3)),
                 inst(version, 37, 'lifetime_end', [{'ref': 2}], result_type='void', source=span(6, 1))]
    body.append(inst(version, 28, 'ret', [{'ref': 0}], result_type='noreturn', source=span(4, 2)))
    record: dict[str, Json] = {'kind': 'func', 'id': FUNCTION_A, 'decl': 'root:main.zig::main', 'file': 'main.zig',
                               'body': body, 'source_digest': SOURCE}
    if version >= 7:
        record['binding'] = {'qualified_name': 'main.main', 'signature': 'fn (u8, *u8) void',
                             'declaration_sha256': DECLARATION}
    return record


def function_b(version: int) -> dict[str, Json]:
    record: dict[str, Json] = {'kind': 'func', 'id': FUNCTION_B, 'decl': 'root:main.zig::callee', 'file': 'main.zig',
                               'body': [inst(version, 0, 'ret', [{'constant': None, 'type': 'void'}])]}
    if version >= 7:
        record['binding'] = {'qualified_name': 'main.callee', 'signature': 'noinline fn () void',
                             'declaration_sha256': DECLARATION}
    return record


def function_c(version: int) -> dict[str, Json]:
    record: dict[str, Json] = {'kind': 'func', 'id': FUNCTION_C, 'decl': 'std:heap.zig::@7', 'file': 'heap.zig',
                               'body': [inst(version, 3, 'ret_safe', [{'ref': 3}], source=span(1, 1))],
                               'source_digest': None}
    if version >= 7:
        record['binding'] = None
    return record


def records(version: int) -> list[Json]:
    result: list[Json] = [header(version), function_a(version), function_b(version), function_c(version)]
    if version >= 5:
        result.append({'kind': 'unsupported_identity', 'decl': 'root:main.zig::generic', 'file': 'main.zig',
                       'source_digest': SOURCE})
    return result


def base_export(version: int) -> bytes:
    return finish([record_line(record) for record in records(version)])


def nodes(value: Json, path: Path = ()) -> Iterator[tuple[Path, Json]]:
    yield path, value
    if isinstance(value, dict):
        for key, item in value.items():
            yield from nodes(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from nodes(item, (*path, index))


def replaced(record: Json, path: Path, new: Json) -> Json:
    if not path:
        return new
    result = copy.deepcopy(record)
    parent = result
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = new
    return result


def deleted(record: Json, path: Path) -> Json:
    result = copy.deepcopy(record)
    parent = result
    for key in path[:-1]:
        parent = parent[key]
    del parent[path[-1]]
    return result


def label(path: Path) -> str:
    return ''.join(f'[{key}]' if isinstance(key, int) else f'.{key}' for key in path) or '.'


def same(a: Json, b: Json) -> bool:
    return type(a) is type(b) and a == b


def node_mutants(version: int, *, strings: bool) -> Iterator[tuple[str, bytes]]:
    base = records(version)
    for position, record in enumerate(base):
        lines = [record_line(item) for item in base]

        def export(changed: Json) -> bytes:
            return finish([*lines[:position], record_line(changed), *lines[position + 1:]],
                          function_count([*base[:position], changed, *base[position + 1:]]))

        for path, value in nodes(record):
            name = f'v{version}/record{position}{label(path)}'
            for new in RETYPES:
                if not same(new, value):
                    yield f'{name}=retype:{json.dumps(new)}', export(replaced(record, path, new))
            if strings and isinstance(value, str):
                for new in STRINGS:
                    if new != value:
                        yield f'{name}=string:{json.dumps(new)}', export(replaced(record, path, new))
            if strings and type(value) is int:
                for new in INTEGERS:
                    if new != value:
                        yield f'{name}=integer:{new}', export(replaced(record, path, new))
            if path:
                yield f'{name}=delete', export(deleted(record, path))
            if isinstance(value, dict):
                yield f'{name}=add-field', export(replaced(record, path, {**value, 'zz': 1}))
                for key in value:
                    yield f'{name}=duplicate-field:{key}', export_text(base, position, record, path, key)
            if isinstance(value, list) and value:
                yield f'{name}=duplicate-item', export(replaced(record, path, [*value, value[0]]))
                yield f'{name}=drop-first', export(replaced(record, path, value[1:]))


def export_text(base: list[Json], position: int, record: Json, path: Path, key: str) -> bytes:
    marker = '__duplicate_marker__'
    target = replaced(record, path, {marker: None, **dict(nodes_at(record, path))})
    text = record_line(target).decode()
    item = json.dumps({key: nodes_at_value(record, path)[key]}, separators=(',', ':'))[1:-1]
    lines = [record_line(entry) for entry in base]
    lines[position] = text.replace(f'"{marker}":null', item).encode()
    return finish(lines)


def nodes_at_value(record: Json, path: Path) -> dict[str, Json]:
    node = record
    for key in path:
        node = node[key]
    return node


def nodes_at(record: Json, path: Path) -> list[tuple[str, Json]]:
    return list(nodes_at_value(record, path).items())


def version_mutants() -> Iterator[tuple[str, bytes]]:
    for base_version in VERSIONS:
        lines = [record_line(record) for record in records(base_version)]
        for version in (3, *VERSIONS, 20):
            if version != base_version:
                relabeled = [record_line({**header(base_version), 'version': version}), *lines[1:]]
                yield f'v{base_version}/relabel-version:{version}', finish(relabeled)


def nested_arms(depth: int) -> dict[str, Json]:
    body: list[Json] = [inst(17, 0, 'unreach')]
    for level in range(1, depth + 1):
        body = [inst(17, level, 'block', arms=[body])]
    return {'kind': 'func', 'id': FUNCTION_C, 'decl': 'std:heap.zig::@7', 'file': 'heap.zig', 'body': body,
            'binding': None}


def nested_aggregate(depth: int) -> Json:
    operand: Json = {'constant': 1, 'type': 'u8'}
    for _ in range(depth):
        operand = {'aggregate': [operand], 'type': 'S'}
    return operand


def structural_mutants() -> Iterator[tuple[str, bytes]]:
    base = records(17)
    lines = [record_line(record) for record in base]
    valid = finish(lines)
    yield 'v17/base', valid
    yield 'v17/empty-file', b''
    yield 'v17/header-only', lines[0]
    yield 'v17/no-footer', b''.join(lines)
    yield 'v17/footer-unterminated', valid[:-1]
    yield 'v17/blank-line', finish([lines[0], b'\n', *lines[1:]])
    yield 'v17/crlf', finish([line[:-1] + b'\r\n' for line in lines])
    yield 'v17/padded', finish([b' \t' + line[:-1] + b' \r\n' for line in lines])
    yield 'v17/bom-first', finish([b'\xef\xbb\xbf' + lines[0], *lines[1:]])
    yield 'v17/bom-second', finish([lines[0], b'\xef\xbb\xbf' + lines[1], *lines[2:]])
    yield 'v17/record-after-footer', valid + lines[2]
    yield 'v17/footer-after-footer', valid + valid.splitlines(keepends=True)[-1]
    yield 'v17/header-twice', finish([lines[0], *lines])
    yield 'v17/no-functions', finish(lines[:1])
    for index in range(1, len(lines)):
        yield f'v17/drop-record:{index}', finish([*lines[:index], *lines[index + 1:]])
        yield f'v17/duplicate-record:{index}', finish([*lines[:index + 1], lines[index], *lines[index + 1:]])
        yield f'v17/raw-utf8-record:{index}', finish([*lines[:index], record_line(base[index], ascii_only=False), *lines[index + 1:]])
    for cut in sorted({*range(0, len(valid), max(1, len(valid) // 40)), *(len(b''.join(lines[:i])) for i in range(len(lines) + 1))}):
        if cut < len(valid):
            yield f'v17/truncate:{cut}', valid[:cut]
            yield f'v17/truncate-then-newline:{cut}', valid[:cut] + b'\n'
    footer = json.loads(valid.splitlines()[-1])
    body = b''.join(lines)
    for name, change in (('count+1', {'functions': footer['functions'] + 1}), ('count-0', {'functions': 0}),
                         ('sha-upper', {'sha256': footer['sha256'].upper()}), ('sha-other', {'sha256': '0' * 64}),
                         ('extra', {'zz': 1}), ('count-bool', {'functions': True})):
        yield f'v17/footer-{name}', body + record_line({**footer, **change})
    yield 'v17/footer-missing-sha', body + record_line({'kind': 'complete', 'functions': footer['functions']})

    function = lines[1]
    for name, old, new in (
        ('invalid-utf8', b'"main.main"', b'"main.\xffmain"'),
        ('overlong-utf8', b'"main.main"', b'"main.\xc0\xafmain"'),
        ('encoded-surrogate', b'"main.main"', b'"main.\xed\xa0\x80main"'),
        ('raw-nonascii', b'"main.main"', b'"main.\xc3\xa9main"'),
        ('raw-control', b'"main.main"', b'"main.\tmain"'),
        ('escape-invalid', b'"main.main"', b'"main.\\xmain"'),
        ('escape-short', b'"main.main"', b'"main.\\u12"'),
        ('escape-surrogate', b'"main.main"', b'"main.\\ud800main"'),
        ('escape-pair', b'"main.main"', b'"main.\\ud83d\\ude00"'),
        ('escape-reversed-pair', b'"main.main"', b'"main.\\ude00\\ud83d"'),
        ('escape-solidus', b'"main.main"', b'"main\\/main"'),
        ('escape-key', b'"kind":"func"', b'"\\u006bind":"func"'),
        ('duplicate-escaped-key', b'"kind":"func"', b'"kind":"func","\\u006bind":"func"'),
        ('index-float', b'"index":0,', b'"index":0.0,'),
        ('index-exponent', b'"index":0,', b'"index":0e0,'),
        ('index-negative-zero', b'"index":0,', b'"index":-0,'),
        ('index-leading-zero', b'"index":0,', b'"index":00,'),
        ('index-plus', b'"index":0,', b'"index":+0,'),
        ('index-nan', b'"index":0,', b'"index":NaN,'),
        ('index-infinity', b'"index":0,', b'"index":Infinity,'),
        ('index-negative-infinity', b'"index":0,', b'"index":-Infinity,'),
        ('constant-4300-digits', b'"constant":1,"type":"u8"', b'"constant":' + b'9' * 4300 + b',"type":"u8"'),
        ('constant-negative-4300-digits', b'"constant":1,"type":"u8"', b'"constant":-' + b'9' * 4300 + b',"type":"u8"'),
        ('constant-4301-digits', b'"constant":1,"type":"u8"', b'"constant":' + b'9' * 4301 + b',"type":"u8"'),
        ('trailing-comma', b'"source_digest":', b'"zz":1,,"source_digest":'),
        ('single-quotes', b'"kind":"func"', b"'kind':'func'"),
        ('true-capital', b'"cleanup":true', b'"cleanup":True'),
        ('deep-json', b'"constant":1,"type":"u8"', b'"constant":' + b'[' * 5000 + b']' * 5000 + b',"type":"u8"'),
    ):
        if old not in function:
            raise ValueError(f'mutant {name}: {old!r} not in function record')
        yield f'v17/text-{name}', finish([lines[0], function.replace(old, new, 1), *lines[2:]])
    for depth in (100, 1200, 1500):
        yield f'v17/arm-depth:{depth}', finish([*lines[:3], record_line(nested_arms(depth)), *lines[4:]])
    for depth in (63, 64, 65):
        record = function_c(17)
        record['body'][0]['operands'].append(nested_aggregate(depth))
        yield f'v17/aggregate-depth:{depth}', finish([*lines[:3], record_line(record), *lines[4:]])


ARITY_VERSIONS = (4, 17, 18, 19)
TAG_FIELDS: dict[str, tuple[int, str, Json]] = {
    'switch_br': (8, 'switch_cases', None), 'bit_cast': (8, 'integer_cast', None), 'bit_cast_safe': (8, 'integer_cast', None),
    **{tag: (10, 'field_origin', None) for tag in FIELD_TAGS},
    'errunion_payload_ptr_set': (12, 'payload_fields', None), 'cmp_vector': (13, 'vector_operation', 'lt'),
    'reduce': (13, 'vector_operation', 'Add'), 'cmpxchg_strong': (15, 'atomic_order', {'success': 'seq_cst', 'failure': 'acquire'}),
    'cmpxchg_weak': (15, 'atomic_order', {'success': 'seq_cst', 'failure': 'acquire'}),
    'set_union_tag': (17, 'union_field', None), 'agg_field_val': (17, 'union_member', None),
    'loop_switch_br': (18, 'switch_cases', None), 'cmp_vector_optimized': (18, 'vector_operation', 'lt'),
    'reduce_optimized': (18, 'vector_operation', 'Add'),
}


def arity_mutants() -> Iterator[tuple[str, bytes]]:
    """Every tag with an operand arity, with too few operands, exactly enough,
    one unsupported operand, and a leading type operand where the tag takes
    one; the readers must agree on each, and on the arity reason."""
    for version in ARITY_VERSIONS:
        for tag, minimum in sorted(OPERAND_ARITY.items()):
            reference: Json = {'ref': 0}
            lists = {'none': [], 'short': [reference] * (minimum - 1), 'exact': [reference] * minimum,
                     'opaque': [{'unsupported': 'instruction'}]}
            if tag in TYPE_PREFIX_TAGS:
                lists['typed-short'] = [{'type': 'u8'}, *[reference] * (minimum - 1)]
                lists['typed-exact'] = [{'type': 'u8'}, *[reference] * minimum]
            for name, operands in lists.items():
                body = [inst(version, 0, 'alloc', result_type='*u8', gated=(14, 'alignment_bytes', 8)),
                        inst(version, 1, tag, operands, result_type='*u8', gated=TAG_FIELDS.get(tag)),
                        inst(version, 2, 'ret', [{'constant': None, 'type': 'void'}])]
                record: dict[str, Json] = {'kind': 'func', 'id': FUNCTION_A, 'decl': 'root:main.zig::main',
                                           'file': 'main.zig', 'body': body}
                if version >= 7:
                    record['binding'] = None
                yield f'v{version}/arity:{tag}:{name}', finish([record_line(header(version)), record_line(record)])


def constant_mutants() -> Iterator[tuple[str, bytes]]:
    """Each version 18 constant form, valid and broken one way at a time, as
    the last operand of a return."""
    base = records(18)
    lines = [record_line(record) for record in base]
    for name, operands in (('valid', CONSTANTS), *((f'invalid:{index}', [operand]) for index, operand in enumerate(INVALID_CONSTANTS))):
        for position, operand in enumerate(operands):
            record = function_c(18)
            record['body'][0]['operands'].append(operand)
            yield f'v18/constant:{name}:{position}', finish([*lines[:3], record_line(record), *lines[4:]])


def mutants() -> Iterator[tuple[str, bytes]]:
    for version in VERSIONS:
        yield f'v{version}/base', base_export(version)
    yield from structural_mutants()
    yield from version_mutants()
    yield from arity_mutants()
    yield from constant_mutants()
    for version in NODE_MUTANT_VERSIONS:
        yield from node_mutants(version, strings=version in TEXT_MUTANT_VERSIONS)
