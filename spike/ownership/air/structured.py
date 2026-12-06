import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

if __package__:
    from .parser import CompareExchangeOrder, ConstantPointer, DefinitionBinding, ExternalFunction, FieldOrigin, Function, FunctionPointer, FunctionTable, Instruction, IntegerCast, Operand, SourceLocation, SourceSpan, SwitchCases, UnionField
else:
    from parser import CompareExchangeOrder, ConstantPointer, DefinitionBinding, ExternalFunction, FieldOrigin, Function, FunctionPointer, FunctionTable, Instruction, IntegerCast, Operand, SourceLocation, SourceSpan, SwitchCases, UnionField


INSTRUCTION_FIELDS = frozenset(('index', 'tag', 'operands', 'arms', 'source', 'result_type', 'origin'))
SWITCH_FIELDS = INSTRUCTION_FIELDS | {'switch_cases'}
DIRECT_FIELD_TAGS = frozenset(f'struct_field_ptr_index_{i}' for i in range(4))
FIELD_TAGS = {'struct_field_ptr', 'field_parent_ptr', *DIRECT_FIELD_TAGS}
FIELD_FIELDS = INSTRUCTION_FIELDS | {'field_origin'}
CAST_FIELDS = INSTRUCTION_FIELDS | {'integer_cast'}


# AIR tags whose first operand the checker reads as the result type, and
# synthesizes from result_type when the export omits it.
TYPE_PREFIX_TAGS = frozenset(('load', 'bit_cast', 'intcast', 'int_cast', 'int_cast_safe', 'trunc', 'struct_field_ptr', 'ptr_elem_ptr',
                              'slice_elem_ptr', 'aggregate_init', 'slice', 'ptr_add', 'ptr_sub',
                              'ptr_slice_ptr_ptr', 'ptr_slice_len_ptr', *DIRECT_FIELD_TAGS))


def _arity(minimum: int, tags: str) -> dict[str, int]:
    return dict.fromkeys(tags.split(), minimum)


# The operands an instruction must carry, by tag: the positions its AIR data
# defines and the checker's transfer reads, not counting a leading type operand
# of a TYPE_PREFIX_TAGS tag. Calls, aggregates and assembly take a variable
# count; call's callee is checked separately. The Zig reader keeps the same
# table in checker/facts/tags.zig, and test_operand_arity.py compares them.
OPERAND_ARITY: dict[str, int] = {
    **_arity(1, '''abs addrspace_cast array_to_slice array_to_vector atomic_load bit_cast bit_cast_safe bit_reverse
                bool_not borrow byte_swap c_va_arg c_va_copy c_va_end ceil clz cmp_lte_errors_len cond_br cos ctz
                error_cast error_from_int error_name error_set_has_value errunion_payload_ptr_set exp exp2
                float_from_int floor fpext fptrunc get_union_tag int_cast int_cast_safe int_from_bool int_from_error
                int_from_float int_from_float_optimized int_from_float_optimized_safe int_from_float_safe
                int_from_ptr intcast is_err is_err_ptr is_named_enum_value is_non_err is_non_err_ptr is_non_null
                is_non_null_ptr is_null is_null_ptr lifetime_end load log log10 log2 loop_switch_br neg neg_optimized not
                optional_payload optional_payload_ptr optional_payload_ptr_set popcount prefetch ptr_cast
                ptr_from_int ptr_slice_len_ptr ptr_slice_ptr_ptr reduce reduce_optimized repeat ret ret_load
                ret_safe round runtime_nav_ptr set_err_return_trace shuffle_one sin slice_len slice_ptr splat sqrt
                struct_field_ptr_index_0 struct_field_ptr_index_1 struct_field_ptr_index_2 struct_field_ptr_index_3
                switch_br tag_name tan trunc trunc_float try try_cold try_ptr union_from_enum unwrap_errunion_err
                unwrap_errunion_err_ptr unwrap_errunion_payload unwrap_errunion_payload_ptr wasm_memory_grow
                wrap_errunion_err wrap_errunion_payload wrap_optional'''),
    **_arity(2, '''add add_optimized add_safe add_sat add_with_overflow add_wrap agg_field_val array_elem_val
                atomic_rmw atomic_store_monotonic atomic_store_release atomic_store_seq_cst atomic_store_unordered
                bit_and bit_or br cmp_eq cmp_eq_optimized cmp_gt cmp_gt_optimized cmp_gte cmp_gte_optimized cmp_lt
                cmp_lt_optimized cmp_lte cmp_lte_optimized cmp_neq cmp_neq_optimized cmp_vector cmp_vector_optimized
                div div_ceil div_ceil_optimized div_exact div_exact_optimized div_float div_float_optimized
                div_floor div_floor_optimized div_trunc div_trunc_optimized field_parent_ptr legalize_vec_elem_val
                max memcpy memmove memset memset_safe min mod mod_optimized mul mul_optimized mul_safe mul_sat
                mul_with_overflow mul_wrap ptr_add ptr_elem_ptr ptr_elem_val ptr_sub rem rem_optimized set_union_tag
                shl shl_exact shl_sat shl_with_overflow shr shr_exact shuffle_two slice slice_elem_ptr
                slice_elem_val spirv_runtime_array_len store store_safe struct_field_ptr struct_field_val sub
                sub_optimized sub_safe sub_sat sub_with_overflow sub_wrap switch_dispatch union_init xor'''),
    **_arity(3, 'cmpxchg_strong cmpxchg_weak legalize_vec_store_elem mul_add select'),
}


def _check_arity(tag: str, operands: tuple[Operand, ...]) -> None:
    """Rejects an instruction with fewer operands than OPERAND_ARITY gives its
    tag. One unsupported operand is the exporter's marker for an instruction
    whose operands it does not serialize, and stands for all of them."""
    minimum = OPERAND_ARITY.get(tag, 0)
    count = len(operands)
    if count and tag in TYPE_PREFIX_TAGS and operands[0].kind == 'type':
        count -= 1
    if count < minimum and not (len(operands) == 1 and operands[0].kind == 'unsupported'):
        raise ValueError(f'{tag} requires at least {minimum} operands')


TRACE_BOOKKEEPING_TAGS = frozenset({
    'alloc', 'struct_field_ptr_index_0', 'struct_field_ptr_index_1',
    'struct_field_ptr_index_2', 'struct_field_ptr_index_3', 'array_to_slice',
    'store', 'store_safe', 'set_err_return_trace', 'err_return_trace', 'call_never_tail',
})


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


def _sha256(value: object, label: str) -> str:
    digest = _string(value, label)
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError(f'{label} must be a lowercase SHA-256 hex digest')
    return digest


def _declaration(value: object, file: str | None = None) -> str:
    declaration = _string(value, 'declaration')
    key = re.fullmatch(
        r'(?:root|test_runner(?:/[A-Za-z0-9_-]+)*|std|dep(?:/[A-Za-z0-9_-]+)+):([^:]+)::(@(?:0|[1-9][0-9]*)|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)',
        declaration,
    )
    if (not key or (file is not None and key[1] != file) or '\\' in key[1]
            or any(part in ('', '.', '..') for part in key[1].split('/'))
            or re.search(r'__func_[0-9]+(?:[.]|$)', key[2])):
        raise ValueError('invalid stable declaration')
    return declaration


def _binding(value: object) -> DefinitionBinding | None:
    if value is None:
        return None
    fields = _object(value, 'definition binding')
    if fields.keys() != {'qualified_name', 'signature', 'declaration_sha256'}:
        raise ValueError('missing or unexpected definition binding fields')
    return DefinitionBinding(_string(fields['qualified_name'], 'qualified name'), _string(fields['signature'], 'signature'),
                             _sha256(fields['declaration_sha256'], 'declaration digest'))


def _header(record: dict[str, object]) -> None:
    if (record.get('kind') != 'header' or record.get('schema') != 'zig-ownership-export'
            or type(record.get('version')) is not int or record['version'] not in (4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19)):
        raise ValueError('invalid or unsupported export header')
    if record.keys() != {'kind', 'schema', 'version', 'compiler_build_id', 'inputs_sha256',
                         'target', 'optimize', 'strip'}:
        raise ValueError('missing or unexpected export header fields')
    for key in ('compiler_build_id', 'inputs_sha256'):
        _sha256(record[key], key)
    _string(record['target'], 'target')
    _string(record['optimize'], 'optimize')
    if type(record['strip']) is not bool:
        raise ValueError('strip must be a boolean')


ERROR_SET = r'(?:anyerror|adhoc_inferred_error_set|error\{.*\}|@typeInfo\(.*\.error_union\.error_set)'
ERROR_SET_TYPE = re.compile(ERROR_SET, re.DOTALL)
ERROR_UNION_PREFIX = re.compile(ERROR_SET + '!', re.DOTALL)


CONST_POINTER_PREFIX = re.compile(r'^\*(?:align\([0-9]+\) )?const ')
CONSTANT_KINDS = frozenset(('optional', 'float', 'integer', 'bytes', 'union', 'bitpack', 'pointer', 'slice'))
FLOAT_DIGITS = frozenset((4, 8, 16, 20, 32))
POINTER_BASES = frozenset(('declaration', 'anonymous', 'comptime_field', 'integer', 'error_union_payload',
                           'optional_payload', 'field', 'element'))


def _function_table(value: dict[str, object], version: int) -> Operand:
    declaration = ''
    if version >= 16 and 'declaration' in value:
        declaration = _declaration(value['declaration'])
        if not declaration.rsplit('::', 1)[1].startswith('@'):
            raise ValueError('function table requires a declaration offset')
    if set(value) != ({'function_table', 'type', 'declaration'} if declaration else {'function_table', 'type'}):
        raise ValueError('invalid function table fields')
    entries = value['function_table']
    if not isinstance(entries, list) or not entries:
        raise ValueError('expected a nonempty function table')
    fields = []
    for entry in entries:
        field = _object(entry, 'function table field')
        if field.keys() != {'function', 'type'}:
            raise ValueError('invalid function table field')
        pointer = _string(field['type'], 'function pointer type')
        prefix = CONST_POINTER_PREFIX.match(pointer)
        if prefix is None or not pointer[prefix.end():].removeprefix('noinline ').startswith('fn ('):
            raise ValueError('expected a const function pointer')
        fields.append(FunctionPointer(_sha256(field['function'], 'function table target'), pointer))
    pointer_type = _string(value['type'], 'function table pointer type')
    prefix = CONST_POINTER_PREFIX.match(pointer_type)
    if prefix is None or not pointer_type[prefix.end():]:
        raise ValueError('expected a const table pointer')
    return Operand('function_table', FunctionTable(pointer_type, tuple(fields), declaration), pointer_type)


def _operand(value: object, depth: int = 0, *, external_callee: bool = False, version: int = 4) -> Operand:
    if depth > 64:
        raise ValueError('aggregate nesting exceeds limit')
    value = _object(value, 'operand')
    if 'function_table' in value and (version >= 16 or version >= 9 and depth == 0):
        return _function_table(value, version)
    if external_callee and set(value) == {'external'}:
        target = _object(value['external'], 'external callee')
        if set(target) != {'symbol', 'library', 'signature', 'declaration_sha256'}:
            raise ValueError('invalid external callee fields')
        return Operand('external', ExternalFunction(
            _string(target['symbol'], 'external symbol'), _optional_string(target['library'], 'external library'),
            _string(target['signature'], 'external signature'), _sha256(target['declaration_sha256'], 'external declaration digest')))
    literal_kinds = {'aggregate', 'undefined', 'static_address', 'error', 'error_union', 'byte_slice', 'void_variant', 'empty_mutable_slice'}
    if version >= 18:
        literal_kinds |= CONSTANT_KINDS
    kinds = set(value) & ({'ref', 'type', 'constant', 'function', 'unsupported'} | literal_kinds)
    if kinds & (literal_kinds | {'constant'}):
        kinds.discard('type')
    if len(kinds) != 1:
        raise ValueError('operand must have exactly one kind')
    kind = next(iter(kinds))
    if depth and kind not in literal_kinds | {'constant', 'unsupported'}:
        raise ValueError('invalid aggregate element')
    if kind in literal_kinds:
        if set(value) != {kind, 'type'}:
            raise ValueError('structured literal requires a type')
        type_name = _string(value['type'], 'operand type')
        if kind in CONSTANT_KINDS:
            return _constant(kind, value[kind], type_name, depth, version)
        if kind == 'void_variant':
            tag = _operand(value[kind], depth + 1, version=version)
            if tag.kind in ('unsupported', 'integer'):
                return tag
            if tag.kind != 'constant' or type(tag.value) is not int:
                raise ValueError('void union variant requires a concrete enum tag')
            return Operand(kind, (tag,), type_name)
        if kind == 'byte_slice':
            if type_name != '[]const u8':
                raise ValueError('byte slice requires []const u8')
            length = _index(value[kind], 'byte slice length')
            if length > (1 << 64) - 1:
                raise ValueError('byte slice length exceeds u64')
            return Operand(kind, length, type_name)
        if kind == 'empty_mutable_slice':
            if (not type_name.startswith('[]') or len(type_name) == 2 or type_name[2].isspace()
                    or re.match(r'\[\](?:const|volatile|allowzero|align|addrspace)\b', type_name)
                    or value[kind] is not True):
                raise ValueError('empty mutable slice requires an ordinary mutable slice and true')
            return Operand(kind, None, type_name)
        if kind == 'error':
            if not ERROR_SET_TYPE.fullmatch(type_name):
                raise ValueError('error literal requires an error set type')
            return Operand('error', _string(value[kind], 'error name'), type_name)
        if kind == 'error_union':
            if '!' not in type_name or type_name.startswith('!') or type_name.endswith('!'):
                raise ValueError('error union requires an error union type')
            variant = _object(value[kind], 'error union')
            if set(variant) == {'error'}:
                if not ERROR_UNION_PREFIX.match(type_name):
                    raise ValueError('error union requires an error set type')
                return Operand('error_union_error', _string(variant['error'], 'error name'), type_name)
            if set(variant) != {'payload'}:
                raise ValueError('error union requires one variant')
            payload = _operand(variant['payload'], depth + 1, version=version)
            if payload.kind != 'unsupported':
                if payload.type_name is None or not type_name.endswith('!' + payload.type_name):
                    raise ValueError('error union payload type mismatch')
                if not ERROR_SET_TYPE.fullmatch(type_name[:-(len(payload.type_name) + 1)]):
                    raise ValueError('error union requires an error set type')
            return Operand('error_union_payload', (payload,), type_name)
        if kind == 'static_address':
            if not type_name.startswith(('*', '[*')):
                raise ValueError('static address requires a pointer type')
            address = _declaration(value[kind])
            if not address.rsplit('::', 1)[1].startswith('@'):
                raise ValueError('static address requires a declaration offset')
            return Operand(kind, address, type_name)
        if kind == 'undefined':
            if value[kind] is not True:
                raise ValueError('undefined marker must be true')
            return Operand(kind, None, type_name)
        items = value[kind]
        if not isinstance(items, list):
            raise ValueError('aggregate elements must be an array')
        return Operand(kind, tuple(_operand(item, depth + 1, version=version) for item in items), type_name)
    allowed = {kind, 'type'} if kind == 'constant' else {kind}
    if set(value) != allowed and not (kind == 'constant' and set(value) == {kind}):
        raise ValueError('unexpected operand fields')
    if depth and kind == 'constant' and 'type' not in value:
        raise ValueError('aggregate constants require a type')
    item = value[kind]
    if kind == 'ref':
        item = str(_index(item, 'reference'))
    elif kind == 'constant':
        if item is not None and type(item) not in (bool, int, str):
            raise ValueError('invalid constant')
    elif kind == 'function':
        item = _sha256(item, 'function reference')
    else:
        item = _string(item, kind)
    type_name = _string(value['type'], 'constant type') if 'type' in value and kind == 'constant' else None
    return Operand(kind, item, type_name)


def _constant(kind: str, item: object, type_name: str, depth: int, version: int) -> Operand:
    if kind == 'float':
        bits = _string(item, 'float bits')
        if len(bits) not in FLOAT_DIGITS or not re.fullmatch(r'[0-9a-f]+', bits):
            raise ValueError('float requires its IEEE bit pattern in lowercase hex')
        return Operand(kind, bits, type_name)
    if kind == 'integer':
        digits = _string(item, 'large integer')
        if not re.fullmatch(r'-?(?:0|[1-9][0-9]*)', digits):
            raise ValueError('large integer requires a decimal string')
        if len(digits.lstrip('-')) <= 20 and -(1 << 63) <= int(digits) <= (1 << 64) - 1:
            raise ValueError('large integer fits a 64-bit constant')
        return Operand(kind, digits, type_name)
    if kind == 'bytes':
        length = _index(item, 'byte storage length')
        if length > (1 << 64) - 1:
            raise ValueError('byte storage length exceeds u64')
        return Operand(kind, length, type_name)
    if kind == 'optional':
        if not type_name.startswith('?'):
            raise ValueError('optional payload requires an optional type')
        payload = _operand(item, depth + 1, version=version)
        if payload.kind != 'unsupported' and payload.type_name != type_name[1:]:
            raise ValueError('optional payload type mismatch')
        return Operand(kind, (payload,), type_name)
    if kind == 'bitpack':
        backing = _operand(item, depth + 1, version=version)
        if backing.kind not in ('constant', 'integer', 'undefined', 'unsupported'):
            raise ValueError('bitpack requires a backing integer')
        return Operand(kind, (backing,), type_name)
    fields = _object(item, kind)
    if kind == 'union':
        if fields.keys() != {'tag', 'payload'}:
            raise ValueError('invalid union value fields')
        payload = _operand(fields['payload'], depth + 1, version=version)
        if fields['tag'] is None:
            return Operand(kind, (payload,), type_name)
        return Operand(kind, (_operand(fields['tag'], depth + 1, version=version), payload), type_name)
    if kind == 'slice':
        if fields.keys() != {'pointer', 'length'} or not type_name.startswith(('[]', '[:')):
            raise ValueError('invalid slice value')
        pointer = _operand(fields['pointer'], depth + 1, version=version)
        length = _operand(fields['length'], depth + 1, version=version)
        if (pointer.kind not in ('pointer', 'undefined', 'unsupported')
                or length.kind not in ('constant', 'undefined', 'unsupported')):
            raise ValueError('invalid slice pointer or length')
        return Operand(kind, (pointer, length), type_name)
    if fields.keys() != {'base', 'offset'} or not type_name.startswith(('*', '[*', '?*', '?[*')):
        raise ValueError('invalid constant pointer')
    offset = _index(fields['offset'], 'pointer offset')
    if offset > (1 << 64) - 1:
        raise ValueError('pointer offset exceeds u64')
    base = _object(fields['base'], 'pointer base')
    if len(base) != 1 or not base.keys() <= POINTER_BASES:
        raise ValueError('pointer requires one base')
    (name, target), = base.items()
    index = None
    if name == 'declaration':
        target = _declaration(target)
        if not target.rsplit('::', 1)[1].startswith('@'):
            raise ValueError('pointer declaration requires a declaration offset')
    elif name == 'integer':
        if target is not True:
            raise ValueError('integer address marker must be true')
        target = None
    elif name in ('anonymous', 'comptime_field'):
        target = _operand(target, depth + 1, version=version)
    else:
        if name in ('field', 'element'):
            parent = _object(target, name)
            if parent.keys() != {'base', 'index'}:
                raise ValueError(f'invalid {name} pointer base')
            index = _index(parent['index'], f'{name} index')
            if index > (1 << 64) - 1:
                raise ValueError(f'{name} index exceeds u64')
            target = parent['base']
        target = _operand(target, depth + 1, version=version)
        if target.kind not in ('pointer', 'undefined', 'unsupported'):
            raise ValueError('derived pointer requires a pointer base')
    return Operand(kind, ConstantPointer(name, target, index, offset), type_name)


def _span(value: object) -> SourceSpan:
    span = _object(value, 'source span')
    if span.keys() - {'file', 'line', 'column', 'end_line', 'end_column'}:
        raise ValueError('unexpected source span fields')
    file = _string(span.get('file'), 'source file')
    line = _index(span.get('line'), 'source line', 1)
    column = _index(span.get('column'), 'source column', 1)
    end_line = end_column = None
    if 'end_line' in span or 'end_column' in span:
        end_line = _index(span.get('end_line'), 'source end line', 1)
        end_column = _index(span.get('end_column'), 'source end column', 1)
        if (end_line, end_column) < (line, column):
            raise ValueError('source span ends before it starts')
    return SourceSpan(file, line, column, end_line, end_column)


def _source(value: object) -> SourceLocation | None:
    if value is None:
        return None
    value = _object(value, 'source')
    span = _span({key: item for key, item in value.items() if key != 'context'})
    context = _object(value.get('context', {}), 'source context')
    if context.keys() - {'inline_calls', 'cleanup'}:
        raise ValueError('unexpected source context fields')
    inline_calls = context.get('inline_calls', [])
    cleanup = context.get('cleanup', False)
    if not isinstance(inline_calls, list) or type(cleanup) is not bool:
        raise ValueError('invalid inline call stack or cleanup marker')
    return SourceLocation(span.file, span.line, span.column, span.end_line, span.end_column,
                          tuple(_span(site) for site in inline_calls), cleanup)


def _integer_cast(value: object) -> IntegerCast | None:
    if value is None:
        return None
    fields = _object(value, 'integer cast')
    if fields.keys() != {'bits', 'signed'} or type(fields['signed']) is not bool:
        raise ValueError('invalid integer cast representation')
    bits = _index(fields['bits'], 'integer cast width')
    if bits > 65535:
        raise ValueError('integer cast width exceeds Zig integer type limit')
    return IntegerCast(bits, fields['signed'])


def _switch_cases(value: object, arms: int) -> SwitchCases | None:
    if value is None:
        return None
    if not isinstance(value, list) or arms - len(value) not in (0, 1):
        raise ValueError('switch case count disagrees with arms')
    cases = []
    complete = True
    for labels in value:
        if not isinstance(labels, list) or not labels:
            raise ValueError('expected a nonempty switch case')
        intervals = []
        for label in labels:
            if isinstance(label, list):
                if len(label) != 2:
                    raise ValueError('expected two switch range endpoints')
                low, high = label
            else:
                low = high = label
            if any(endpoint is not None and type(endpoint) is not int for endpoint in (low, high)):
                raise ValueError('invalid switch label')
            if low is None or high is None:
                complete = False
            elif low > high:
                raise ValueError('descending switch range')
            else:
                intervals.append((low, high))
        cases.append(tuple(intervals))
    return tuple(cases) if complete else None


def _field_origin(value: object, tag: str, operands: tuple[Operand, ...], result_type: object) -> FieldOrigin | None:
    direct = tag.startswith('struct_field_ptr_index_')
    if len(operands) != (1 if direct else 2):
        raise ValueError('invalid field pointer operands')
    if direct:
        index = int(tag[-1])
    else:
        field = operands[1]
        if field.kind != 'constant' or field.type_name != 'u32' or type(field.value) is not int or not 0 <= field.value < 2**32:
            raise ValueError('invalid field pointer index')
        index = field.value
    if value is None:
        return None
    if not isinstance(result_type, str) or not result_type.startswith('*'):
        raise ValueError('field origin requires a pointer result')
    origin = _object(value, 'field origin')
    if origin.keys() != {'container', 'index'} or type(origin['index']) is not int or origin['index'] != index:
        raise ValueError('invalid field origin index')
    return FieldOrigin(_sha256(origin['container'], 'field container identity'), index)


def _body(value: object, indices: set[str], references: set[str], functions: set[tuple[str, str | None]], version: int) -> list[Instruction]:
    if not isinstance(value, list):
        raise ValueError('body must be an array')
    body = []
    for raw in value:
        raw = _object(raw, 'instruction')
        labeled_switch = (version >= 8 and raw.get('tag') == 'switch_br'
                          or version >= 18 and raw.get('tag') == 'loop_switch_br')
        typed_cast = version >= 8 and raw.get('tag') in ('bit_cast', 'bit_cast_safe')
        fields = SWITCH_FIELDS if labeled_switch else CAST_FIELDS if typed_cast else INSTRUCTION_FIELDS
        field_pointer = version >= 10 and raw.get('tag') in FIELD_TAGS
        if field_pointer:
            fields = FIELD_FIELDS
        indexed_arg = version >= 11 and raw.get('tag') == 'arg'
        if indexed_arg:
            fields = INSTRUCTION_FIELDS | {'parameter_index'}
        payload_slot = version >= 12 and raw.get('tag') == 'errunion_payload_ptr_set'
        if payload_slot:
            fields = INSTRUCTION_FIELDS | {'payload_fields'}
        vector_op = (version >= 13 and raw.get('tag') in ('cmp_vector', 'reduce')
                     or version >= 18 and raw.get('tag') in ('cmp_vector_optimized', 'reduce_optimized'))
        if vector_op:
            fields = INSTRUCTION_FIELDS | {'vector_operation'}
        alignment_bytes = None
        if version >= 14 and raw.get('tag') == 'alloc':
            fields = INSTRUCTION_FIELDS | {'alignment_bytes'}
            alignment_bytes = raw.get('alignment_bytes')
            if (type(alignment_bytes) is not int or not 1 <= alignment_bytes <= 1 << 62
                    or alignment_bytes & (alignment_bytes - 1) or raw.get('operands') != [] or raw.get('arms') != []
                    or not isinstance(raw.get('result_type'), str) or not raw['result_type'].startswith('*')):
                raise ValueError('invalid stack allocation alignment')
        compare_exchange = version >= 15 and raw.get('tag') in ('cmpxchg_strong', 'cmpxchg_weak')
        if compare_exchange:
            fields = INSTRUCTION_FIELDS | {'atomic_order'}
        union_store = version >= 17 and raw.get('tag') == 'set_union_tag'
        if union_store:
            fields = INSTRUCTION_FIELDS | {'union_field'}
        projection = version >= 17 and raw.get('tag') == 'agg_field_val'
        if projection:
            fields = INSTRUCTION_FIELDS | {'union_member'}
        if raw.keys() != fields:
            raise ValueError('missing or unexpected instruction fields')
        index = str(_index(raw.get('index'), 'instruction index'))
        if index in indices:
            raise ValueError(f'duplicate instruction index: {index}')
        indices.add(index)
        tag = _string(raw.get('tag'), 'instruction tag')
        if tag.startswith('struct_field_ptr_index_') and tag not in DIRECT_FIELD_TAGS:
            raise ValueError('AIR has no field pointer tag beyond struct_field_ptr_index_3')
        origin = raw['origin']
        if origin is not None:
            if origin != 'error_trace_bookkeeping' or tag not in TRACE_BOOKKEEPING_TAGS:
                raise ValueError('invalid instruction origin')
            if tag == 'err_return_trace' and (raw['operands'] or raw['arms'] or raw['result_type'] != '*lang.StackTrace'):
                raise ValueError('invalid compiler trace restore')
            origin = 'error_trace_bookkeeping'
        operands = raw.get('operands')
        arms = raw.get('arms')
        if not isinstance(operands, list) or not isinstance(arms, list):
            raise ValueError('instruction operands and arms must be arrays')
        parameter_index = _index(raw['parameter_index'], 'parameter index') if indexed_arg else None
        if indexed_arg and (operands or arms or parameter_index > 0xffffffff):
            raise ValueError('invalid parameter instruction')
        if (typed_cast or labeled_switch) and len(operands) != 1:
            raise ValueError(f'{tag} requires one operand')
        call = tag in {'call', 'call_always_tail', 'call_never_tail', 'call_never_inline'}
        operands = tuple(_operand(item, external_callee=version >= 6 and call and index == 0, version=version)
                         for index, item in enumerate(operands))
        union_field = None
        if union_store:
            if len(operands) != 2 or arms or raw['result_type'] != 'void':
                raise ValueError('invalid union tag store')
            if raw['union_field'] is not None:
                field = _object(raw['union_field'], 'union field')
                if field.keys() != {'index', 'type'}:
                    raise ValueError('invalid union field')
                field_index = _index(field['index'], 'union field index')
                if field_index > 0xffffffff or operands[1].kind not in ('constant', 'unsupported', 'integer'):
                    raise ValueError('invalid union tag field')
                if operands[1].kind == 'constant' and (type(operands[1].value) is not int or not operands[1].type_name):
                    raise ValueError('expected typed union tag')
                union_field = UnionField(field_index, _string(field['type'], 'union payload type'))
        union_member = raw['union_member'] if projection else None
        if union_member is not None and (type(union_member) is not int or not -(1 << 63) <= union_member < 1 << 64
                or arms or len(operands) != 2 or operands[1].kind != 'constant'
                or type(operands[1].value) is not int or not 0 <= operands[1].value <= 0xffffffff
                or operands[1].type_name != 'u32'):
            raise ValueError('invalid projected union member')
        atomic_order = None
        if compare_exchange:
            orders = _object(raw['atomic_order'], 'compare-exchange order')
            if (orders.keys() != {'success', 'failure'} or len(operands) != 3 or arms
                    or not isinstance(raw['result_type'], str) or not raw['result_type'].startswith('?')):
                raise ValueError('invalid compare-exchange instruction')
            success = _string(orders['success'], 'compare-exchange success order')
            failure = _string(orders['failure'], 'compare-exchange failure order')
            # Zig Sema compares AtomicOrder discriminants before excluding release and acq_rel on failure.
            order = ('monotonic', 'acquire', 'release', 'acq_rel', 'seq_cst')
            if success not in order or failure not in ('monotonic', 'acquire', 'seq_cst') or order.index(failure) > order.index(success):
                raise ValueError('invalid compare-exchange order')
            atomic_order = CompareExchangeOrder(success, failure)
        operation = None
        if vector_op:
            operation = _string(raw['vector_operation'], 'vector operation')
            comparison = tag in ('cmp_vector', 'cmp_vector_optimized')
            valid = ('eq', 'neq', 'lt', 'lte', 'gt', 'gte') if comparison else ('And', 'Or', 'Xor', 'Min', 'Max', 'Add', 'Mul')
            if operation not in valid or arms or len(operands) != (2 if comparison else 1):
                raise ValueError('invalid vector operation')
        payload_fields = None
        if payload_slot:
            if len(operands) != 1 or arms or not isinstance(raw['result_type'], str):
                raise ValueError('invalid error union payload slot')
            if raw['payload_fields'] is not None:
                payload_fields = _index(raw['payload_fields'], 'error union payload field count')
                if payload_fields > 0xffffffff or not raw['result_type'].startswith('*'):
                    raise ValueError('invalid error union payload field count')
        if (origin is not None and tag == 'call_never_tail'
                and (len(operands) != 1 or operands[0].kind != 'function' or arms or raw['result_type'] != 'void')):
            raise ValueError('invalid compiler error return call')
        if (tag in {'br', 'repeat', 'try'} or version >= 18 and tag == 'switch_dispatch') and (not operands or operands[0].kind != 'ref'):
            raise ValueError(f'{tag} requires a reference as its first operand')
        if tag.startswith('call') and not operands:
            raise ValueError('call requires a callee operand')
        _check_arity(tag, operands)
        if version >= 19 and tag in ('borrow', 'lifetime_end') and (
                len(operands) != 1 or operands[0].kind != 'ref' or arms
                or (raw['result_type'] != 'void' if tag == 'lifetime_end'
                    else not isinstance(raw['result_type'], str) or not raw['result_type'].startswith('*'))):
            raise ValueError(f'invalid {tag} fact')
        pending = list(operands)
        while pending:
            operand = pending.pop()
            if isinstance(operand.value, tuple):
                pending.extend(operand.value)
            elif isinstance(operand.value, ConstantPointer) and isinstance(operand.value.target, Operand):
                pending.append(operand.value.target)
            elif operand.kind == 'ref':
                references.add(operand.value)
            elif operand.kind == 'function':
                functions.add((operand.value, None))
            elif isinstance(operand.value, FunctionTable):
                for field in operand.value.fields:
                    signature = CONST_POINTER_PREFIX.sub('', field.pointer_type, count=1)
                    functions.add((field.target, signature.removeprefix('noinline ')))
        body.append(Instruction(index, tag, '',
                                [_body(arm, indices, references, functions, version) for arm in arms],
                                operands=operands, source=_source(raw['source']),
                                result_type=_optional_string(raw['result_type'], 'result type'), origin=origin,
                                switch_cases=_switch_cases(raw['switch_cases'], len(arms)) if labeled_switch else None,
                                integer_cast=_integer_cast(raw['integer_cast']) if typed_cast else None,
                                parameter_index=parameter_index, payload_fields=payload_fields, vector_operation=operation, alignment_bytes=alignment_bytes, atomic_order=atomic_order, union_field=union_field, union_member=union_member,
                                field_origin=_field_origin(raw['field_origin'], tag, operands, raw['result_type']) if field_pointer else None))
    return body


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON field: {key}')
        result[key] = value
    return result


class InvalidExport(ValueError):
    pass


def parse_export(path: str | Path) -> dict[str, list[Function]]:
    functions, _ = read_export(path)
    return functions


def read_export(path: str | Path) -> tuple[dict[str, list[Function]], str]:
    digest = hashlib.sha256()
    records_digest = hashlib.sha256()
    result = {}
    function_refs = set()
    version = None
    complete = False
    with open(path, 'rb') as stream:
        for line_number, line in enumerate(stream, 1):
            digest.update(line)
            try:
                if not line.endswith(b'\n'):
                    raise ValueError('unterminated export record')
                record = _object(json.loads(line.decode('utf-8'), object_pairs_hook=_unique_object), 'record')
                kind = record.get('kind')
                if version is None:
                    _header(record)
                    version = record['version']
                    target_triple = record['target']
                elif complete:
                    raise ValueError('record after complete footer')
                elif kind == 'func':
                    binding = None
                    if version >= 7:
                        if 'binding' not in record:
                            raise ValueError('missing definition binding')
                        binding = _binding(record.pop('binding'))
                    if record.keys() - {'kind', 'id', 'decl', 'file', 'body', 'source_digest'}:
                        raise ValueError('unexpected function fields')
                    name = _sha256(record.get('id'), 'function id')
                    if name in result:
                        raise ValueError(f'duplicate function: {name}')
                    indices, references = set(), set()
                    body = _body(record.get('body'), indices, references, function_refs, version)
                    if not body:
                        raise ValueError('empty function body')
                    if version >= 11:
                        positions = [node.parameter_index for node in body if node.tag == 'arg']
                        if any(b <= a for a, b in zip(positions, positions[1:])):
                            raise ValueError('parameter indices must increase')
                    missing = references - indices
                    if missing:
                        raise ValueError(f'unresolved instruction references: {sorted(missing)}')
                    file = _string(record.get('file'), 'function file')
                    source_digest = record.get('source_digest')
                    if source_digest is not None:
                        source_digest = _sha256(source_digest, 'source digest')
                    result[name] = [Function(name, [], body, _declaration(record.get('decl'), file), file, source_digest,
                                             binding=binding, target=target_triple)]
                elif kind == 'unsupported_identity' and version >= 5:
                    if record.keys() != {'kind', 'decl', 'file', 'source_digest'}:
                        raise ValueError('invalid unsupported identity record')
                    file = _string(record['file'], 'function file')
                    declaration = _declaration(record['decl'], file)
                    source_digest = _sha256(record['source_digest'], 'source digest')
                    name = f'unsupported:{line_number}'
                    result[name] = [Function(name, [], [], declaration, file, source_digest, unsupported_identity=True)]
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
                raise InvalidExport(f'{path}:{line_number}: {exc}') from exc
    if not complete:
        raise InvalidExport(f'{path}: incomplete export')
    missing = {target for target, _ in function_refs} - result.keys()
    if missing:
        raise InvalidExport(f'{path}: unresolved function references: {sorted(missing)}')
    for target, signature in function_refs:
        binding = result[target][0].binding
        if signature is not None and binding is not None and binding.signature.removeprefix('noinline ') != signature:
            raise InvalidExport(f'{path}: function table signature disagrees with target {target}')
    return result, digest.hexdigest()


@dataclass(frozen=True)
class PackageSources:
    directory: Path
    module_directories: dict[str, Path]


def select_roots(functions: dict[str, list[Function]], source: Path, marker: bytes | None, *,
                 scope: Literal['file', 'module'] | PackageSources = 'file') -> list[str]:
    data = source.read_bytes()
    directories = scope.module_directories if isinstance(scope, PackageSources) else {'root': source.parent}
    package = scope.directory.resolve() if isinstance(scope, PackageSources) else None
    digests = {source: hashlib.sha256(data).hexdigest()}
    verified_paths: dict[tuple[str, str], Path | None] = {}
    declaration = None
    if marker is not None:
        if data.count(marker) != 1:
            raise ValueError(f'{source}: expected one entry marker')
        declaration = f'root:{source.name}::@{data.index(marker)}'
    roots = []
    for identity, bodies in functions.items():
        if len(bodies) != 1:
            continue
        function = bodies[0]
        file = function.source_file
        if file is None or function.declaration is None:
            continue
        namespace, _, local = function.declaration.partition(':')
        if namespace not in directories or not local.startswith(f'{file}::'):
            continue
        if scope == 'file' and file != source.name:
            continue
        key = namespace, file
        if key not in verified_paths:
            path = directories[namespace] / file
            if package is not None:
                path = path.resolve()
            verified_paths[key] = path if package is None or path.is_relative_to(package) else None
        path = verified_paths[key]
        if path is None:
            continue
        if path not in digests:
            digests[path] = hashlib.sha256(path.read_bytes()).hexdigest()
        if digests[path] != function.source_digest:
            raise ValueError(f'{path}: root source digest mismatch')
        if declaration is None or function.declaration == declaration:
            roots.append(identity)
    return sorted(roots)
