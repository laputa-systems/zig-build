"""The canonical state digest of checker/domain/state.zig, computed from the
reference's State objects: SHA-256 of canonical JSON in which every set or
mapping is an array sorted by the text of its elements."""

import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'air'))

from checker import (ActiveUnionField, AddressAlignment, ErrorName, NamedUnionTag, NullPointer, PointerOrder, ProjectedField,
                     State, Token, Value, WordRange)
from parser import FunctionTable

UNPORTED_FIELDS = ('allocation_providers', 'allocation_lengths', 'reviewed_backings', 'word_contents',
                   'byte_contents', 'arena_slots', 'ambiguous_arenas', 'maps', 'lists', 'list_storage',
                   'owner', 'extent')


def text(item: object) -> str:
    return json.dumps(item, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def ordered(items: list) -> list:
    return sorted(items, key=text)


def path(steps: tuple) -> list:
    return [[kind, index] for kind, index in steps]


def token(item: Token) -> list:
    return [item.region, path(item.path), list(item.borrow), item.identity]


def constant(item: object) -> list | None:
    if item is None:
        return None
    if type(item) is bool:
        return ['bool', item]
    if type(item) is int:
        return ['int', item]
    if type(item) is str:
        return ['str', item]
    if isinstance(item, NullPointer):
        return ['NullPointer', item.type_name]
    if isinstance(item, ErrorName):
        return ['ErrorName', item.name]
    if isinstance(item, AddressAlignment):
        return ['AddressAlignment', item.bytes]
    if isinstance(item, ProjectedField):
        return ['ProjectedField', [item.origin.container, item.origin.index], list(item.parent_borrow), item.parent_identity]
    if isinstance(item, WordRange):
        return ['WordRange', path(item.field), item.capacity, item.start, item.length]
    if isinstance(item, PointerOrder):
        return ['PointerOrder', item.left, item.right]
    if isinstance(item, ActiveUnionField):
        return ['ActiveUnionField', item.union_type, item.number, item.tag_type, [item.field.index, item.field.payload_type],
                None if item.capture is None else list(item.capture)]
    if isinstance(item, NamedUnionTag):
        return ['NamedUnionTag', item.tag_type, item.number]
    if isinstance(item, FunctionTable):
        return ['FunctionTable', item.pointer_type, [[field.target, field.pointer_type] for field in item.fields],
                item.declaration]
    raise ValueError(f'no canonical form for constant {type(item).__name__}')


def value(item: Value) -> dict:
    if not (type(item.length) is int or item.length in ('zero', 'unknown')):
        raise ValueError(f'no canonical form for length {type(item.length).__name__}')
    return {
        'array': None if item.array is None else list(item.array),
        'constant': constant(item.constant),
        'exit_kind': item.exit_kind,
        'fields': [value(field) for field in item.fields],
        'initialization': item.initialization,
        'length': item.length,
        'origin': None if item.origin is None else [item.origin[0], path(item.origin[1])],
        'poison': item.poison,
        'tokens': ordered([token(t) for t in item.tokens]),
    }


def canonical(state: State, *, signature: bool = False) -> str:
    unported = [name for name in UNPORTED_FIELDS if getattr(state, name)]
    if unported:
        raise ValueError(f'state fields without a canonical form: {", ".join(unported)}')
    document = {
        'byte_regions': ordered(list(state.byte_regions)),
        'env': ordered([[ref, value(item)] for ref, item in state.env.items()]),
        'flow': state.flow,
        'generation': ordered([[site, count] for site, count in state.generation.items()]),
        'kind': ordered([[region, kind] for region, kind in state.kind.items()]),
        'memory': ordered([[[region, path(steps)], value(item)] for (region, steps), item in state.memory.items()]),
        'merges': ordered(list(state.merges)),
        'result': value(state.result),
        'status': ordered([[region, list(location)] for region, location in state.status.items()]),
        'suspended': ordered([[token(item), [certainty, list(location)]] for item, (certainty, location) in state.suspended.items()]),
        'uncertain': ordered(list(state.uncertain)),
    }
    if state.callers:
        document['callers'] = [[ordered([[ref, value(item)] for ref, item in frame.env.items()]),
                                ordered([[ref, truth] for ref, truth in frame.assumptions.items()])]
                               for frame in state.callers]
    if signature:
        del document['merges']
    else:
        document['assumptions'] = ordered([[ref, truth] for ref, truth in state.assumptions.items()])
    return text(document)


def state_digest(state: State) -> str:
    return hashlib.sha256(canonical(state).encode()).hexdigest()
