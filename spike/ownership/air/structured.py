import hashlib
import json
import re
from pathlib import Path

if __package__:
    from .parser import Function, Instruction, Operand, SourceLocation
else:
    from parser import Function, Instruction, Operand, SourceLocation


def _object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f'{label} must be an object')
    return value


def _string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f'{label} must be a nonempty string')
    return value


def _index(value: object, label: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f'{label} must be an integer >= {minimum}')
    return value


def _optional_string(value: object, label: str) -> str | None:
    return None if value is None else _string(value, label)


def _header(record: dict[str, object]) -> None:
    if (record.get('kind') != 'header' or record.get('schema') != 'zig-ownership-export'
            or type(record.get('version')) is not int or record['version'] != 1):
        raise ValueError('invalid or unsupported export header')
    if record.keys() != {'kind', 'schema', 'version', 'compiler_build_id', 'inputs_sha256',
                         'target', 'optimize', 'strip'}:
        raise ValueError('missing or unexpected export header fields')
    for key in ('compiler_build_id', 'inputs_sha256'):
        digest = _string(record[key], key)
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError(f'{key} must be a lowercase SHA-256 hex digest')
    _string(record['target'], 'target')
    _string(record['optimize'], 'optimize')
    if type(record['strip']) is not bool:
        raise ValueError('strip must be a boolean')


def _operand(value: object) -> Operand:
    value = _object(value, 'operand')
    kinds = set(value) & {'ref', 'type', 'constant', 'function', 'unsupported'}
    if 'constant' in kinds:
        kinds.discard('type')
    if len(kinds) != 1:
        raise ValueError('operand must have exactly one kind')
    kind = next(iter(kinds))
    allowed = {kind, 'type'} if kind == 'constant' else {kind}
    if set(value) != allowed and not (kind == 'constant' and set(value) == {kind}):
        raise ValueError('unexpected operand fields')
    item = value[kind]
    if kind == 'ref':
        item = str(_index(item, 'reference'))
    elif kind == 'constant':
        if item is not None and type(item) not in (bool, int, str):
            raise ValueError('invalid constant')
    else:
        item = _string(item, kind)
    type_name = _string(value['type'], 'constant type') if 'type' in value and kind == 'constant' else None
    return Operand(kind, item, type_name)


def _source(value: object) -> SourceLocation | None:
    if value is None:
        return None
    value = _object(value, 'source')
    if value.keys() - {'file', 'line', 'column', 'end_line', 'end_column', 'context'}:
        raise ValueError('unexpected source fields')
    file = _string(value.get('file'), 'source file')
    line = _index(value.get('line'), 'source line', 1)
    column = _index(value.get('column'), 'source column', 1)
    end_line = end_column = None
    if 'end_line' in value or 'end_column' in value:
        end_line = _index(value.get('end_line'), 'source end line', 1)
        end_column = _index(value.get('end_column'), 'source end column', 1)
        if (end_line, end_column) < (line, column):
            raise ValueError('source span ends before it starts')
    return SourceLocation(file, line, column, _optional_string(value.get('context'), 'source context'),
                          end_line, end_column)


def _body(value: object, indices: set[str], references: set[str], functions: set[str]) -> list[Instruction]:
    if not isinstance(value, list):
        raise ValueError('body must be an array')
    body = []
    for raw in value:
        raw = _object(raw, 'instruction')
        if raw.keys() != {'index', 'tag', 'operands', 'arms', 'source', 'result_type'}:
            raise ValueError('missing or unexpected instruction fields')
        index = str(_index(raw.get('index'), 'instruction index'))
        if index in indices:
            raise ValueError(f'duplicate instruction index: {index}')
        indices.add(index)
        tag = _string(raw.get('tag'), 'instruction tag')
        operands = raw.get('operands')
        arms = raw.get('arms')
        if not isinstance(operands, list) or not isinstance(arms, list):
            raise ValueError('instruction operands and arms must be arrays')
        operands = tuple(_operand(item) for item in operands)
        if tag in {'br', 'repeat', 'try'} and (not operands or operands[0].kind != 'ref'):
            raise ValueError(f'{tag} requires a reference as its first operand')
        if tag.startswith('call') and not operands:
            raise ValueError('call requires a callee operand')
        for operand in operands:
            if operand.kind == 'ref':
                references.add(operand.value)
            elif operand.kind == 'function':
                functions.add(operand.value)
        body.append(Instruction(index, tag, '',
                                [_body(arm, indices, references, functions) for arm in arms],
                                operands=operands, source=_source(raw['source']),
                                result_type=_optional_string(raw['result_type'], 'result type')))
    return body


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON field: {key}')
        result[key] = value
    return result


def parse_export(path: str | Path) -> dict[str, list[Function]]:
    functions, _ = read_export(path)
    return functions


def read_export(path: str | Path) -> tuple[dict[str, list[Function]], str]:
    digest = hashlib.sha256()
    records_digest = hashlib.sha256()
    result = {}
    function_refs = set()
    header = False
    complete = False
    with open(path, 'rb') as stream:
        for line_number, line in enumerate(stream, 1):
            digest.update(line)
            try:
                if not line.endswith(b'\n'):
                    raise ValueError('unterminated export record')
                record = _object(json.loads(line.decode('utf-8'), object_pairs_hook=_unique_object), 'record')
                kind = record.get('kind')
                if not header:
                    _header(record)
                    header = True
                elif complete:
                    raise ValueError('record after complete footer')
                elif kind == 'func':
                    if record.keys() - {'kind', 'id', 'decl', 'file', 'body', 'source_digest'}:
                        raise ValueError('unexpected function fields')
                    name = _string(record.get('id'), 'function id')
                    if name in result:
                        raise ValueError(f'duplicate function: {name}')
                    indices, references = set(), set()
                    body = _body(record.get('body'), indices, references, function_refs)
                    missing = references - indices
                    if missing:
                        raise ValueError(f'unresolved instruction references: {sorted(missing)}')
                    result[name] = [Function(name, [], body,
                                             _string(record.get('decl'), 'function declaration'),
                                             _string(record.get('file'), 'function file'),
                                             _optional_string(record.get('source_digest'), 'source digest'))]
                elif kind == 'complete':
                    count = _index(record.get('functions'), 'function count')
                    if not result or count != len(result):
                        raise ValueError('function count mismatch or empty export')
                    if record.get('sha256') != records_digest.hexdigest():
                        raise ValueError('export footer digest mismatch')
                    if record.keys() != {'kind', 'functions', 'sha256'}:
                        raise ValueError('unexpected completion fields')
                    complete = True
                else:
                    raise ValueError('unexpected record kind')
                if kind != 'complete':
                    records_digest.update(line)
            except (ValueError, RecursionError) as exc:
                raise ValueError(f'{path}:{line_number}: {exc}') from exc
    if not complete:
        raise ValueError(f'{path}: incomplete export')
    missing = function_refs - result.keys()
    if missing:
        raise ValueError(f'{path}: unresolved function references: {sorted(missing)}')
    return result, digest.hexdigest()
