import dataclasses
import operator
import re
from collections.abc import Callable, Iterable, Iterator
from typing import Literal, NotRequired, TypedDict

if __package__:
    from .contracts import DEBUG_ALLOCATOR_RECEIVER, RETAINED_DEBUG_ALLOCATOR_RECEIVER, DEBUG_ALLOCATOR_SOURCE, reviewed_debug_table, has_reviewed_page_table, initializes_reviewed_backing
    from .declared_contracts import DECLARED, BoundContract, CallSite, Implementation, Interface, InterfaceField, TablePolicy
    from .liveness import live_after
    from .table_dispatch import TableDispatch, field_index
    from .ordered_effects import (ArrayPointer, CallEffect, FieldPointer, GuardedExit, IndexedUpdate, LocalSlot, OrderedEffects,
                                  ReadEffect, WriteEffect, array_pointer_type, infer_indexed_update, infer_ordered_effects)
    from .parametric_summary import (PARAM_BUCKET_LIMIT, PARAM_CACHE_LIMIT, ParametricRecorder, ParametricSummary, ReturnSpec,
                                     SymAgg, SymAggVal, SymArgVal, SymCall, SymConst, SymIter, SymPtr, SymPtrArg, SymRangeLoop,
                                     _is_expr, record_instruction as param_record_instruction,
                                     replay_summary as param_replay_summary)
    from .parser import ConstantPointer, ExternalFunction, FieldOrigin, Function, FunctionPointer, FunctionTable, Instruction, Operand, SwitchCases, UNINTERPRETED_OPERAND_KINDS, UnionField
    from .structured import TYPE_PREFIX_TAGS
else:
    from contracts import DEBUG_ALLOCATOR_RECEIVER, RETAINED_DEBUG_ALLOCATOR_RECEIVER, DEBUG_ALLOCATOR_SOURCE, reviewed_debug_table, has_reviewed_page_table, initializes_reviewed_backing
    from declared_contracts import DECLARED, BoundContract, CallSite, Implementation, Interface, InterfaceField, TablePolicy
    from liveness import live_after
    from table_dispatch import TableDispatch, field_index
    from ordered_effects import (ArrayPointer, CallEffect, FieldPointer, GuardedExit, IndexedUpdate, LocalSlot, OrderedEffects,
                                  ReadEffect, WriteEffect, array_pointer_type, infer_indexed_update, infer_ordered_effects)
    from parametric_summary import (PARAM_BUCKET_LIMIT, PARAM_CACHE_LIMIT, ParametricRecorder, ParametricSummary, ReturnSpec,
                                    SymAgg, SymAggVal, SymArgVal, SymCall, SymConst, SymIter, SymPtr, SymPtrArg, SymRangeLoop,
                                    _is_expr, record_instruction as param_record_instruction,
                                    replay_summary as param_replay_summary)
    from parser import ConstantPointer, ExternalFunction, FieldOrigin, Function, FunctionPointer, FunctionTable, Instruction, Operand, SwitchCases, UNINTERPRETED_OPERAND_KINDS, UnionField
    from structured import TYPE_PREFIX_TAGS


type Location = (tuple[int, int] | tuple[int, int, str] | tuple[int, int, str, str]
                 | tuple[int, int, str, str, int, int])
type InputOperand = str | Operand


type Count = int | Literal['many']
REGION_LIMIT = 4096


@dataclasses.dataclass(frozen=True)
class CorpusCapability:
    export_digest: str
    reviewed_fixtures: bool = False
    intern_pool: bool = False


class CheckResult(TypedDict):
    function: str
    verdict: str
    violations: list[tuple[str, Location, Location, Location]]
    unproven: list[str]
    contracts: list[str]
    contract_instances: list[str]
    reached_instances: NotRequired[list[str]]
    interpreted_instances: NotRequired[list[str]]
    interpreted_instance_count: NotRequired[int]
    trusted_instance_count: NotRequired[int]
    trusted_only_instances: NotRequired[list[str]]
    trusted_only_instance_count: NotRequired[int]
    missing: list[str]
    unresolved: list[tuple[str, Location, str]]
    requirements: list[Requirement]
    discharged: list[str]
    alternatives: int
    merges: list[str]
    visits: int
    iterations: int


type Requirement = tuple[str, str, tuple[tuple[str, int | str], ...], tuple[str, ...]]


@dataclasses.dataclass(frozen=True, order=True)
class Token:
    region: str
    path: tuple[tuple[str, int | str], ...]
    borrow: Location
    identity: str = ''


@dataclasses.dataclass(frozen=True, order=True)
class ObservedByteCount:
    region: str


type SliceLength = int | ObservedByteCount | Literal['zero', 'unknown']
type Initialization = Literal['definite', 'partial']


@dataclasses.dataclass(frozen=True, order=True)
class ErrorName:
    name: str


@dataclasses.dataclass(frozen=True, order=True)
class NullPointer:
    type_name: str


@dataclasses.dataclass(frozen=True, order=True)
class AllocatorHandle:
    constructor: str
    marker: str = ''


@dataclasses.dataclass(frozen=True, order=True, kw_only=True)
class CallbackAllocatorHandle(AllocatorHandle):
    callbacks: tuple[FunctionPointer, ...]


@dataclasses.dataclass(frozen=True, order=True)
class NamedCallbackSlot:
    declaration: str
    field: int
    callback: FunctionPointer


@dataclasses.dataclass(frozen=True, order=True)
class InterfaceSlot:
    table: FunctionTable
    field: int


@dataclasses.dataclass(frozen=True, order=True)
class ProjectedField:
    origin: FieldOrigin
    parent_borrow: Location
    parent_identity: str


@dataclasses.dataclass(frozen=True, order=True)
class WordRange:
    field: tuple[tuple[str, int | str], ...]
    capacity: int
    start: int
    length: int


@dataclasses.dataclass(frozen=True, order=True)
class AddressAlignment:
    bytes: int


@dataclasses.dataclass(frozen=True, order=True)
class UnionPayload:
    union_type: str
    tag_type: str
    members: tuple[tuple[int, int], ...]

    def in_arm(self, cases: SwitchCases, arm: int) -> UnionPayload:
        def arm_for(tag: int) -> int:
            return next((i for i, labels in enumerate(cases) if any(lo <= tag <= hi for lo, hi in labels)), len(cases))
        return UnionPayload(self.union_type, self.tag_type, tuple(pair for pair in self.members if arm_for(pair[0]) == arm))

    def restrict(self, value: Value, *, grouped: bool) -> Value:
        live = {index for _, index in self.members}
        if not live or max(live) >= len(value.fields):
            return Value(poison=True)
        if grouped and any(value.fields[i] != value.fields[self.members[0][1]] for i in live):
            return Value(poison=True)
        fields = tuple(field if index in live else Value(poison=True) for index, field in enumerate(value.fields))
        tokens = frozenset(token for index, field in enumerate(fields) if index in live for token in field.tokens)
        return dataclasses.replace(value, fields=fields, tokens=tokens, constant=self)


@dataclasses.dataclass(frozen=True, order=True)
class CountTest:
    count: ObservedByteCount
    zero_when: bool


@dataclasses.dataclass(frozen=True, order=True)
class IntegerAddress:
    """A constant pointer made from a nonzero integer, such as the aligned address a zero-byte allocation returns.
    It names no object: a load or store through it is unknown-provenance, and a slice of it can only be empty."""
    address: int


def many_pointer_type(name: str | None) -> bool:
    """A plain many-item pointer type, `[*]T` or `[*]const T`, without alignment, sentinel or address space."""
    return name is not None and name.startswith('[*]') and not name.startswith(('[*]align(', '[*]const align(', '[*]addrspace('))


def integer_address(operand: InputOperand) -> IntegerAddress | None:
    if (isinstance(operand, Operand) and operand.kind == 'pointer' and isinstance(operand.value, ConstantPointer)
            and operand.value.base == 'integer' and operand.value.target is None and operand.value.index is None
            and 0 < operand.value.offset < 2**64 and operand.type_name is not None
            and operand.type_name.startswith(('*', '[*]'))):
        return IntegerAddress(operand.value.offset)
    return None


@dataclasses.dataclass(frozen=True, order=True)
class EmptySlicePointer:
    pointer_type: str


@dataclasses.dataclass(frozen=True, order=True)
class NamedUnionTag:
    tag_type: str
    number: int | None


@dataclasses.dataclass(frozen=True, order=True)
class ActiveUnionField:
    union_type: str
    number: int
    tag_type: str
    field: UnionField
    capture: tuple[str, str, str] | None = None


@dataclasses.dataclass(frozen=True, order=True)
class PointerOrder:
    left: str
    right: str


type Constant = IntegerAddress | EmptySlicePointer | CountTest | NamedUnionTag | ObservedByteCount | ActiveUnionField | AddressAlignment | WordRange | bool | int | str | NullPointer | AllocatorHandle | ProjectedField | ErrorName | FunctionPointer | FunctionTable | NamedCallbackSlot | InterfaceSlot | UnionPayload | PointerOrder | None


@dataclasses.dataclass
class Value:
    tokens: frozenset[Token] = frozenset()
    fields: tuple[Value, ...] = ()
    origin: tuple[str, tuple[tuple[str, int | str], ...]] | None = None
    poison: bool = False
    exit_kind: Literal['normal', 'success', 'error', 'unknown'] = 'normal'
    length: SliceLength = 'unknown'
    constant: Constant = None
    initialization: Initialization = 'definite'
    array: tuple[int, str, Literal['pointer', 'slice', 'literal']] | None = None


def aggregate(fields: tuple[Value, ...]) -> Value:
    return Value(frozenset(token for field in fields for token in field.tokens), fields,
                 poison=any(field.poison for field in fields))


def nested_values(value: Value) -> Iterator[Value]:
    yield value
    for field in value.fields:
        yield from nested_values(field)


def contains_arena(value: Value, marker: str) -> bool:
    return value.constant == marker or any(contains_arena(field, marker) for field in value.fields)


FRAME_STACK_MARKER = '__frame_stack__:'
ENV_SLOT_MARKER = '__env_slot__:'
FRAME_ID_MARKER = '__frame_id__:'
RANGE_CACHE_LIMIT = 256


def frame_slot_maps(state: 'State', frame: str) -> tuple[dict[str, str], dict[str, str]]:
    prefix = 'stack:' + frame + ':'
    to_slot: dict[str, str] = {}
    from_slot: dict[str, str] = {}
    for ref, value in sorted(state.env.items()):
        if len(value.tokens) == 1 and not value.poison and value.initialization == 'definite':
            token, = value.tokens
            if token.region.startswith(prefix) and not token.path and token.region not in to_slot:
                marker = ENV_SLOT_MARKER + ref
                to_slot[token.region] = marker
                from_slot[marker] = token.region
    return to_slot, from_slot


def norm_region(region: str, frame: str, to_slot: dict[str, str] | None = None) -> str:
    if to_slot is not None and region in to_slot:
        return to_slot[region]
    prefix = 'stack:' + frame + ':'
    return FRAME_STACK_MARKER + region[len(prefix):] if region.startswith(prefix) else region


def inst_region(region: str, frame: str, from_slot: dict[str, str] | None = None) -> str:
    if from_slot is not None and region in from_slot:
        return from_slot[region]
    return 'stack:' + frame + ':' + region[len(FRAME_STACK_MARKER):] if region.startswith(FRAME_STACK_MARKER) else region


def norm_identity(identity: str, frame: str) -> str:
    prefix = frame + ':'
    return FRAME_ID_MARKER + identity[len(prefix):] if identity.startswith(prefix) else identity


def inst_identity(identity: str, frame: str) -> str:
    return frame + ':' + identity[len(FRAME_ID_MARKER):] if identity.startswith(FRAME_ID_MARKER) else identity


def norm_token(token: Token, frame: str, to_slot: dict[str, str] | None = None) -> Token:
    region = norm_region(token.region, frame, to_slot)
    identity = norm_identity(token.identity, frame)
    if region == token.region and identity == token.identity:
        return token
    return Token(region, token.path, token.borrow, identity)


def inst_token(token: Token, frame: str, from_slot: dict[str, str] | None = None) -> Token:
    region = inst_region(token.region, frame, from_slot)
    identity = inst_identity(token.identity, frame)
    if region == token.region and identity == token.identity:
        return token
    return Token(region, token.path, token.borrow, identity)


def norm_value(value: Value, frame: str, to_slot: dict[str, str] | None = None, *, strip_origin: bool = False) -> Value:
    tokens = frozenset(norm_token(token, frame, to_slot) for token in value.tokens) if value.tokens else value.tokens
    fields = tuple(norm_value(field, frame, to_slot, strip_origin=strip_origin) for field in value.fields) if value.fields else value.fields
    origin = None if strip_origin or value.origin is None else (norm_region(value.origin[0], frame, to_slot), value.origin[1])
    constant = value.constant
    if isinstance(constant, ProjectedField):
        parent_identity = norm_identity(constant.parent_identity, frame)
        if parent_identity != constant.parent_identity:
            constant = ProjectedField(constant.origin, constant.parent_borrow, parent_identity)
    return dataclasses.replace(value, tokens=tokens, fields=fields, origin=origin, constant=constant)


def inst_value(value: Value, frame: str, from_slot: dict[str, str] | None = None) -> Value:
    tokens = frozenset(inst_token(token, frame, from_slot) for token in value.tokens) if value.tokens else value.tokens
    fields = tuple(inst_value(field, frame, from_slot) for field in value.fields) if value.fields else value.fields
    origin = (inst_region(value.origin[0], frame, from_slot), value.origin[1]) if value.origin is not None else None
    constant = value.constant
    if isinstance(constant, ProjectedField):
        parent_identity = inst_identity(constant.parent_identity, frame)
        if parent_identity != constant.parent_identity:
            constant = ProjectedField(constant.origin, constant.parent_borrow, parent_identity)
    return dataclasses.replace(value, tokens=tokens, fields=fields, origin=origin, constant=constant)


def has_frame_token(value: Value, frame: str) -> bool:
    prefix = 'stack:' + frame + ':'
    return any(token.region.startswith(prefix) for item in nested_values(value) for token in item.tokens)


@dataclasses.dataclass(frozen=True)
class RangeStep:
    index: int
    mem_reads: tuple[tuple[str, Path, Value, bool], ...]
    read_kinds: tuple[tuple[str, str | None], ...]
    used_tokens: tuple[Token, ...]
    field_parent_tokens: tuple[Token, ...]
    writes: tuple[tuple[Value, Value, str | None, bool], ...]
    reached: frozenset[str]
    interpreted: frozenset[str]
    contracts: frozenset[str]
    contract_instances: frozenset[str]


@dataclasses.dataclass
class RangeEntry:
    counter_slot: tuple[str, Path]
    counter_type: str | None
    steps: dict[int, RangeStep] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class RangeLoopCache:
    probe_cells: tuple[tuple[str, Path], ...] = ()
    entries: dict[tuple, RangeEntry] = dataclasses.field(default_factory=dict)


class RangeRecorder:
    def __init__(self, frame: str, counter_slot: tuple[str, Path], entry_regions: frozenset[str], to_slot: dict[str, str]):
        self.frame = frame
        self.counter_slot = counter_slot
        self.entry_regions = entry_regions
        self.to_slot = to_slot
        self.disqualified = False
        self.mem_reads: dict[tuple[str, Path], tuple[Value, bool]] = {}
        self.written_cells: set[tuple[str, Path]] = set()
        self.read_kinds: dict[str, str | None] = {}
        self.used_tokens: set[Token] = set()
        self.field_parent_tokens: set[Token] = set()
        self.writes: list[tuple[Value, Value, str | None, bool]] = []
        self.in_store = False

    def record_cell_read(self, region: str, path: Path, value: Value, keep_origin: bool = False) -> None:
        if self.disqualified or region not in self.entry_regions:
            return
        cell = (region, path)
        if cell == self.counter_slot or cell in self.written_cells:
            return
        if region.endswith(SUMMARY) or any(index == '?' for _, index in path):
            self.disqualified = True
            return
        key = (norm_region(region, self.frame, self.to_slot), path)
        if key not in self.mem_reads:
            self.mem_reads[key] = (norm_value(value, self.frame, self.to_slot, strip_origin=not keep_origin), keep_origin)
        elif keep_origin and not self.mem_reads[key][1]:
            self.mem_reads[key] = (norm_value(value, self.frame, self.to_slot, strip_origin=False), True)

    def record_use(self, state: 'State', value: Value, write: bool) -> None:
        if self.disqualified:
            return
        if value.poison or value.initialization != 'definite' or not value.tokens:
            self.disqualified = True
            return
        for token in value.tokens:
            if token.region not in self.entry_regions:
                continue
            kind = state.kind.get(token.region)
            if kind == 'param' or (write and kind == 'const') or token.region in state.status or token.region in state.uncertain:
                self.disqualified = True
                return
            self.read_kinds[norm_region(token.region, self.frame, self.to_slot)] = kind
            self.used_tokens.add(norm_token(token, self.frame, self.to_slot))

    def record_field_parent(self, token: Token) -> None:
        if self.disqualified or token.region not in self.entry_regions:
            return
        self.field_parent_tokens.add(norm_token(token, self.frame, self.to_slot))

    def record_store(self, address: Value, value: Value, store_type: str | None, has_word_write: bool) -> None:
        if self.disqualified:
            return
        if address.poison or address.initialization != 'definite' or len(address.tokens) != 1:
            self.disqualified = True
            return
        token, = address.tokens
        if token.region not in self.entry_regions:
            return
        if token.region.endswith(SUMMARY) or any(index == '?' for _, index in token.path):
            self.disqualified = True
            return
        cell = (token.region, token.path)
        if cell == self.counter_slot:
            return
        if not token.region.startswith('stack:' + self.frame + ':') and has_frame_token(value, self.frame):
            self.disqualified = True
            return
        if any(tok.region not in self.entry_regions for item in nested_values(value) for tok in item.tokens):
            self.disqualified = True
            return
        self.written_cells.add(cell)
        self.writes.append((norm_value(address, self.frame, self.to_slot), norm_value(value, self.frame, self.to_slot),
                            store_type, has_word_write))


def empty(value: Value) -> bool:
    return (not value.tokens and not value.fields and not value.poison and value.origin is None
            and value.exit_kind == 'normal' and value.length == 'unknown' and value.constant is None
            and value.initialization == 'definite' and value.array is None)


type Path = tuple[tuple[str, int | str], ...]
type TokenKey = tuple[str, tuple[tuple[str, str], ...], Location, str]
type PlaceKey = tuple[str, tuple[tuple[str, str], ...]]
type Canonical = tuple[tuple[TokenKey, ...], tuple[Canonical, ...], tuple[str, Path] | None, bool, str, SliceLength, tuple[str, Constant], Initialization, tuple[int, str, str] | None]
type CanonicalCache = dict[int, tuple[Value, Canonical]]


def union(values: Iterable[Value]) -> Value:
    input_values = list(values)
    values = [value for value in input_values if not empty(value)]
    if not values:
        return Value()
    absent = len(values) != len(input_values)
    lengths = {len(v.fields) for v in values}
    fields = ()
    if len(lengths) == 1:
        length = next(iter(lengths))
        fields = tuple(union(v.fields[i] for v in values) for i in range(length))
    origins = {v.origin for v in values}
    kinds = {v.exit_kind for v in values}
    slice_lengths = {v.length for v in values}
    constants = {(type(v.constant).__name__, v.constant) for v in values}
    if (absent or len(constants) != 1) and any(isinstance(v.constant, ActiveUnionField) for v in values):
        return Value(frozenset(t for v in values for t in v.tokens), poison=True)
    initializations = {v.initialization for v in values}
    arrays = {v.array for v in values}
    exit_kind = kinds.pop() if len(kinds) == 1 and not absent else 'unknown' if kinds - {'normal'} else 'normal'
    return Value(frozenset(t for v in values for t in v.tokens), fields, origins.pop() if len(origins) == 1 else None,
                 any(v.poison for v in values) or len(lengths) > 1 or absent, exit_kind,
                 slice_lengths.pop() if len(slice_lengths) == 1 else 'unknown', constants.pop()[1] if len(constants) == 1 else None,
                 'partial' if absent or 'partial' in initializations else 'definite',
                 arrays.pop() if len(arrays) == 1 and not absent else None)


@dataclasses.dataclass(frozen=True)
class AllocationProvider:
    constructor: str
    region: str
    path: Path
    callbacks: tuple[FunctionPointer, ...]


def allocation_provider(handle: Value) -> AllocationProvider | None:
    if (not isinstance(handle.constant, AllocatorHandle) or handle.poison
            or handle.initialization != 'definite' or len(handle.tokens) != 1):
        return None
    if handle.fields and not isinstance(handle.constant, CallbackAllocatorHandle):
        return None
    if isinstance(handle.constant, CallbackAllocatorHandle):
        if len(handle.fields) != 2 or not handle.constant.callbacks:
            return None
        context, table = handle.fields
        if (context.tokens != handle.tokens or context.poison or context.initialization != 'definite'
                or not isinstance(table.constant, FunctionTable) or table.constant.pointer_type != '*const mem.Allocator.VTable'
                or table.constant.fields != handle.constant.callbacks or table.poison or table.initialization != 'definite'):
            return None
    token, = handle.tokens
    if token.region.endswith(SUMMARY) or any(index == '?' for _, index in token.path):
        return None
    callbacks = handle.constant.callbacks if isinstance(handle.constant, CallbackAllocatorHandle) else ()
    return AllocationProvider(handle.constant.constructor, token.region, token.path, callbacks)


def interface_provider(handle: Value) -> AllocationProvider | None:
    provider = allocation_provider(handle)
    if (provider is not None or handle.constant is not None or handle.poison
            or handle.initialization != 'definite' or len(handle.tokens) != 1):
        return provider
    token, = handle.tokens
    if not token.region.startswith('param:') or token.path:
        return None
    if handle.fields and handle.fields != parameter_handle(token).fields:
        return None
    return AllocationProvider(ALLOCATOR_INTERFACE, token.region, (), ())


KEY_TABLE_STORAGE = 'key-table-storage'


def key_table_receiver(token: Token) -> bool:
    """A key table's receiver is one named stack cell: a frame region, not a summary, reached through fields only."""
    return (token.region.startswith('stack:') and not token.region.endswith(SUMMARY)
            and all(step[0] == 'field' and type(step[1]) is int for step in token.path))


def parameter_handle(token: Token) -> Value:
    return Value(frozenset({token}), fields=tuple(Value(frozenset({dataclasses.replace(token, path=(('field', index),))}))
                                                  for index in range(2)))


@dataclasses.dataclass
class MapSummary:
    keys: frozenset[Token] = frozenset()
    tables: frozenset[str] = frozenset()
    empty: bool = True
    entries: tuple['KeyEntry', ...] | None = None
    table_shape: tuple[int, int] | None = None


@dataclasses.dataclass(frozen=True)
class KeyEntry:
    token: Token | None
    length: SliceLength
    value: int | None
    inserted_bytes: bytes | None


@dataclasses.dataclass
class State:
    env: dict[str, Value] = dataclasses.field(default_factory=dict)
    memory: dict[tuple[str, tuple[tuple[str, int | str], ...]], Value] = dataclasses.field(default_factory=dict)
    status: dict[str, Location] = dataclasses.field(default_factory=dict)
    uncertain: set[str] = dataclasses.field(default_factory=set)
    kind: dict[str, str] = dataclasses.field(default_factory=dict)
    owner: dict[str, frozenset[str]] = dataclasses.field(default_factory=dict)
    extent: dict[str, str] = dataclasses.field(default_factory=dict)
    allocation_providers: dict[str, AllocationProvider | None] = dataclasses.field(default_factory=dict)
    allocation_lengths: dict[str, int | ObservedByteCount] = dataclasses.field(default_factory=dict)
    reviewed_backings: set[str] = dataclasses.field(default_factory=set)
    word_contents: dict[str, tuple[Path, tuple[int | None, ...]]] = dataclasses.field(default_factory=dict)
    byte_contents: dict[tuple[str, int], bytes] = dataclasses.field(default_factory=dict)
    generation: dict[str, int] = dataclasses.field(default_factory=dict)
    suspended: dict[Token, tuple[str, Location]] = dataclasses.field(default_factory=dict)
    assumptions: dict[str, bool] = dataclasses.field(default_factory=dict)
    byte_regions: set[str] = dataclasses.field(default_factory=set)
    arena_slots: dict[str, tuple[str, Path] | None] = dataclasses.field(default_factory=dict)
    ambiguous_arenas: set[str] = dataclasses.field(default_factory=set)
    maps: dict[frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], MapSummary] = dataclasses.field(default_factory=dict)
    lists: dict[frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], tuple[Count, Count]] = dataclasses.field(default_factory=dict)
    list_storage: dict[frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], str] = dataclasses.field(default_factory=dict)
    callers: list['Frame'] = dataclasses.field(default_factory=list)
    merges: frozenset[str] = frozenset()
    loc: Location = (0, 0)
    flow: str = ''
    result: Value = dataclasses.field(default_factory=Value)
    trace: 'summary_infer.Trace | None' = None


@dataclasses.dataclass
class Frame:
    env: dict[str, Value]
    assumptions: dict[str, bool] = dataclasses.field(default_factory=dict)


def clone_map(map_key: frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], summary: MapSummary) -> tuple[frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], MapSummary]:
    return map_key, MapSummary(frozenset(summary.keys), frozenset(summary.tables), summary.empty, summary.entries,
                               summary.table_shape)


def clone_frame(frame: Frame) -> Frame:
    return Frame(dict(frame.env), dict(frame.assumptions))


def clone_state(state: State) -> State:
    return type(state)(env=dict(state.env), memory=dict(state.memory), status=dict(state.status), uncertain=set(state.uncertain),
                 kind=dict(state.kind), owner=dict(state.owner), extent=dict(state.extent), allocation_providers=dict(state.allocation_providers), allocation_lengths=dict(state.allocation_lengths), byte_contents=dict(state.byte_contents), word_contents=dict(state.word_contents), reviewed_backings=set(state.reviewed_backings), generation=dict(state.generation), suspended=dict(state.suspended),
                 assumptions=dict(state.assumptions),
                 byte_regions=set(state.byte_regions), arena_slots=dict(state.arena_slots), ambiguous_arenas=set(state.ambiguous_arenas), maps=dict(clone_map(key, summary) for key, summary in state.maps.items()),
                 lists=dict(state.lists), list_storage=dict(state.list_storage), callers=[clone_frame(frame) for frame in state.callers], merges=state.merges,
                 loc=state.loc, flow=state.flow, result=state.result, trace=state.trace)


def parts(text: str) -> list[str]:
    result = []
    start = 0
    stack = []
    quote = False
    escape = False
    pairs = {')': '(', ']': '[', '}': '{', '>': '<'}
    for i, ch in enumerate(text):
        if quote:
            if escape:
                escape = False
            elif ch == '\\':
                escape = True
            elif ch == '"':
                quote = False
        elif ch == '"':
            quote = True
        elif ch in '([{<':
            stack.append(ch)
        elif ch in pairs and stack and stack[-1] == pairs[ch]:
            stack.pop()
        elif ch == ',' and not stack:
            result.append(text[start:i].strip())
            start = i + 1
    result.append(text[start:].strip().removesuffix(')'))
    return result


def operand_type(operand: InputOperand) -> str:
    if isinstance(operand, str):
        return operand
    if operand.kind == 'type' and isinstance(operand.value, str):
        return operand.value
    return operand.type_name or ''


def unsigned_width(name: str | None) -> int:
    if name == 'usize':
        return 64
    match = re.fullmatch(r'u([0-9]{1,4})', name or '')
    return int(match[1]) if match and int(match[1]) <= 4096 else 0


def integer_bounds(name: str | None) -> tuple[int, int] | None:
    match = re.fullmatch(r'([ui])(size|[0-9]{1,5})', name or '')
    if not match or (match[2] != 'size' and int(match[2]) > 65535):
        return None
    bits = 64 if match[2] == 'size' else int(match[2])
    if match[1] == 'u':
        return 0, (1 << bits) - 1
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if bits else (0, 0)


def integer_bytes(name: str) -> int | None:
    match = re.fullmatch(r'[ui](size|8|16|32|64|128)', name)
    return None if match is None else 8 if match[1] == 'size' else int(match[1]) // 8


def wrap_integer(number: int, bounds: tuple[int, int]) -> int:
    low, high = bounds
    return (number - low) % (high - low + 1) + low


def pointer_type(operand: InputOperand) -> bool:
    return bool(re.search(r'(^|[,( <])(?:\*|\[\*|\[\]|\?\*|\?\[)', operand_type(operand)))


def byte_type(operand: InputOperand) -> bool:
    return bool(re.search(r'\[\]\s*(?:const\s+)?u8|\[\*\]\s*(?:const\s+)?u8|\[\d+\]\s*(?:const\s+)?u8',
                          operand_type(operand)))


def operand_ref(operand: InputOperand) -> str | None:
    if isinstance(operand, Operand):
        return operand.value if operand.kind == 'ref' and isinstance(operand.value, str) else None
    ref = re.fullmatch(r'%([0-9]+)!?', operand.strip().rstrip(')'))
    return ref[1] if ref else None


def branch_target(node: Instruction) -> str | None:
    if node.operands is not None:
        return operand_ref(node.operands[0]) if node.operands else None
    match = re.search(r'%([0-9]+)', node.text)
    return match[1] if match else None


def structured_uses(node: Instruction) -> Iterable[str]:
    assert node.operands is not None
    inputs = node.operands[1:] if node.tag in ('br', 'repeat') else node.operands
    return (ref for operand in inputs if (ref := operand_ref(operand)) is not None)


def byte_offset(token: Token) -> int | None:
    if not token.path:
        return 0
    if len(token.path) == 1:
        kind, index = token.path[0]
        if kind == 'elem' and type(index) is int and index >= 0:
            return index
    return None


def live_byte_span(state: State, value: Value) -> tuple[str, int, int] | None:
    if value.poison or value.initialization != 'definite' or len(value.tokens) != 1:
        return None
    token = next(iter(value.tokens))
    if token.region in state.status or token.region in state.uncertain:
        return None
    literal = (token.region == 'global:literal-bytes#0' and state.kind.get(token.region) == 'const'
               and value.array is not None and value.array[1:] == ('u8', 'literal'))
    if token.region.endswith(SUMMARY) and not literal:
        return None
    start = byte_offset(token)
    length = 0 if value.length == 'zero' else value.length
    if start is None or type(length) is not int or length < 0:
        return None
    if value.array is not None and (literal or (state.kind.get(token.region) == 'stack' and value.array[1] == 'u8')):
        extent = value.array[0]
    elif state.kind.get(token.region) == 'heap' and token.region in state.byte_regions:
        extent = state.allocation_lengths.get(token.region)
    else:
        return None
    if type(extent) is not int or start + length > extent:
        return None
    return token.region, start, length


def known_bytes(state: State, value: Value) -> bytes | None:
    span = live_byte_span(state, value)
    if span is None:
        return None
    region, start, length = span
    if state.kind[region] == 'heap':
        data = state.byte_contents.get((region, start))
        return data[:length] if data is not None and len(data) >= length else None
    if state.kind[region] != 'stack':
        return None
    array = state.memory.get((region, ()))
    if (array is None or array.poison or array.initialization != 'definite' or value.array is None
            or len(array.fields) != value.array[0] or any(index == '?' for r, path in state.memory
                                                          if r == region for _, index in path)):
        return None
    fields = array.fields[start:start + length]
    if any(field.poison or field.initialization != 'definite' or type(field.constant) is not int
           or not 0 <= field.constant <= 255 for field in fields):
        return None
    return bytes(field.constant for field in fields)


def forget_written_bytes(state: State, destination: Value, span: tuple[str, int, int] | None = None):
    if not state.byte_contents:
        return
    if destination.poison or not destination.tokens:
        state.byte_contents.clear()
        return
    regions = {token.region for token in destination.tokens}
    if not regions & state.byte_regions:
        return
    for (region, start), data in tuple(state.byte_contents.items()):
        if region in regions and (span is None or region != span[0]
                                  or (start < span[1] + span[2] and span[1] < start + len(data))):
            del state.byte_contents[(region, start)]


def counted_iterations(node: Instruction, state: State) -> int | None:
    if node.tag != 'loop' or node.operands != () or len(node.arms) != 1:
        return None
    body = node.arms[0]
    if len(body) != 5:
        return None
    load, block, add, store, repeat = body
    if ([load.tag, block.tag, add.tag, repeat.tag] != ['load', 'block', 'add', 'repeat']
            or store.tag not in ('store', 'store_safe') or load.result_type != 'usize'
            or not load.operands or len(load.operands) != 1 or load.operands[0].kind != 'ref'
            or block.operands != () or len(block.arms) != 1 or len(block.arms[0]) not in (3, 4)
            or add.result_type != 'usize'
            or add.operands != (Operand('ref', load.number), Operand('constant', 1, 'usize'))
            or store.operands != (load.operands[0], Operand('ref', add.number))
            or repeat.operands != (Operand('ref', node.number),)):
        return None
    guarded = block.arms[0]
    cast, compare, branch = guarded[0], guarded[-2], guarded[-1]
    if (cast.tag != 'bit_cast' or cast.result_type != 'u64' or cast.operands != (Operand('ref', load.number),)
            or compare.tag != 'cmp_lt' or not compare.operands or len(compare.operands) != 2
            or compare.operands[0] != Operand('ref', cast.number) or branch.tag != 'cond_br'
            or branch.operands != (Operand('ref', compare.number),) or len(branch.arms) != 2
            or len(branch.arms[1]) != 1 or branch.arms[1][0].tag != 'br'
            or branch_target(branch.arms[1][0]) in (None, block.number, node.number)):
        return None
    bound = compare.operands[1]
    if len(guarded) == 4:
        bound_cast = guarded[1]
        if (bound_cast.tag != 'bit_cast' or bound_cast.result_type != 'u64'
                or not bound_cast.operands or len(bound_cast.operands) != 1
                or bound != Operand('ref', bound_cast.number)):
            return None
        bound_ref = operand_ref(bound_cast.operands[0])
        def defined_in(nodes: list[Instruction], ref: str) -> bool:
            return any(item.number == ref or any(defined_in(arm, ref) for arm in item.arms) for item in nodes)
        if bound_ref is None or defined_in(body, bound_ref):
            return None
        bound_value = state.env.get(bound_ref)
        if (bound_value is None or bound_value.poison or bound_value.initialization != 'definite'
                or bound_value.tokens or bound_value.fields):
            return None
        bound = Operand('constant', bound_value.constant, 'u64')
    slot_ref = operand_ref(load.operands[0])
    slot = state.env.get(slot_ref) if slot_ref is not None else None
    if (bound.kind != 'constant' or bound.type_name != 'u64' or type(bound.value) is not int
            or not 0 <= bound.value < 2**64 or slot is None or slot.poison
            or slot.initialization != 'definite' or len(slot.tokens) != 1):
        return None
    token = next(iter(slot.tokens))
    initial = state.memory.get((token.region, ()))
    if (token.path or state.kind.get(token.region) != 'stack' or token.region in state.status
            or token.region in state.uncertain or initial is None or initial.poison
            or initial.initialization != 'definite' or type(initial.constant) is not int
            or not 0 <= initial.constant < 2**64):
        return None
    return max(0, bound.value - initial.constant) + 1


def structured_contract(function: Function, result_type: str | None, functions: dict[str, list[Function]], *, reviewed_fixtures: bool = False, intern_pool: bool = False, caller: Function | None = None, call_site: CallSite | None = None) -> tuple[str, str, str] | None:
    enabled = (('reviewed_fixtures', reviewed_fixtures), ('intern_pool', intern_pool))
    return DECLARED.bind(function, result_type, functions, frozenset(name for name, flag in enabled if flag),
                         caller=caller, call=call_site)


def instruction_location(node: Instruction) -> Location:
    source = node.source
    if source is None:
        return (0, 0)
    context = []
    for site in source.inline_calls:
        interval = f'-{site.end_line}:{site.end_column}' if site.end_line is not None else ''
        context.append(f'inline at {site.file}:{site.line}:{site.column}{interval}')
    if source.cleanup:
        context.append('cleanup')
    location_context = ', '.join(context)
    if source.end_line is not None and source.end_column is not None:
        return source.line, source.column, source.file, location_context, source.end_line, source.end_column
    if context:
        return source.line, source.column, source.file, location_context
    return source.line, source.column, source.file


@dataclasses.dataclass(frozen=True)
class ReadThrough:
    location: Location
    result_type: str


@dataclasses.dataclass(frozen=True)
class FieldAddress:
    location: Location
    field: int
    site: str
    origin: FieldOrigin | None


@dataclasses.dataclass(frozen=True)
class ParameterReturn:
    parameter: str
    parameters: tuple[Instruction, ...]
    path: tuple[ReadThrough | FieldAddress, ...]
    result_ref: str
    terminator: Instruction


def infer_parameter_return(fn: Function) -> ParameterReturn | None:
    if fn.declaration is None or not fn.body:
        return None
    *prefix, terminator = fn.body
    if terminator.tag not in ('ret', 'ret_safe') or terminator.arms or not terminator.operands or len(terminator.operands) != 1:
        return None
    result = operand_ref(terminator.operands[0])
    if result is None:
        return None
    current = result
    path: list[ReadThrough | FieldAddress] = []
    while prefix and prefix[-1].tag != 'arg':
        node = prefix.pop()
        if (node.number != current or node.arms or node.source is None or node.result_type is None
                or not node.operands or len(node.operands) != 1):
            return None
        address = operand_ref(node.operands[0])
        if address is None:
            return None
        location = instruction_location(node)
        if node.tag == 'load':
            path.append(ReadThrough(location, node.result_type))
        elif match := re.fullmatch(r'struct_field_ptr_index_([0-9]+)', node.tag):
            path.append(FieldAddress(location, int(match[1]), node.number, node.field_origin))
        else:
            return None
        current = address
    if not all(arg.tag == 'arg' and arg.operands == () and not arg.arms for arg in prefix):
        return None
    if not any(arg.number == current for arg in prefix):
        return None
    return ParameterReturn(current, tuple(prefix), tuple(reversed(path)), result, terminator)


def stack_address(state: State, frame: str, site: Instruction, array: ArrayPointer | None) -> Value:
    region = fresh(state, 'stack:' + frame + ':' + site.number)
    state.kind[region] = 'stack'
    alignment = AddressAlignment(site.alignment_bytes) if site.alignment_bytes is not None else None
    return Value(frozenset({Token(region, (), state.loc)}), array=array, constant=alignment)


def cast_array(value: Value, node: Instruction, array: ArrayPointer | None) -> Value:
    if value.array is not None and value.array != array:
        value = dataclasses.replace(value, array=None)
    view = value.constant
    if not isinstance(view, WordRange):
        return value
    if node.tag == 'ptr_cast':
        if array and array[1] == 'u16' and array[0] <= view.length:
            return dataclasses.replace(value, constant=dataclasses.replace(view, length=array[0]))
        if node.result_type in ('[*]u16', '[*]const u16'):
            return value
    return dataclasses.replace(value, constant=None)


def project_field(base: Value, field: int, location: Location, identity: str, origin: FieldOrigin | None) -> Value:
    witness = None
    if origin is not None and origin.index == field and len(base.tokens) == 1 and not base.poison and base.initialization == 'definite':
        parent, = base.tokens
        if not parent.region.endswith(SUMMARY) and all(step[1] != '?' for step in parent.path):
            witness = ProjectedField(origin, parent.borrow, parent.identity)
    return Value(frozenset(Token(t.region, t.path + (('field', field),), location, identity)
                           for t in base.tokens), poison=base.poison, initialization=base.initialization, constant=witness)


def source_line(source: str, function: str) -> int:
    tail = function.rsplit('.', 1)[-1]
    tail = re.sub(r'__func_\d+$', '', tail)
    if '.test.' in function:
        name = function.split('.test.', 1)[1]
        pattern = r'\btest\s+"' + re.escape(name) + r'"'
    else:
        pattern = r'\bfn\s+' + re.escape(tail) + r'\s*\('
    for i, line in enumerate(source.splitlines(), 1):
        if re.search(pattern, line):
            return i
    return 1


@dataclasses.dataclass
class ContractCall:
    state: State
    node: Instruction
    args: list[Value]
    frame: str
    callee: Function
    effect: str
    failure: State | None
    policy: TablePolicy | None = None

    def done(self, value: Value) -> list[tuple[State, Value]]:
        if self.failure is None:
            return [(self.state, value)]
        return [(self.state, dataclasses.replace(value, exit_kind='success')), (self.failure, Value(exit_kind='error'))]


SUMMARY_MODES = ('off', 'patterns', 'general')


class Checker:
    def __init__(self, functions: dict[str, list[Function]], root_prefixes: list[str], source_for: Callable[[str], str], strict: bool = False, visit_budget: int = 2000000, alternatives: int = 4, *, sqlite: bool = False, corpus: CorpusCapability | None = None, summaries: str = 'patterns'):
        if summaries not in SUMMARY_MODES:
            raise ValueError(f'unknown summaries mode {summaries!r}; expected one of {", ".join(SUMMARY_MODES)}')
        self.summary_mode = summaries
        self.functions = functions
        self.page_source_reviewed = has_reviewed_page_table(functions)
        self.dispatch = TableDispatch(functions)
        digests: dict[str, set[str]] = {}
        for entries in functions.values():
            for entry in entries:
                if entry.declaration is not None and entry.source_digest is not None:
                    digests.setdefault(entry.declaration.rpartition('::')[0], set()).add(entry.source_digest)
        self.source_digests = {source: frozenset(found) for source, found in digests.items()}
        self.interface_handles = {interface.handle: interface for interface in DECLARED.interfaces
                                  if self.source_digests.get(interface.declaration.source) == {interface.declaration.source_sha256}}
        self.anchors = frozenset(name for name, entries in functions.items() for entry in entries
                                 if any(entry.declaration is not None and entry.source_digest == interface.declaration.source_sha256
                                        and entry.declaration.rpartition('::')[0] == interface.declaration.source
                                        for interface in self.interface_handles.values())
                                 or any(anchor.covers(entry) for anchor in DECLARED.span_anchors))
        self.table_definitions: dict[FunctionTable, frozenset[str]] | None = None
        self.sqlite = sqlite
        if corpus is not None and not isinstance(corpus, CorpusCapability):
            raise ValueError('invalid structured corpus capability')
        self.corpus = corpus
        self.root_prefixes = tuple(root_prefixes)
        self.source_for = source_for
        self.strict = strict
        self.visit_budget = visit_budget
        self.alternatives = alternatives
        self.unproven: set[str] = set()
        self.violations: set[tuple[str, Location, Location, Location]] = set()
        self.contracts: set[str] = set()
        self.contract_instances: set[str] = set()
        self.reached_instances: set[str] = set()
        self.interpreted_instances: set[str] = set()
        self.missing: set[str] = set()
        self.unresolved: set[tuple[str, Location, str]] = set()
        self.requirements: set[Requirement] = set()
        self.discharged: set[str] = set()
        self.visits = 0
        self.active: list[str] = []
        self.heap_arguments: list[frozenset[str]] = []
        self.call_sites: list[Instruction] = []
        self.exit_stack: list[list[tuple[State, Value]]] = []
        self.peak_alternatives = 0
        self.merges: set[str] = set()
        self.iterations = 0
        self.teardown_depth = 0
        self.result_types: dict[str, dict[str, str | None]] = {}
        self.live_after_cache: dict[str, dict[str, frozenset[str]] | None] = {}
        self.interface_releases: dict[str, bool] = {}
        self.summaries: dict[str, ParameterReturn | OrderedEffects | None] = {}
        self.indexed_updates: dict[tuple[str, str], IndexedUpdate | None] = {}
        self.indexed_applications = 0
        self.indexed_fallbacks = 0
        self.range_caches: dict[tuple[str, str], RangeLoopCache] = {}
        self.range_recorder: RangeRecorder | None = None
        self.range_applications = 0
        self.range_replayed_steps = 0
        self.param_caches: dict[tuple[str, tuple], list[ParametricSummary]] = {}
        self.param_seen: set[tuple[str, tuple]] = set()
        self.param_recorder: ParametricRecorder | None = None
        self.param_applications = 0
        self.param_has_indexed_loop: dict[str, bool] = {}
        self.engine = summary_apply.Engine(self) if summaries == 'general' else None
        self.inference: summary_infer.Recorder | None = None

    def unknown(self, reason: str):
        self.unproven.add(reason)

    def reject(self, state: State, found: tuple[str, Location, Location, Location]):
        if self.inference is not None and state.trace is not None:
            self.inference.on_diag(state, *found)
        self.violations.add(found)

    def violation(self, state: State, rule: str, borrow: Location, invalidated: Location, use: Location):
        if state.merges:
            self.unknown('merged-alternatives:' + ','.join(sorted(state.merges)))
        else:
            self.reject(state, (rule, borrow, invalidated, use))

    def use(self, state: State, value: Value, write: bool = False):
        if self.range_recorder is not None:
            self.range_recorder.record_use(state, value, write)
        if self.param_recorder is not None:
            self.param_recorder.record_use(state, value, write)
        if self.inference is not None and state.trace is not None:
            self.inference.on_use(state, value, write)
        if value.poison or value.initialization == 'partial':
            self.unknown('unknown-provenance')
        if write and state.reviewed_backings:
            if not value.tokens or value.poison or value.initialization != 'definite':
                state.reviewed_backings.clear()
            else:
                state.reviewed_backings.difference_update(token.region for token in value.tokens)
        if write and state.word_contents:
            if value.poison or not value.tokens or value.initialization != 'definite':
                state.word_contents.clear()
            else:
                for token in value.tokens:
                    saved = state.word_contents.get(token.region)
                    if saved is not None and overlap(token.path, saved[0]):
                        del state.word_contents[token.region]
        if write:
            regions = {token.region for token in value.tokens}
            for key, summary in state.maps.items():
                receiver_write = any(token.region == region and overlap(token.path, path) for token in value.tokens for region, path in key)
                if value.poison or value.initialization != 'definite' or not value.tokens or regions & summary.tables or receiver_write:
                    summary.table_shape = None
                    summary.entries = None
        for token in value.tokens:
            if write and state.kind.get(token.region) == 'const':
                self.unknown('immutable-storage-write')
            if state.kind.get(token.region) == 'param':
                self.requirements.add(('live', token.region, token.path, ()))
            dead = state.status.get(token.region)
            if dead and token.region in state.uncertain:
                self.unknown('maybe-dead')
            elif dead:
                self.reject(state, ('R1', token.borrow, dead, state.loc))
            if self.strict and token in state.suspended:
                certainty, at = state.suspended[token]
                if certainty == 'definite':
                    self.violation(state, 'R4', token.borrow, at, state.loc)
                else:
                    self.unknown('possible-overlap')
            if write and self.strict:
                values = [*state.env.values(), *state.memory.values()]
                write_span = live_byte_span(state, value)
                lengths = {}
                if write_span is not None:
                    for other in values:
                        if len(other.tokens) == 1 and (borrowed := next(iter(other.tokens))).region == token.region:
                            span = live_byte_span(state, other)
                            if span is not None:
                                lengths[borrowed] = max(lengths.get(borrowed, 0), span[2])
                for candidate in {t for val in values for t in val.tokens}:
                    if candidate == token or candidate.region != token.region:
                        continue
                    if len(candidate.path) < len(token.path) and candidate.path == token.path[:len(candidate.path)]:
                        continue
                    certainty = overlap(candidate.path, token.path)
                    if write_span is not None and candidate in lengths:
                        start = byte_offset(candidate)
                        assert start is not None
                        _, offset, size = write_span
                        certainty = ('definite' if size and lengths[candidate] and start < offset + size
                                     and offset < start + lengths[candidate] else '')
                    if certainty:
                        state.suspended[candidate] = (certainty, state.loc)

    def source_type(self, operand: InputOperand) -> str | None:
        ref = operand_ref(operand)
        if ref is None:
            return operand_type(operand)
        if not self.active:
            return None
        name = self.active[-1]
        if name not in self.result_types:
            pending = list(self.functions[name][0].body)
            types = {}
            while pending:
                definition = pending.pop()
                types[definition.number] = definition.result_type
                for arm in definition.arms:
                    pending.extend(arm)
            self.result_types[name] = types
        return self.result_types[name].get(ref)

    def vector(self, state: State, node: Instruction, operands: tuple[InputOperand, ...]) -> Value:
        types = [self.source_type(op) for op in operands]
        values = [self.value(state, op) for op in operands]
        tag = node.tag
        vector_type = types[0] if tag in ('reduce', 'cmp_vector') and types else node.result_type
        shape = re.fullmatch(r'@Vector\(([1-9][0-9]{0,3}), (u[0-9]{1,4})\)', vector_type or '')
        if not shape:
            return Value(poison=True)
        count, element_type = int(shape[1]), shape[2]
        bits = unsigned_width(element_type)
        if not bits or count > REGION_LIMIT:
            return Value(poison=True)
        limit = 1 << bits
        mask_type = f'@Vector({count}, bool)'

        def scalar_lane(value: Value, boolean: bool) -> bool:
            return (value.exit_kind == 'normal' and value.initialization == 'definite' and not value.poison and not value.tokens and not value.fields
                    and (type(value.constant) is bool if boolean else type(value.constant) is int and 0 <= value.constant < limit))

        def vector_lanes(value: Value, boolean: bool = False) -> bool:
            return (value.exit_kind == 'normal' and value.initialization == 'definite' and not value.poison and not value.tokens
                    and len(value.fields) == count and all(scalar_lane(field, boolean) for field in value.fields))

        if tag == 'splat' and types == [element_type] and scalar_lane(values[0], False):
            return aggregate((values[0],) * count)
        if tag == 'array_to_vector' and types == [f'[{count}]{element_type}'] and vector_lanes(values[0]):
            return aggregate(values[0].fields)
        if tag == 'select' and types == [mask_type, vector_type, vector_type]:
            mask, left, right = values
            if vector_lanes(mask, True) and vector_lanes(left) and vector_lanes(right):
                return aggregate(tuple(a if bit.constant else b for bit, a, b in zip(mask.fields, left.fields, right.fields)))
        if tag == 'reduce' and types == [vector_type] and node.result_type == element_type and vector_lanes(values[0]):
            if node.vector_operation == 'Add':
                return Value(constant=sum(field.constant for field in values[0].fields) % limit)
        if types == [vector_type, vector_type] and all(vector_lanes(value) for value in values):
            pairs = zip(values[0].fields, values[1].fields)
            if tag == 'sub_wrap':
                return aggregate(tuple(Value(constant=(a.constant - b.constant) % limit) for a, b in pairs))
            if tag == 'cmp_vector' and node.result_type == mask_type:
                compare = {'lt': operator.lt, 'lte': operator.le, 'eq': operator.eq, 'neq': operator.ne,
                           'gt': operator.gt, 'gte': operator.ge}.get(node.vector_operation)
                if compare:
                    return aggregate(tuple(Value(constant=compare(a.constant, b.constant)) for a, b in pairs))
        return Value(poison=True)

    def scalar(self, state: State, tag: str, operands: Iterable[InputOperand], result_type: str | None) -> Value:
        operands = tuple(operands)
        values = [self.value(state, operand) for operand in operands]
        constants = [value.constant if not value.poison and value.initialization == 'definite' else None for value in values]
        bounds = integer_bounds(result_type)
        integers = (bounds is not None and len(constants) == 2
                    and all(type(c) is int and bounds[0] <= c <= bounds[1] for c in constants))
        count = self.neutral_count(state, tag, operands, values, result_type)
        if count is not None:
            return Value(constant=count)
        if tag in ('bool_not', 'not') and len(constants) == 1 and isinstance(constants[0], bool):
            return Value(constant=not constants[0])
        if tag in ('is_non_null', 'is_null') and values:
            value = values[-1]
            if value.poison or value.initialization == 'partial':
                return Value()
            if value.constant is False or isinstance(value.constant, NullPointer):
                known = False
            elif value.tokens or value.constant is True or type(value.constant) is int:
                known = True
            else:
                return Value()
            return Value(constant=known if tag == 'is_non_null' else not known)
        if tag == 'int_from_bool' and constants and isinstance(constants[0], bool):
            return Value(constant=int(constants[0]))
        if (tag in ('div_trunc', 'div_floor', 'div_exact', 'rem', 'mod') and len(constants) == 2 and integers
                and type(constants[1]) is int and type(constants[0]) is int
                and constants[1] > 0 and constants[0] >= 0 and result_type is not None and result_type.startswith('u')
                and all(self.source_type(operand) == result_type for operand in operands)):
            quotient, remainder = divmod(constants[0], constants[1])
            if tag == 'div_exact' and remainder:
                return Value()
            return Value(constant=remainder if tag in ('rem', 'mod') else quotient)
        if tag in ('div_trunc', 'rem') and len(constants) == 2:
            numerator, denominator = constants
            integer_literals = all(
                re.fullmatch(r'<[ui](?:size|[0-9]+),\s*-?[0-9]+>', operand) if isinstance(operand, str)
                else operand.kind == 'constant' and re.fullmatch(r'[ui](?:size|[0-9]+)', operand_type(operand))
                for operand in operands
            )
            if integer_literals and integers and denominator:
                quotient = abs(numerator) // abs(denominator)
                if (numerator < 0) != (denominator < 0):
                    quotient = -quotient
                result = quotient if tag == 'div_trunc' else numerator - quotient * denominator
                if bounds[0] <= result <= bounds[1]:
                    return Value(constant=result)
            return Value()
        binary = {
            'add': operator.add, 'add_safe': operator.add, 'sub': operator.sub, 'sub_safe': operator.sub,
            'mul': operator.mul, 'mul_safe': operator.mul, 'bit_and': operator.and_, 'bit_or': operator.or_,
            'xor': operator.xor, 'min': min, 'max': max,
        }
        wrapping = {'add_wrap': operator.add, 'sub_wrap': operator.sub, 'mul_wrap': operator.mul}
        saturating = {'add_sat': operator.add, 'sub_sat': operator.sub}
        if tag == 'bit_and' and len(constants) == 2:
            for address, mask in ((0, 1), (1, 0)):
                alignment = constants[address]
                bits = constants[mask]
                if (isinstance(alignment, AddressAlignment) and not values[address].tokens
                        and type(bits) is int and 0 <= bits < alignment.bytes):
                    return Value(constant=0)
        if tag in binary and integers:
            result = binary[tag](constants[0], constants[1])
            return Value(constant=result) if bounds[0] <= result <= bounds[1] else Value()
        if tag in wrapping and integers:
            return Value(constant=wrap_integer(wrapping[tag](constants[0], constants[1]), bounds))
        if tag in saturating and integers:
            return Value(constant=min(max(saturating[tag](constants[0], constants[1]), bounds[0]), bounds[1]))
        if (tag in ('bit_and', 'bit_or', 'xor') and result_type == 'bool' and len(constants) == 2
                and all(type(c) is bool for c in constants)):
            return Value(constant=binary[tag](constants[0], constants[1]))
        comparisons = {
            'cmp_eq': lambda a, b: a == b, 'cmp_neq': lambda a, b: a != b,
            'cmp_lt': lambda a, b: a < b, 'cmp_lte': lambda a, b: a <= b,
            'cmp_gt': lambda a, b: a > b, 'cmp_gte': lambda a, b: a >= b,
        }
        if (tag in comparisons and len(constants) == 2 and all(type(c) is int for c in constants)
                and all(self.integer_operand(operand, c) for operand, c in zip(operands, constants))):
            return Value(constant=comparisons[tag](constants[0], constants[1]))
        if (tag in ('cmp_eq', 'cmp_neq') and len(constants) == 2 and all(type(c) is bool for c in constants)
                and all(self.source_type(operand) == 'bool' for operand in operands)):
            return Value(constant=comparisons[tag](constants[0], constants[1]))
        if (tag in ('cmp_eq', 'cmp_neq') and len(constants) == 2 and isinstance(constants[0], ObservedByteCount)
                and all(self.source_type(operand) == 'usize' for operand in operands)
                and constants[0] == constants[1] and state.kind.get(constants[0].region) == 'byte-count'
                and not constants[0].region.endswith(SUMMARY)):
            return Value(constant=tag == 'cmp_eq')
        if tag in ('cmp_eq', 'cmp_neq') and len(constants) == 2 and result_type == 'bool':
            for subject, zero in ((0, 1), (1, 0)):
                count = self.symbolic_count(state, values[subject])
                if (count is not None and type(constants[zero]) is int and constants[zero] == 0 and not values[zero].tokens
                        and self.source_type(operands[zero]) in ('usize', 'u64') and self.source_type(operands[subject]) in ('usize', 'u64')):
                    return Value(constant=CountTest(count, tag == 'cmp_eq'))
        if tag in ('cmp_eq', 'cmp_neq') and len(constants) == 2 and all(isinstance(c, NullPointer) for c in constants):
            return Value(constant=tag == 'cmp_eq')
        if tag in ('cmp_eq', 'cmp_neq') and len(constants) == 2 and all(isinstance(c, ErrorName) for c in constants):
            return Value(constant=(constants[0] == constants[1]) == (tag == 'cmp_eq'))
        return Value()

    def copy_alias_pattern(self, check: Instruction) -> tuple[Instruction, Instruction] | None:
        if check.tag != 'bit_or':
            return None
        body = self.dispatch.body(self.active[-1])
        compares = (body.source(check, 0), body.source(check, 1))
        if any(compare is None or compare.tag != 'cmp_gte' for compare in compares):
            return None
        first, second = compares
        bounds = (body.source(first, 1), body.source(second, 1))
        if any(bound is None or bound.tag != 'ptr_add' or len(bound.operands) != 2 for bound in bounds):
            return None
        if (bounds[0].operands[0] != second.operands[0] or bounds[1].operands[0] != first.operands[0]
                or bounds[0].operands[1] != bounds[1].operands[1]):
            return None
        return first, second

    def copy_alias_check(self, state: State, node: Instruction, out: Value, frame: str) -> Value:
        if not self.active or node.operands is None:
            return out
        if node.tag == 'cmp_gte':
            users = self.dispatch.body(self.active[-1]).uses[node.number]
            if len(users) != 1 or self.copy_alias_pattern(users[0][0]) is None:
                return out
            sides = [self.value(state, operand) for operand in node.operands]
            if all(len(side.tokens) == 1 and not side.poison and side.initialization == 'definite' for side in sides):
                return Value(constant=PointerOrder(*(next(iter(side.tokens)).region for side in sides)))
            return out
        pattern = self.copy_alias_pattern(node)
        if pattern is None:
            return out
        first, second = (state.env.get(compare.number, Value()).constant for compare in pattern)
        if not isinstance(first, PointerOrder) or not isinstance(second, PointerOrder):
            return out
        return Value(constant=True) if self.distinct_storage(state, first.left, first.right, frame) else out

    def distinct_storage(self, state: State, left: str, right: str, frame: str) -> bool:
        regions = (left, right)
        if left.rsplit('#', 1)[0] == right.rsplit('#', 1)[0] or any(region not in state.kind for region in regions):
            return False
        classes = [state.kind[region] if state.kind[region] in ('stack', 'heap')
                   else 'static' if state.kind[region] in ('global', 'const') else None
                   for region in regions]
        if None not in classes and classes[0] != classes[1]:
            return not any(region.endswith(SUMMARY) for region, kind in zip(regions, classes) if kind != 'static')
        if any(region.endswith(SUMMARY) or region in state.status or region in state.uncertain for region in regions):
            return False
        if classes == ['stack', 'stack']:
            return all(owner == frame or frame.startswith(owner + '/')
                       for owner in (region.removeprefix('stack:').rsplit(':', 1)[0] for region in regions))
        return 'heap' in classes

    def symbolic_count(self, state: State, value: Value) -> ObservedByteCount | None:
        count = value.constant
        if (isinstance(count, ObservedByteCount) and not value.poison and value.initialization == 'definite'
                and not value.tokens and not value.fields and state.kind.get(count.region) == 'byte-count'
                and not count.region.endswith(SUMMARY)):
            return count
        return None

    def neutral_count(self, state: State, tag: str, operands: tuple[InputOperand, ...], values: list[Value],
                      result_type: str | None) -> ObservedByteCount | None:
        """A symbolic count combined with the neutral constant of an integer operation is that count:
        `n + 0`, `0 + n`, `n - 0`, `n * 1` and `1 * n`, in every checked, wrapping or saturating form."""
        family = tag.removesuffix('_safe').removesuffix('_wrap').removesuffix('_sat')
        if (family not in ('add', 'sub', 'mul') or len(values) != 2 or result_type != 'usize'
                or any(self.source_type(operand) != 'usize' for operand in operands)):
            return None
        neutral = 1 if family == 'mul' else 0
        for count, other in ((0, 1), (1, 0)):
            if family == 'sub' and count == 1:
                continue
            symbol = self.symbolic_count(state, values[count])
            constant = values[other]
            if (symbol is not None and type(constant.constant) is int and constant.constant == neutral and not constant.poison
                    and constant.initialization == 'definite' and not constant.tokens and not constant.fields):
                return symbol
        return None

    def integer_operand(self, operand: InputOperand, number: int) -> bool:
        name = self.source_type(operand)
        bounds = integer_bounds(name)
        return bounds[0] <= number <= bounds[1] if bounds is not None else name not in ('bool', None)

    def assume(self, state: State, ref: str, value: bool) -> bool:
        current = state.assumptions.get(ref)
        if current is not None and current != value:
            return False
        state.assumptions[ref] = value
        return True

    def value(self, state: State, operand: InputOperand) -> Value:
        if isinstance(operand, Operand):
            if operand.kind == 'ref' and isinstance(operand.value, str):
                if operand.value not in state.env:
                    self.unknown('unresolved-ssa-reference')
                    return Value(poison=True)
                value = state.env[operand.value]
                if isinstance(value.constant, EmptySlicePointer):
                    return Value(poison=True)
                if isinstance(value.constant, NamedUnionTag):
                    return dataclasses.replace(value, constant=value.constant.number)
                return value
            if operand.kind == 'aggregate' and isinstance(operand.value, tuple):
                return aggregate(tuple(self.value(state, field) for field in operand.value))
            if isinstance(operand.value, FunctionTable):
                table = operand.value
                if table.declaration:
                    region = 'global:decl:' + table.declaration
                    state.kind[region] = 'const'
                    return Value(frozenset({Token(region, (), state.loc)}), constant=table)
                return Value(constant=table)
            if operand.kind == 'error' and isinstance(operand.value, str):
                return Value(constant=ErrorName(operand.value))
            if operand.kind == 'error_union_error' and isinstance(operand.value, str):
                return Value(exit_kind='error', constant=ErrorName(operand.value))
            if operand.kind == 'error_union_payload' and isinstance(operand.value, tuple) and len(operand.value) == 1:
                return dataclasses.replace(self.value(state, operand.value[0]), exit_kind='success')
            if operand.kind == 'undefined':
                return Value(poison=True, initialization='partial')
            if operand.kind == 'void_variant':
                return Value()
            if operand.kind == 'byte_slice' and type(operand.value) is int:
                region = 'global:literal-bytes#0'
                state.kind[region] = 'const'
                state.byte_regions.add(region)
                return Value(frozenset([Token(region, (), state.loc)]),
                             length='zero' if operand.value == 0 else operand.value, array=(operand.value, 'u8', 'literal'))
            if operand.kind == 'empty_mutable_slice':
                return Value(length='zero')
            if operand.kind == 'static_address' and isinstance(operand.value, str):
                region = 'global:decl:' + operand.value
                state.kind.setdefault(region, 'global')
                return Value(frozenset([Token(region, (), state.loc)]))
            address = integer_address(operand)
            if address is not None:
                return Value(constant=address)
            if operand.kind in UNINTERPRETED_OPERAND_KINDS:
                self.unknown('unsupported-structured-operand')
                return Value(poison=True)
            if operand.kind == 'constant':
                if operand.value is None and operand_type(operand).startswith(('?*', '?[*', '[*c]')):
                    return Value(constant=NullPointer(operand_type(operand)))
                if operand.value is None and operand_type(operand).startswith('?'):
                    return Value(constant=False)
                return Value(constant=operand.value)
            return Value(poison=True)
        operand = operand.strip().rstrip('!)')
        found = re.fullmatch(r'%([0-9]+)', operand)
        if found:
            return state.env.get(found[1], Value(poison=True))
        if operand in ('@.bool_true', '@.true'):
            return Value(constant=True)
        if operand in ('@.bool_false', '@.false'):
            return Value(constant=False)
        if re.fullmatch(r'@\.(?:zero|one)_[ui]\w*', operand):
            return Value(constant=0 if 'zero' in operand else 1)
        if re.fullmatch(r'-?\d+', operand):
            return Value(constant=int(operand))
        constant_slice = re.fullmatch(r'<[^,]+, .*\[(\d+)\.\.(\d+)\]>', operand)
        if constant_slice and constant_slice[1] == constant_slice[2]:
            return Value(length='zero')
        typed = re.fullmatch(r'<(.*)>', operand)
        if typed:
            numeric = re.fullmatch(r'(?:[ui](?:size|[0-9]+)|_),\s*(-?\d+)', typed[1])
            if numeric:
                return Value(constant=int(numeric[1]))
        pieces = parts(typed[1]) if typed else []
        if len(pieces) == 2 and pieces[1].startswith('.{') and pieces[1].endswith('}'):
            return self.constant_aggregate(state, pieces[1])
        if len(pieces) == 2 and re.fullmatch(r'\.[a-zA-Z_]\w*', pieces[1]):
            return Value(constant=pieces[1])
        glob = re.search(r'&([\w.]+)', operand)
        if glob:
            region = 'global:' + glob[1]
            state.kind[region] = 'global'
            return Value(frozenset([Token(region, (), state.loc)]))
        if re.search(r'(?:\bnull\b|@\.null)', operand):
            return Value(constant=False)
        literal = typed and re.fullmatch(r'\[\](?:const )?u8, ("(?:[^"\\]|\\.)*")\[(\d+)\.\.(\d+)\]', typed[1])
        if literal:
            region = 'global:literal:' + literal[1] + '[' + literal[2] + '..' + literal[3] + ']'
            state.kind[region] = 'global'
            return Value(frozenset([Token(region, (), state.loc)]))
        if pointer_type(operand) and 'undefined' in operand:
            return Value(poison=True)
        if pointer_type(operand) and operand.startswith('<') and not re.search(r'\bnull\b', operand):
            return Value(poison=True)
        if re.search(r'\berror\.[A-Za-z_]\w*', operand):
            return Value(exit_kind='error')
        return Value()

    def constant_aggregate(self, state: State, text: str) -> Value:
        inner = text[2:-1].strip()
        fields = []
        for item in parts(inner) if inner else []:
            named = re.fullmatch(r'\.(?:[A-Za-z_]\w*|@"[^"]*")\s*=\s*(.*)', item, re.S)
            field = named[1] if named else item
            if field.startswith('.{') and field.endswith('}'):
                fields.append(self.constant_aggregate(state, field))
            elif field == 'undefined' or '@ptrFromInt' in field:
                fields.append(Value(poison=True))
            else:
                fields.append(self.value(state, '<_, ' + field + '>'))
        return aggregate(tuple(fields))

    def byte_list_effect(self, state: State, effect: str, args: list[Value]) -> tuple[Value, bool]:
        if len(args) < 2 or len(args[0].tokens) != 1 or args[0].poison or args[0].initialization != 'definite':
            self.unknown('list-state')
            return Value(poison=True), False
        key = frozenset((token.region, token.path) for token in args[0].tokens)
        pointer = Value(frozenset(Token(token.region, token.path + (('field', 0),), token.borrow, token.identity)
                                  for token in args[0].tokens))
        if key not in state.lists:
            struct = self.memory_load(state, args[0])
            if (struct.poison or struct.initialization != 'definite' or len(struct.fields) < 2
                    or struct.fields[0].length not in ('zero', 0) or struct.fields[0].poison
                    or struct.fields[0].initialization != 'definite'
                    or struct.fields[1].poison or struct.fields[1].initialization != 'definite'
                    or type(struct.fields[1].constant) is not int or struct.fields[1].constant != 0):
                self.unknown('list-state')
                return Value(poison=True), False
            state.lists[key] = (0, 0)
        count, capacity = state.lists[key]
        if type(count) is not int or type(capacity) is not int:
            self.unknown('list-state')
            return Value(poison=True), False
        struct = self.memory_load(state, args[0])
        if (struct.poison or struct.initialization != 'definite' or len(struct.fields) < 2
                or struct.fields[0].length != ('zero' if count == 0 else count)
                or struct.fields[0].initialization != 'definite' or struct.fields[1].poison
                or struct.fields[1].initialization != 'definite' or type(struct.fields[1].constant) is not int
                or struct.fields[1].constant != capacity):
            self.unknown('list-state')
            return Value(poison=True), False
        if count >= capacity:
            if (len(struct.fields) < 3 or struct.fields[2].poison
                    or struct.fields[2].initialization != 'definite' or len(struct.fields[2].fields) != 1
                    or struct.fields[2].fields[0].poison or struct.fields[2].fields[0].initialization != 'definite'
                    or type(struct.fields[2].fields[0].constant) is not int or struct.fields[2].fields[0].constant != 0):
                self.unknown('list-pointer-stability')
                return Value(poison=True), False
        owners = handle_regions(args[1]) if not args[1].poison and args[1].initialization == 'definite' else frozenset()
        if capacity:
            items = struct.fields[0]
            storage = state.list_storage.get(key)
            if (len(owners) != 1 or len(items.tokens) != 1 or items.poison or items.initialization != 'definite'
                    or storage is None or next(iter(items.tokens)).region != storage or next(iter(items.tokens)).path
                    or state.kind.get(storage) != 'heap' or storage in state.status or storage in state.uncertain
                    or state.allocation_lengths.get(storage) != capacity or state.extent.get(storage) != 'many'
                    or state.owner.get(storage) != owners):
                self.unknown('list-storage')
                return Value(poison=True), False
        if len(args) < 3:
            self.unknown('missing-effect')
            return Value(poison=True), False
        receiver = next(iter(args[0].tokens))
        debug_allocator = (isinstance(args[1].constant, AllocatorHandle) and args[1].constant.marker == 'debug-allocator' and len(owners) == 1
                           and allocation_provider(args[1]) is not None
                           and not next(iter(args[1].tokens)).path
                           and state.kind.get(next(iter(owners))) == 'stack'
                           and next(iter(owners)) not in state.status
                           and next(iter(owners)) not in state.uncertain)
        receiver_live = (state.kind.get(receiver.region) in ('stack', 'heap', 'global')
                         and receiver.region not in state.status and receiver.region not in state.uncertain)
        no_allocation = count < capacity and receiver_live
        if count >= capacity:
            new_capacity = count + 1 + (count + 1) // 2 + 128
            if capacity:
                if (count != capacity or capacity > 32768 or new_capacity > 32768
                        or not debug_allocator or not receiver_live
                        or not state.list_storage[key].startswith('heap:debug-list:')):
                    self.unknown('list-remap')
                    state.lists[key] = (MANY, MANY)
                    return Value(poison=True), False
                old_storage = state.list_storage[key]
                if (capacity - 1).bit_length() == (new_capacity - 1).bit_length():
                    state.allocation_lengths[old_storage] = new_capacity
                    capacity = new_capacity
                    no_allocation = True
                    old_storage = None
                else:
                    self.free(state, self.memory_load(state, pointer), args[1], 'many', state.loc)
            else:
                old_storage = None
            if not no_allocation:
                if len(owners) != 1:
                    self.unknown('allocator-handle')
                    return Value(poison=True), False
                capacity = new_capacity
                region = fresh(state, heap_site('debug-list' if debug_allocator else 'list', key))
                state.kind[region] = 'heap'
                state.owner[region] = owners
                state.extent[region] = 'many'
                state.allocation_lengths[region] = capacity
                state.list_storage[key] = region
                state.byte_regions.add(region)
                if old_storage is not None:
                    for (stored_region, path), value in list(state.memory.items()):
                        if stored_region == old_storage:
                            state.memory[(region, path)] = value
                self.memory_store(state, pointer, Value(frozenset({Token(region, (), state.loc)}),
                                                        length='zero' if count == 0 else count))
            capacity_pointer = Value(frozenset(Token(token.region, token.path + (('field', 1),), token.borrow, token.identity)
                                               for token in args[0].tokens))
            self.memory_store(state, capacity_pointer, Value(constant=capacity))
        items = self.memory_load(state, pointer)
        if not items.tokens or items.poison:
            self.unknown('list-state')
            return Value(poison=True), False
        slot = Value(frozenset(element(token) for token in items.tokens))
        self.memory_store(state, slot, args[2], definite=True)
        self.memory_store(state, pointer, dataclasses.replace(items, length=count + 1))
        state.lists[key] = (count + 1, capacity)
        return Value(), no_allocation

    def intern_list_effect(self, state: State, effect: str, args: list[Value]) -> tuple[Value, bool]:
        role = 'names' if effect.startswith('intern-names-') else 'chunks'
        operation = effect.rsplit('-', 1)[1]
        width = 16 if role == 'names' else 24

        def unsupported(reason: str) -> tuple[Value, bool]:
            self.unknown('intern-list-' + reason)
            return Value(poison=True), False

        if not args or args[0].poison or args[0].initialization != 'definite' or len(args[0].tokens) != 1:
            return unsupported('receiver')
        receiver = next(iter(args[0].tokens))
        if (not receiver.path or receiver.path[-1] != ('field', 2 if role == 'names' else 0)
                or receiver.region.endswith(SUMMARY) or any(index == '?' for _, index in receiver.path)
                or state.kind.get(receiver.region) not in ('stack', 'heap', 'global')
                or receiver.region in state.status or receiver.region in state.uncertain):
            return unsupported('receiver')
        key = frozenset({(receiver.region, receiver.path)})
        items_pointer = Value(frozenset({Token(receiver.region, receiver.path + (('field', 0),), receiver.borrow, receiver.identity)}))
        capacity_pointer = Value(frozenset({Token(receiver.region, receiver.path + (('field', 1),), receiver.borrow, receiver.identity)}))
        struct = self.memory_load(state, args[0])
        if (struct.poison or struct.initialization != 'definite' or len(struct.fields) < 3
                or struct.fields[0].poison or struct.fields[0].initialization != 'definite'
                or struct.fields[1].poison or struct.fields[1].initialization != 'definite'):
            return unsupported('state')
        items, capacity_value, guard = struct.fields[:3]
        if key not in state.lists:
            if items.length not in ('zero', 0) or type(capacity_value.constant) is not int or capacity_value.constant != 0:
                return unsupported('initialization')
            state.lists[key] = (0, 0)
        count, capacity = state.lists[key]
        if (type(count) is not int or type(capacity) is not int or not 0 <= count <= capacity
                or items.length != ('zero' if count == 0 else count)
                or type(capacity_value.constant) is not int or capacity_value.constant != capacity):
            return unsupported('state')
        storage = state.list_storage.get(key)
        owners = frozenset()
        if capacity:
            if (storage is None or len(items.tokens) != 1 or next(iter(items.tokens)).region != storage
                    or next(iter(items.tokens)).path or state.kind.get(storage) != 'heap'
                    or storage in state.status or storage in state.uncertain
                    or state.extent.get(storage) != 'many' or state.allocation_lengths.get(storage) != capacity * width):
                return unsupported('storage')
            owners = state.owner.get(storage, frozenset())
            if len(owners) != 1:
                return unsupported('allocator')
            owner = next(iter(owners))
            if (state.kind.get(owner) not in ('stack', 'heap', 'global')
                    or owner in state.status or owner in state.uncertain or owner.endswith(SUMMARY)):
                return unsupported('allocator')
        provider = None
        if operation in ('grow', 'append', 'deinit'):
            provider = allocation_provider(args[1]) if len(args) > 1 else None
            if provider is None or provider.path:
                return unsupported('allocator')
            allocator = provider.region
            supplied = frozenset({allocator})
            if (state.kind.get(allocator) not in ('stack', 'heap', 'global')
                    or allocator in state.status or allocator in state.uncertain
                    or (capacity and (supplied != owners or state.allocation_providers.get(storage) != provider))):
                return unsupported('allocator')
            owners = supplied
        required = count
        if operation == 'grow':
            additional = args[2] if len(args) > 2 else Value(poison=True)
            if additional.poison or additional.initialization != 'definite' or type(additional.constant) is not int or additional.constant < 0:
                return unsupported('capacity')
            required += additional.constant
        elif operation in ('append', 'push'):
            required += 1
        elif operation not in ('pop', 'deinit'):
            return unsupported('operation')
        if operation == 'deinit' or required > capacity:
            if (guard.poison or guard.initialization != 'definite' or len(guard.fields) != 1
                    or guard.fields[0].poison or guard.fields[0].initialization != 'definite'
                    or type(guard.fields[0].constant) is not int or guard.fields[0].constant != 0):
                return unsupported('pointer-stability')
        if operation == 'deinit':
            if capacity:
                self.free(state, dataclasses.replace(items, length=capacity), args[1], 'many', state.loc)
            state.lists.pop(key, None)
            state.list_storage.pop(key, None)
            self.memory_store(state, args[0], Value(poison=True, initialization='partial'))
            return Value(), False
        if operation == 'pop':
            if count == 0:
                return Value(constant=False), False
            slot = Value(frozenset({Token(storage, (('elem', count - 1),), state.loc)}))
            value = self.memory_load(state, slot)
            self.memory_store(state, items_pointer, dataclasses.replace(items, length='zero' if count == 1 else count - 1))
            state.lists[key] = (count - 1, capacity)
            return value, False
        no_allocation = required <= capacity
        if required > capacity:
            if operation == 'push':
                return unsupported('capacity')
            new_capacity = required + required // 2 + max(1, 128 // width)
            if new_capacity >= 1 << 64 or new_capacity * width >= 1 << 64:
                return unsupported('capacity')
            new_storage = fresh(state, heap_site('list', key))
            state.kind[new_storage] = 'heap'
            state.allocation_providers[new_storage] = provider
            state.owner[new_storage] = owners
            state.extent[new_storage] = 'many'
            state.allocation_lengths[new_storage] = new_capacity * width
            if storage is not None:
                for (region, path), value in list(state.memory.items()):
                    if region == storage:
                        state.memory[(new_storage, path)] = value
                state.status[storage] = state.loc
                state.uncertain.add(storage)
            storage = new_storage
            capacity = new_capacity
            state.list_storage[key] = storage
            items = Value(frozenset({Token(storage, (), state.loc)}), length='zero' if count == 0 else count)
            self.memory_store(state, items_pointer, items)
            self.memory_store(state, capacity_pointer, Value(constant=capacity))
        if operation in ('append', 'push'):
            value_index = 2 if operation == 'append' else 1
            if len(args) <= value_index or storage is None:
                return unsupported('item')
            slot = Value(frozenset({Token(storage, (('elem', count),), state.loc)}))
            self.memory_store(state, slot, args[value_index], definite=True)
            count += 1
            self.memory_store(state, items_pointer, dataclasses.replace(items, length=count))
        state.lists[key] = (count, capacity)
        return Value(), no_allocation

    def list_effect(self, state: State, node: Instruction, frame: str, effect: str, args: list[Value]) -> Value:
        if not args:
            self.unknown('missing-effect')
            return Value(poison=True)
        if effect == 'list-storage':
            items = args[0].fields[0] if args[0].fields else Value(poison=True)
            return Value(items.tokens, poison=items.poison)
        if not args[0].tokens or args[0].poison:
            self.unknown('unknown-provenance')
            return Value(poison=True)
        list_key = frozenset((token.region, token.path) for token in args[0].tokens)
        count, capacity = state.lists.get(list_key, (0, 0))
        if list_key not in state.lists:
            struct = args[0] if args[0].fields else self.memory_load(state, args[0])
            if len(struct.fields) > 1 and isinstance(struct.fields[1].constant, int):
                capacity = max(struct.fields[1].constant, 0)
        items_pointer = Value(frozenset(Token(token.region, token.path + (('field', 0),), token.borrow, token.identity)
                                        for token in args[0].tokens), poison=args[0].poison)
        handle = args[1] if len(args) > 1 else Value(poison=True)

        def grow(required: int):
            old = self.memory_load(state, items_pointer)
            content = union(load_cell(state.memory, token.region, token.path + (('elem', '?'),)) for token in old.tokens)
            region = fresh(state, heap_site('list', list_key))
            state.kind[region] = 'heap'
            state.owner[region] = handle_regions(handle)
            if not state.owner[region]:
                self.unknown('allocator-handle')
            state.extent[region] = 'many'
            state.status.pop(region, None)
            state.uncertain.discard(region)
            content.initialization = 'definite'
            if content.tokens or content.poison or content.fields:
                write_cell(state.memory, region, (('elem', '?'),), content)
            self.free(state, old, handle, 'many', state.loc)
            self.memory_store(state, items_pointer, Value(frozenset([Token(region, (), state.loc)])))
            if not isinstance(count, int) or not isinstance(capacity, int):
                return MANY
            return max(count + required, capacity * 2, 1)

        def full() -> bool:
            return isinstance(count, int) and isinstance(capacity, int) and count >= capacity

        if effect == 'list-grow':
            required = args[2].constant if len(args) > 2 and isinstance(args[2].constant, int) else 1
            if full() or (isinstance(count, int) and isinstance(capacity, int) and count + required > capacity) or not self.memory_load(state, items_pointer).tokens:
                capacity = grow(required)
            if isinstance(count, int) and isinstance(capacity, int):
                count = min(count, capacity)
            state.lists[list_key] = (count, capacity)
            return Value()
        if effect in ('list-append', 'list-push', 'list-add', 'list-slot'):
            if full() or not self.memory_load(state, items_pointer).tokens:
                if effect in ('list-push', 'list-slot') and isinstance(count, int):
                    self.unknown('capacity')
                    return Value(poison=True)
                capacity = grow(1)
            elif (not isinstance(count, int) or not isinstance(capacity, int)) and effect in ('list-append', 'list-add'):
                capacity = grow(1)
            items = self.memory_load(state, items_pointer)
            slot = Value(frozenset(element(token) for token in items.tokens), poison=items.poison or not items.tokens)
            if effect in ('list-append', 'list-push'):
                self.memory_store(state, slot, args[-1], definite=True)
                state.lists[list_key] = (count + 1 if isinstance(count, int) else count, capacity)
                return Value()
            state.lists[list_key] = (count + 1 if isinstance(count, int) else count, capacity)
            return slot
        if effect == 'list-pop':
            items = self.memory_load(state, items_pointer)
            slot = Value(frozenset(element(token) for token in items.tokens), poison=items.poison or not items.tokens)
            state.lists[list_key] = (max(count - 1, 0) if isinstance(count, int) else count, capacity)
            return self.memory_load(state, slot)
        if effect == 'list-deinit':
            items = self.memory_load(state, items_pointer)
            self.free(state, items, handle, 'many', state.loc)
            state.lists.pop(list_key, None)
        return Value()

    def normalize(self, state: State, *, keep_heap: bool = False):
        for site, count in sorted(state.generation.items()):
            if count == CURRENT or (keep_heap and site.startswith('heap:')):
                continue
            ordered = generations(state, site)
            for generation in (ordered if count > CURRENT else reversed(ordered)):
                renamed = max(generation - count + CURRENT, 0)
                if renamed != generation:
                    rename_state(state, f'{site}#{generation}', f'{site}#{renamed}')
            state.generation[site] = CURRENT

    def normalize_alternatives(self, states: list[State]):
        for state in states:
            self.normalize(state)

    def rename(self, state: State, old: str, new: str):
        rename_state(state, old, new)

    def memory_load(self, state: State, pointer: Value, result_type: InputOperand | None = None) -> Value:
        if not pointer.tokens:
            self.unknown('unknown-provenance')
        self.use(state, pointer)
        if self.range_recorder is not None:
            if pointer.poison or pointer.initialization != 'definite' or len(pointer.tokens) != 1:
                self.range_recorder.disqualified = True
            else:
                token, = pointer.tokens
                self.range_recorder.record_cell_read(token.region, token.path, load_cell(state.memory, token.region, token.path))
        value = union(load_cell(state.memory, token.region, token.path) for token in pointer.tokens)
        if self.inference is not None and state.trace is not None:
            value = self.inference.lazy_load(state, pointer, value, result_type)
        if value.initialization == 'partial':
            value = dataclasses.replace(value, poison=True, constant=None)
        if len(pointer.tokens) == 1:
            t = next(iter(pointer.tokens))
            value.origin = (t.region, t.path)
        return value

    def word_write(self, state: State, address: Value, value: Value) -> tuple[str, Path, tuple[int | None, ...]] | None:
        view = address.constant
        if (not isinstance(view, WordRange) or address.poison or address.initialization != 'definite'
                or len(address.tokens) != 1 or type(value.constant) is not int
                or value.poison or value.initialization != 'definite' or value.tokens or value.fields
                or not 0 <= value.constant <= 65535):
            return None
        token, = address.tokens
        if (token.region.endswith(SUMMARY) or state.kind.get(token.region) not in ('stack', 'heap')
                or token.region in state.status or token.region in state.uncertain):
            return None
        old = state.word_contents.get(token.region)
        words = old[1] if old and old[0] == view.field and len(old[1]) == view.capacity else (None,) * view.capacity
        end = view.start + view.length
        return token.region, view.field, words[:view.start] + (value.constant,) * view.length + words[end:]

    def typed_load(self, state: State, address: Value, result_type: InputOperand) -> Value:
        value = self.memory_load(state, address, result_type)
        view = address.constant
        if isinstance(value.constant, ObservedByteCount) and operand_type(result_type) != 'usize':
            return Value(poison=True)
        if isinstance(value.constant, ActiveUnionField) and value.constant.union_type != operand_type(result_type):
            self.unknown('union-storage-type')
            return Value(value.tokens, poison=True)
        if (isinstance(view, NamedCallbackSlot) and len(address.tokens) == 1 and not address.poison
                and address.initialization == 'definite' and operand_type(result_type) == view.callback.pointer_type):
            token, = address.tokens
            if (token.region == 'global:decl:' + view.declaration and state.kind.get(token.region) == 'const'
                    and token.path == (('field', view.field),) and (token.region, token.path) not in state.memory):
                return Value(constant=view.callback)
        if (isinstance(view, WordRange) and operand_type(result_type) == f'[{view.length}]u16'
                and not address.poison and address.initialization == 'definite' and len(address.tokens) == 1):
            if self.range_recorder is not None:
                self.range_recorder.disqualified = True
            token, = address.tokens
            saved = state.word_contents.get(token.region)
            if (saved and saved[0] == view.field and len(saved[1]) == view.capacity
                    and token.region not in state.status and token.region not in state.uncertain):
                words = saved[1][view.start:view.start + view.length]
                if all(word is not None for word in words):
                    return aggregate(tuple(Value(constant=word) for word in words))
            return Value(poison=True)
        if isinstance(value.constant, FunctionTable) and value.constant.pointer_type == operand_type(result_type):
            return value
        if isinstance(value.constant, IntegerAddress) and pointer_type(result_type) and not value.tokens and not value.poison:
            return value
        if isinstance(value.constant, NullPointer):
            if value.constant.type_name == operand_type(result_type):
                return value
            return dataclasses.replace(value, poison=True, constant=None)
        if pointer_type(result_type) and not value.tokens and value.length != 'zero':
            value.poison = True
        return value

    def loaded_empty_slice_pointer(self, state: State, node: Instruction, address: Value,
                                   origin: tuple[str, Path]) -> bool:
        if not self.active or not node.operands or not node.result_type:
            return False
        region, path = origin
        if (address.poison or address.initialization != 'definite' or len(address.tokens) != 1
                or state.kind.get(region) != 'stack' or region.endswith(SUMMARY)
                or region in state.status or region in state.uncertain or path[-1:] != (('slice', 'ptr'),)
                or any(step != 'field' for step, _ in path[:-1])):
            return False
        source = self.dispatch.body(self.active[-1]).source(node)
        if (source is None or source.tag != 'ptr_slice_ptr_ptr' or not source.operands
                or source.result_type != '*const ' + node.result_type
                or self.source_type(source.operands[0]) != '*const []' + node.result_type[3:]):
            return False
        descriptor = path[:-1]
        parent = state.memory.get((region, descriptor))
        if (parent is None or parent.length != 'zero' or parent.initialization != 'definite'
                or parent.poison or parent.tokens or parent.fields):
            return False
        return not any(owner == region and any(step != 'field' for step, _ in location)
                       for owner, location in state.memory)

    def empty_slice_pointer(self, state: State, node: Instruction) -> EmptySlicePointer | None:
        if not self.active or not node.operands:
            return None
        source = self.dispatch.body(self.active[-1]).source(node)
        if source is None or source.tag not in ('ptr_add', 'load', 'ptr_cast'):
            return None
        value = state.env.get(source.number)
        if (value is not None and value.poison and value.initialization == 'definite'
                and not value.tokens and isinstance(value.constant, EmptySlicePointer)
                and value.constant.pointer_type == source.result_type):
            return value.constant
        return None

    def conditional_pointer_return(self, state: State, node: Instruction) -> bool:
        if state.callers or node.operands is None or len(node.operands) != 1 or not self.active:
            return False
        result = node.operands[0]
        if result.kind != 'ref' or not isinstance(result.value, str) or state.result.origin is None:
            return False
        region, path = state.result.origin
        if state.kind.get(region) != 'param' or not path or any(kind != 'field' or type(index) is not int for kind, index in path):
            return False
        if any(cell_region == region and overlap(cell_path, path)
               for cell_region, cell_path in state.memory):
            return False
        pending = list(self.functions[self.active[-1]][0].body)
        while pending:
            definition = pending.pop()
            if definition.number == result.value:
                if definition.tag != 'load' or not (definition.result_type or '').startswith('*'):
                    return False
                self.requirements.add(('pointer-content', region, path, ()))
                return True
            for arm in definition.arms:
                pending.extend(arm)
        return False

    def store(self, state: State, node: Instruction, address: Value, value: Value):
        update = self.word_write(state, address, value) if (node.operands is not None
            and self.source_type(node.operands[0]) == '*u16' and isinstance(address.constant, WordRange)
            and address.constant.length == 1) else None
        store_type = self.source_type(node.operands[1]) if node.operands and len(node.operands) == 2 else None
        if store_type and self.source_type(node.operands[0]) != '*' + store_type:
            store_type = None
        recorder = self.range_recorder
        if recorder is not None:
            recorder.record_store(address, value, store_type, update is not None)
            recorder.in_store = True
        try:
            self.memory_store(state, address, value, store_type=store_type)
        finally:
            if recorder is not None:
                recorder.in_store = False
        if (node.operands is not None and len(node.operands) == 2 and self.active and self.page_source_reviewed
                and node.operands[1].kind == 'aggregate'
                and len(address.tokens) == 1 and not address.poison and address.initialization == 'definite'):
            slot = self.dispatch.body(self.active[-1]).source(node)
            token, = address.tokens
            if (slot and slot.tag == 'alloc' and not token.path and not token.region.endswith(SUMMARY)
                    and state.kind.get(token.region) == 'stack' and initializes_reviewed_backing(self.functions, node.operands[1], slot.result_type)):
                state.reviewed_backings.add(token.region)
        if update:
            region, field, words = update
            state.word_contents[region] = field, words

    def array_copy_range(self, state: State, node: Instruction, index: int, value: Value) -> tuple[Token, int, str] | None:
        if (not self.active or len(value.tokens) != 1 or value.poison or value.initialization != 'definite'
                or type(value.length) is not int or not 0 < value.length <= REGION_LIMIT):
            return None
        token, = value.tokens
        if (token.region.endswith(SUMMARY) or state.kind.get(token.region) != 'heap'
                or token.region in state.status or token.region in state.uncertain):
            return None
        body = self.dispatch.body(self.active[-1])
        span = body.source(node, index)
        if span and span.tag == 'slice_ptr':
            span = body.source(span)
        if not span or span.tag != 'slice':
            return None
        offset = body.source(span)
        if not offset or offset.tag != 'ptr_add' or not offset.operands or len(offset.operands) != 2:
            return None
        cast = body.source(offset)
        if not cast or cast.tag != 'ptr_cast':
            return None
        field = body.source(cast)
        if not field or (slot := field_index(field)) is None:
            return None
        array = array_pointer_type(field.result_type)
        if (not array or span.result_type != '[]' + array[1] or cast.result_type != '[*]' + array[1]
                or offset.result_type != cast.result_type or self.source_type(offset.operands[1]) != 'usize'):
            return None
        argument = offset.operands[1]
        if argument.kind == 'constant':
            start = argument.value
        elif argument.kind == 'ref' and isinstance(argument.value, str):
            number = state.env.get(argument.value)
            if (number is None or number.poison or number.initialization != 'definite' or number.tokens or number.fields):
                return None
            start = number.constant
        else:
            return None
        if type(start) is not int or start < 0 or start + value.length > array[0]:
            return None
        path: Path = (('field', slot),)
        if token.path != (path + (('elem', '?'),) if start else path):
            return None
        return dataclasses.replace(token, path=path), start, array[1]

    def copy_array_fields(self, state: State, node: Instruction, destination: Value, source: Value) -> bool:
        if (node.tag != 'memcpy' or not node.operands or len(node.operands) != 2 or state.trace is not None
                or destination.length != source.length or type(source.length) is not int):
            return False
        target = self.array_copy_range(state, node, 0, destination)
        origin = self.array_copy_range(state, node, 1, source)
        if target is None or origin is None:
            return False
        dst, first, child = target
        src, start, source_child = origin
        if child != source_child or dst.region == src.region:
            return False
        cells: dict[Path, Value] = {}
        for (region, path), value in state.memory.items():
            if region == dst.region and path[:1] == dst.path:
                return False
            if region != src.region or path[:1] != src.path:
                continue
            if len(path) != 3 or path[1][0] != 'elem' or path[2][0] != 'field':
                return False
            index = path[1][1]
            if not isinstance(index, int):
                return False
            if start <= index < start + source.length:
                if (value.poison or value.tokens or value.fields or value.initialization != 'definite'
                        or type(value.constant) is not int):
                    return False
                cells[dst.path + (('elem', first + index - start), path[2])] = value
        if len({path[1] for path in cells}) != source.length:
            return False
        for path, value in cells.items():
            write_cell(state.memory, dst.region, path, dataclasses.replace(value, origin=None))
        return True

    def invalidate_raw_storage(self, state: State, destination: Value):
        regions = {token.region for token in destination.tokens}
        slots = []
        for (region, path), stored in state.memory.items():
            if region in regions:
                if isinstance(stored.constant, (ActiveUnionField, UnionPayload)):
                    slots.append((region, path, 'union-storage-write'))
                elif isinstance(stored.length, ObservedByteCount) or isinstance(stored.constant, ObservedByteCount):
                    slots.append((region, path, 'byte-count-storage-write'))
        for region, path, reason in slots:
            self.unknown(reason)
            write_cell(state.memory, region, path, Value(poison=True))

    def memory_store(self, state: State, pointer: Value, value: Value, *, definite: bool = False, store_type: str | None = None):
        forget_written_bytes(state, pointer)
        def embedded_arenas(candidate: Value) -> set[str]:
            markers = {candidate.constant} if isinstance(candidate.constant, str) and candidate.constant in state.arena_slots else set()
            for field in candidate.fields:
                markers.update(embedded_arenas(field))
            return markers
        marker = value.constant if isinstance(value.constant, str) and value.constant.startswith('arena:') else None
        state.ambiguous_arenas.update(embedded_arenas(value) - {marker})
        for arena_marker, slot in state.arena_slots.items():
            if slot is not None and any(token.region == slot[0] for token in pointer.tokens) and marker != arena_marker:
                state.ambiguous_arenas.add(arena_marker)
        if marker in state.arena_slots:
            if pointer.poison or len(pointer.tokens) != 1:
                state.ambiguous_arenas.add(marker)
            else:
                token = next(iter(pointer.tokens))
                slot = (token.region, token.path)
                prior = state.arena_slots[marker]
                if prior is None and not token.path and token.region.startswith('stack:') and not token.region.endswith(SUMMARY):
                    overlapping = {other for other, existing in state.arena_slots.items() if other != marker and existing == slot}
                    state.ambiguous_arenas.update(overlapping)
                    if overlapping:
                        state.ambiguous_arenas.add(marker)
                    state.arena_slots[marker] = slot
                elif prior != slot or value.origin not in (None, slot):
                    state.ambiguous_arenas.add(marker)
        for arena_marker, slot in state.arena_slots.items():
            if slot is not None and any(token.region == slot[0] for token in value.tokens):
                is_handle = isinstance(value.constant, AllocatorHandle) and value.constant.marker == arena_marker
                local = all(token.region.startswith('stack:') and not token.path for token in pointer.tokens)
                if not is_handle or not local or pointer.poison or len(pointer.tokens) != 1:
                    state.ambiguous_arenas.add(arena_marker)
        if self.inference is not None and state.trace is not None:
            self.inference.on_store(state, pointer, value, store_type, definite)
        if self.range_recorder is not None and not self.range_recorder.in_store:
            if definite:
                self.range_recorder.disqualified = True
            else:
                self.range_recorder.record_store(pointer, value, store_type, False)
        if not pointer.tokens:
            self.unknown('unknown-provenance')
        self.use(state, pointer, write=True)
        for token in pointer.tokens:
            unknown_index = any(step[1] == '?' for step in token.path)
            strong = len(pointer.tokens) == 1 and not token.region.endswith(SUMMARY) and not unknown_index
            cell = (token.region, token.path)
            occupied = cell in state.memory or any(region == token.region and len(path) > len(token.path) and path[:len(token.path)] == token.path
                                                  for region, path in state.memory)
            if not strong and not occupied:
                strong = True
            stored = value
            if (unknown_index and not definite) or len(pointer.tokens) != 1 or token.region.endswith(SUMMARY):
                stored = dataclasses.replace(value, initialization='partial')
            if strong:
                write_cell(state.memory, token.region, token.path, stored, store_type=store_type,
                           allocation_lengths=state.allocation_lengths)
            else:
                write_cell(state.memory, token.region, token.path, union([read_cell(state.memory, token.region, token.path), stored]))
        if pointer.poison or not pointer.tokens:
            self.unknown('unknown-provenance')

    def free(self, state: State, value: Value, handle: Value, extent: str, loc: Location):
        if value.length == 'zero' and value.initialization == 'definite' and not value.poison:
            return
        if value.poison or value.initialization == 'partial' or not value.tokens:
            self.unknown('unknown-provenance')
            return
        if self.inference is not None and state.trace is not None:
            self.inference.on_free(state, value, handle, extent, loc)
        targets = {}
        for token in sorted(value.tokens, key=token_key):
            targets.setdefault((token.region, token.path), token)
        elementwise = value.origin is not None and any(step[0] == 'elem' for step in value.origin[1])
        ambiguous = len(targets) > 1 and not elementwise and not self.teardown_depth

        def invalid(borrow: Location, invalidated: Location):
            if ambiguous:
                self.unknown('ambiguous-free')
            else:
                self.reject(state, ('R2', borrow, invalidated, loc))

        for token in targets.values():
            kind = state.kind.get(token.region, 'unknown')
            if any(step[0] == 'field' for step in token.path):
                invalid(token.borrow, loc)
                continue
            if token.path:
                self.unknown('free-base')
                continue
            if token.region in state.status and token.region in state.uncertain:
                self.unknown('maybe-dead')
                continue
            elif token.region in state.status:
                invalid(token.borrow, state.status[token.region])
                continue
            elif kind in ('stack', 'global', 'const'):
                invalid(token.borrow, loc)
                continue
            elif kind == 'param':
                handles = tuple(sorted(handle_regions(handle)))
                if not handles:
                    self.unknown('allocator-handle')
                self.requirements.add(('free-capable', token.region, token.path, handles))
            elif kind != 'heap':
                self.unknown('unknown-provenance')
            elif not handle_regions(handle) or token.region not in state.owner:
                self.unknown('allocator-handle')
            elif token.region in state.allocation_providers and state.allocation_providers[token.region] is None:
                self.unknown('unproven-allocation-provider')
                continue
            elif not (state.owner[token.region] & handle_regions(handle)):
                invalid(token.borrow, loc)
                continue
            elif len(state.owner[token.region]) != 1 or len(handle_regions(handle)) != 1:
                self.unknown('possible-allocator-mismatch')
            elif token.region in state.allocation_providers and state.allocation_providers[token.region] != interface_provider(handle):
                self.unknown('unproven-allocation-provider')
                continue
            elif state.extent.get(token.region) != extent:
                self.unknown('free-extent')
            if ambiguous and token.region not in state.status:
                state.status[token.region] = loc
                state.uncertain.add(token.region)
            elif not ambiguous:
                state.status[token.region] = loc
                if token.region.endswith(SUMMARY):
                    state.uncertain.add(token.region)
                else:
                    state.uncertain.discard(token.region)

    def key_table_comparison(self, state: State, key: Value, entries: tuple[KeyEntry, ...] | None) -> tuple[str, int | None, int | None, bytes | None]:
        def read(value: Value) -> tuple[bool, bytes | None, int | None]:
            span = live_byte_span(state, value)
            if span is None:
                return False, None, None
            length = span[2]
            return True, b'' if length == 0 else known_bytes(state, value), length

        valid, query_bytes, query_length = read(key)
        if not valid or entries is None:
            return 'unknown', None, None, query_bytes
        matched = []
        uncertain = False
        for index, entry in enumerate(entries):
            stored = Value(frozenset({entry.token}) if entry.token is not None else frozenset(), length=entry.length)
            live, data, length = read(stored)
            if not live:
                uncertain = True
            elif query_length != length:
                continue
            elif query_bytes is None or data is None:
                uncertain = True
            elif query_bytes != data:
                continue
            elif entry.inserted_bytes != data:
                uncertain = True
            else:
                matched.append(index)
        if uncertain or len(matched) > 1:
            return 'unknown', None, None, query_bytes
        if not matched:
            return 'miss', None, None, query_bytes
        index = matched[0]
        return 'hit', entries[index].value, index, query_bytes

    def key_table_put_fits(self, state: State, args: list[Value], policy: TablePolicy | None) -> bool:
        if policy is None or len(args) < 3 or state.merges or args[0].poison or args[0].initialization != 'definite' or len(args[0].tokens) != 1:
            return False
        receiver = next(iter(args[0].tokens))
        if (not key_table_receiver(receiver) or state.kind.get(receiver.region) != 'stack'
                or receiver.region in state.status or receiver.region in state.uncertain):
            return False
        key = frozenset({(receiver.region, receiver.path)})
        summary = state.maps.get(key)
        if summary is None or len(summary.tables) != 1:
            return False
        table = next(iter(summary.tables))
        stored = load_cell(state.memory, receiver.region, receiver.path)
        if (stored.constant != KEY_TABLE_STORAGE or stored.initialization != 'definite' or len(stored.tokens) != 1
                or {t.region for t in stored.tokens} != summary.tables or next(iter(stored.tokens)).path
                or state.kind.get(table) != 'heap' or state.extent.get(table) != 'many' or table.endswith(SUMMARY)
                or table in state.status or table in state.uncertain):
            return False
        provider = allocation_provider(args[1])
        if (provider is None or provider.path or state.allocation_providers.get(table) != provider
                or state.owner.get(table) != frozenset({provider.region})
                or state.kind.get(provider.region) not in ('stack', 'heap', 'global')
                or provider.region in state.status or provider.region in state.uncertain):
            return False
        if summary.table_shape is None:
            return False
        buckets, used = summary.table_shape
        if (type(buckets) is not int or buckets == 0 or buckets >= 1 << 64 or not policy.reachable(buckets)
                or type(used) is not int or not 0 <= used <= policy.capacity(buckets)):
            return False
        if (live_byte_span(state, args[2]) is None or summary.entries is None or len(summary.entries) != used
                or any(live_byte_span(state, Value(frozenset({entry.token}) if entry.token is not None else frozenset(),
                                                  length=entry.length)) is None for entry in summary.entries)):
            return False
        match, _, _, _ = self.key_table_comparison(state, args[2], summary.entries)
        return match == 'hit' or used < policy.capacity(buckets)

    def key_table_effect(self, state: State, node: Instruction, frame: str, effect: str, args: list[Value],
                         policy: TablePolicy | None = None) -> Value:
        if (not args or len(args[0].tokens) != 1 or args[0].poison or
                args[0].initialization != 'definite' or state.merges):
            self.unknown('key-table-receiver')
            return Value(poison=True)
        receiver = next(iter(args[0].tokens))
        if not key_table_receiver(receiver):
            self.unknown('key-table-receiver')
            return Value(poison=True)
        map_key = frozenset([(receiver.region, receiver.path)])
        summary = state.maps.get(map_key)
        stored = self.memory_load(state, args[0])
        if summary is None:
            fields = stored.fields
            if (stored.poison or len(fields) != 6 or any(f.poison or f.initialization != 'definite' for f in fields)
                    or any(f.length != 'zero' for f in fields[:3])
                    or any(type(f.constant) is not int or f.constant != 0 for f in fields[3:5])):
                self.unknown('key-table-initialization')
                return Value(poison=True)
        elif (stored.constant != KEY_TABLE_STORAGE or len(summary.tables) != 1
              or {t.region for t in stored.tokens} != summary.tables
              or any(r in state.status or r in state.uncertain for r in summary.tables)):
            self.unknown('key-table-storage')
            return Value(poison=True)
        if effect != 'key-table-get':
            provider = allocation_provider(args[1]) if len(args) > 1 else None
            if (provider is None or provider.path or state.kind.get(provider.region) not in ('stack', 'heap', 'global')
                    or provider.region in state.status or provider.region in state.uncertain
                    or (summary and any(state.owner.get(r) != frozenset({provider.region})
                                        or state.allocation_providers.get(r) != provider for r in summary.tables))):
                self.unknown('key-table-allocator')
                return Value(poison=True)
        if effect != 'key-table-deinit':
            key = args[1 if effect == 'key-table-get' else 2]
            if key.poison or key.initialization != 'definite' or (not key.tokens and key.length != 'zero'):
                self.unknown('key-table-key-provenance')
                return Value(poison=True)
            if effect == 'key-table-put' and summary:
                for token in summary.keys:
                    self.use(state, Value(frozenset([token])))
        entries = () if summary is None else summary.entries
        comparison = self.key_table_comparison(state, key, entries) if effect != 'key-table-deinit' else None
        value = self.key_table_storage_effect(state, node, frame, effect, args)
        if effect == 'key-table-get' and comparison is not None:
            match, found, _, _ = comparison
            if match == 'miss':
                return Value(constant=False)
            if match == 'hit' and found is not None:
                return Value(constant=found)
        if effect == 'key-table-put':
            current = state.maps[map_key]
            if summary is None:
                for table in current.tables:
                    state.allocation_providers[table] = provider
            match, _, matched_index, query_bytes = comparison
            buckets, used = ((0, 0) if summary is None else
                             summary.table_shape if summary.table_shape is not None else (None, None))
            if summary is None:
                match = 'miss'
            if match == 'unknown':
                self.unknown('key-table-insertion')
                current.entries = None
            elif match == 'hit':
                current.keys = summary.keys if summary is not None else frozenset()
                if entries is not None and matched_index is not None:
                    scalar = args[3].constant if len(args) > 3 and not args[3].poison and args[3].initialization == 'definite' else None
                    scalar = scalar if type(scalar) is int and 0 <= scalar < 1 << 32 else None
                    updated = list(entries)
                    updated[matched_index] = dataclasses.replace(updated[matched_index], value=scalar)
                    current.entries = tuple(updated)
            elif entries is not None and (len(key.tokens) == 1 or not key.tokens and key.length == 'zero'):
                scalar = args[3].constant if len(args) > 3 and not args[3].poison and args[3].initialization == 'definite' else None
                scalar = scalar if type(scalar) is int and 0 <= scalar < 1 << 32 else None
                token = next(iter(key.tokens)) if key.tokens else None
                current.entries = entries + (KeyEntry(token, key.length, scalar, query_bytes),)
            if (policy is None or type(buckets) is not int or type(used) is not int or buckets < 0 or buckets >= 1 << 64
                    or not policy.reachable(buckets) or not 0 <= used <= policy.capacity(buckets)):
                buckets, used = None, None
            elif match == 'miss':
                if used == policy.capacity(buckets):
                    buckets = policy.grown(buckets)
                if buckets >= 1 << 64:
                    buckets, used = None, None
                else:
                    used += 1
            elif match == 'unknown':
                if used == policy.capacity(buckets):
                    buckets = None
                used = None
            tables = current.tables
            stamp = Value(frozenset(Token(r, (), state.loc) for r in tables), constant=KEY_TABLE_STORAGE, poison=True)
            retained_entries = current.entries
            self.memory_store(state, args[0], stamp)
            current.entries = retained_entries
            current.table_shape = (buckets, used) if buckets is not None and used is not None else None
        elif effect == 'key-table-deinit':
            self.memory_store(state, args[0], Value(poison=True, initialization='partial'))
        return value

    def key_table_storage_effect(self, state: State, node: Instruction, frame: str, effect: str, args: list[Value]) -> Value:
        if not args or not args[0].tokens or args[0].poison:
            self.unknown('unknown-provenance')
            for arg in args:
                self.use(state, arg)
            return Value(poison=True)
        map_key = frozenset((token.region, token.path) for token in args[0].tokens)
        summary = state.maps.get(map_key, MapSummary())
        handle = args[1] if len(args) > 1 else Value(poison=True)
        if effect == 'key-table-get':
            key = args[1] if len(args) > 1 else Value(poison=True)
            self.use(state, args[0])
            self.use(state, key)
            if summary.empty:
                return Value(constant=False)
            for token in summary.keys:
                self.use(state, Value(frozenset([token])))
            return Value()
        if effect == 'key-table-put':
            key = args[2] if len(args) > 2 else Value(poison=True)
            if key.poison or not key.tokens:
                self.unknown('unknown-provenance')
            self.use(state, args[0])
            self.use(state, handle)
            self.use(state, key)
            tables = summary.tables
            if not tables:
                table = fresh(state, heap_site('map', map_key) + ':table')
                state.kind[table] = 'heap'
                state.owner[table] = handle_regions(handle)
                state.extent[table] = 'many'
                state.status.pop(table, None)
                state.uncertain.discard(table)
                if not state.owner[table]:
                    self.unknown('allocator-handle')
                tables = frozenset([table])
            state.maps[map_key] = MapSummary(summary.keys | key.tokens, tables, False)
            return Value()
        self.use(state, args[0])
        self.use(state, handle)
        for table in summary.tables:
            self.free(state, Value(frozenset([Token(table, (), state.loc)])), handle, 'many', state.loc)
        state.maps.pop(map_key, None)
        return Value()

    def sqlite_effect(self, state: State, node: Instruction, frame: str, effect: str, args: list[Value]) -> list[tuple[State, Value]]:
        def fresh_value(kind: str, owners: frozenset[str] = frozenset()) -> Value:
            region = fresh(state, kind + ':' + frame + ':' + node.number)
            state.kind[region] = kind
            state.owner[region] = owners
            return Value(frozenset({Token(region, (), state.loc)}))

        def invalidate(region: str):
            state.status[region] = state.loc
            state.uncertain.discard(region)

        def unsupported(reason: str) -> list[tuple[State, Value]]:
            self.unknown('sqlite-' + reason)
            return [(state, Value(poison=True))]

        if not args or (state.merges and effect != 'sqlite-close'):
            return unsupported('contract-scope')
        if effect == 'sqlite-open':
            if (args[0].poison or args[0].tokens or len(args[0].fields) != 5
                    or (args[0].fields[4].constant is not False
                        and args[0].fields[4].constant != NullPointer('?*root.Diagnostic'))
                    or args[0].fields[4].initialization != 'definite'):
                return unsupported('open-options')
            return [(state, aggregate((fresh_value('sqlite-connection'), Value(constant=False))))]

        receiver = args[0]
        if effect != 'sqlite-column':
            if len(receiver.tokens) != 1 or receiver.poison:
                return unsupported('receiver')
            address = next(iter(receiver.tokens))
            if address.region.endswith(SUMMARY) or any(index == '?' for _, index in address.path):
                return unsupported('receiver')
            if state.merges:
                cell = state.memory.get((address.region, address.path))
                if cell is None or cell.initialization != 'definite':
                    return unsupported('receiver')
            receiver = self.memory_load(state, receiver)
        if effect in ('sqlite-prepare', 'sqlite-close'):
            kind, field = 'sqlite-connection', 0
        elif effect == 'sqlite-column':
            kind, field = 'sqlite-row', 0
        else:
            kind, field = 'sqlite-statement', 1
        if receiver.poison or len(receiver.fields) <= field:
            return unsupported('receiver')
        handle = receiver.fields[field]
        if len(handle.tokens) != 1 or handle.poison:
            return unsupported('handle')
        token = next(iter(handle.tokens))
        region = token.region
        if token.path or region.endswith(SUMMARY) or state.kind.get(region) != kind:
            return unsupported('handle')
        self.use(state, handle)
        if region in state.status:
            return [(state, Value(poison=True))]

        if effect == 'sqlite-prepare':
            if not args[1].tokens or args[1].poison:
                return unsupported('sql-provenance')
            self.use(state, args[1])
            stmt = fresh_value('sqlite-statement', frozenset({region}))
            return [(state, aggregate((args[0], stmt)))]
        if effect == 'sqlite-close':
            outstanding = [child for child, child_kind in state.kind.items()
                           if child_kind == 'sqlite-statement'
                           and (state.merges or region in state.owner[child])
                           and (child not in state.status or child in state.uncertain)]
            if outstanding:
                if not state.merges and any(child not in state.uncertain for child in outstanding):
                    return [(state, Value(exit_kind='error'))]
                return unsupported('outstanding-statements')
            invalidate(region)
            return [(state, Value(exit_kind='success'))]
        if effect == 'sqlite-parameter-name':
            borrow = Value(frozenset({Token(region, (), state.loc)}))
            return [(clone_state(state), Value(constant=False)), (state, borrow)]
        if effect == 'sqlite-column':
            observation = fresh(state, 'byte-count:' + frame + ':' + node.number)
            state.kind[observation] = 'byte-count'
            payload = Value(frozenset({Token(region, (), state.loc)}), length=ObservedByteCount(observation))
            value = dataclasses.replace(aggregate((Value(), Value(), Value(), payload, payload)),
                                        constant=UnionPayload('root.Value', '@typeInfo(root.Value).@"union".tag_type.?',
                                                              tuple((n, n) for n in range(5))))
            return [(state, value)]

        self.use(state, receiver.fields[0])
        for child, child_kind in state.kind.items():
            if child_kind == 'sqlite-row' and region in state.owner[child] and child not in state.status:
                invalidate(child)
        if effect == 'sqlite-finalize':
            invalidate(region)
        if effect != 'sqlite-step':
            return [(state, Value())]
        error = clone_state(state)
        done = clone_state(state)
        row = fresh_value('sqlite-row', frozenset({region}))
        return [(done, Value(constant=False, exit_kind='success')),
                (state, dataclasses.replace(aggregate((row,)), exit_kind='success')),
                (error, Value(exit_kind='error'))]

    def contract_allocate_slice(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, node, args, frame = call.state, call.node, call.args, call.frame
        element = slice_element(error_union_payload(node.result_type or ''))
        if element is None or element.sentinel or element.qualified:
            self.unknown('missing-effect')
            return call.done(Value(poison=True))
        size = (args[1].constant if len(args) > 1 and not args[1].poison
                and args[1].initialization == 'definite' else None)
        if type(size) is int and size == 0:
            call.failure = None
            return call.done(Value(length='zero'))
        observed = (element.child == 'u8' and isinstance(size, ObservedByteCount) and state.kind.get(size.region) == 'byte-count'
                    and not size.region.endswith(SUMMARY) and node.operands and len(node.operands) == 3
                    and self.source_type(node.operands[2]) == 'usize' and not args[1].tokens and not args[1].fields)
        if not observed and (type(size) is not int or size < 0):
            self.unknown('allocation-length')
            size = None
        region = fresh(state, 'heap:' + frame + ':' + node.number)
        state.kind[region] = 'heap'
        if element.child == 'u8':
            state.byte_regions.add(region)
        state.allocation_providers[region] = interface_provider(args[0])
        state.owner[region] = (handle_regions(args[0]) if args and not args[0].poison
                               and args[0].initialization == 'definite' else frozenset())
        if not state.owner[region]:
            self.unknown('allocator-handle')
        state.extent[region] = element.extent
        width = 1 if element.child == 'u8' else integer_bytes(element.child)
        if width == 1 and size is not None:
            state.allocation_lengths[region] = size
        elif width is not None and type(size) is int:
            state.allocation_lengths[region] = size * width
        state.status.pop(region, None)
        state.uncertain.discard(region)
        return call.done(Value(frozenset([Token(region, (), state.loc)]), length=size if size is not None else 'unknown'))

    def contract_allocate(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, node, args, frame, effect = call.state, call.node, call.args, call.frame, call.effect
        region = fresh(state, 'heap:' + frame + ':' + node.number)
        state.kind[region] = 'heap'
        if byte_type(node.text if node.operands is None else node.result_type or ''):
            state.byte_regions.add(region)
        if node.operands is not None:
            state.allocation_providers[region] = interface_provider(args[0])
        state.owner[region] = handle_regions(args[0]) if args else frozenset()
        if not state.owner[region]:
            self.unknown('allocator-handle')
        state.extent[region] = effect.removeprefix('allocate-')
        state.status.pop(region, None)
        state.uncertain.discard(region)
        return call.done(Value(frozenset([Token(region, (), state.loc)])))

    def contract_free(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, args, effect = call.state, call.args, call.effect
        if len(args) > 1:
            self.free(state, args[1], args[0], effect.removeprefix('free-'), state.loc)
        else:
            self.unknown('missing-effect')
        return call.done(Value())

    def contract_allocator_handle(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, node, args, callee, effect = call.state, call.node, call.args, call.callee, call.effect
        handle = args[0] if args else Value(poison=True)
        marker = ''
        if effect == 'arena-handle':
            slots = {token.region for token in handle.tokens}
            markers = [marker for marker, slot in state.arena_slots.items() if slot is not None and slot[0] in slots]
            if (len(markers) == 1 and not handle.poison and len(handle.tokens) == 1
                    and (next(iter(handle.tokens)).region, next(iter(handle.tokens)).path) == state.arena_slots[markers[0]]):
                marker = markers[0]
            else:
                state.ambiguous_arenas.update(markers)
        if node.operands is None:
            return call.done(handle)
        table = self.dispatch.returned_table(callee, node.result_type or '', 1) if effect == 'arena-handle' else None
        if table is None:
            return call.done(dataclasses.replace(handle, constant=AllocatorHandle(callee.name, marker)))
        return call.done(Value(handle.tokens, fields=(handle, Value(constant=table)), poison=handle.poison,
                               initialization=handle.initialization,
                               constant=CallbackAllocatorHandle(callee.name, marker, callbacks=table.fields)))

    def contract_arena_init(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, node, frame = call.state, call.node, call.frame
        marker = 'arena:' + frame + ':' + node.number
        if marker in state.arena_slots:
            state.ambiguous_arenas.add(marker)
        else:
            state.arena_slots[marker] = None
        return call.done(Value(constant=marker))

    def contract_allocator_deinit(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, args = call.state, call.args
        handles = handle_regions(args[0]) if args else frozenset()
        if not handles:
            self.unknown('allocator-handle')
        for region, owner in state.owner.items():
            if owner & handles:
                state.status[region] = state.loc
                state.uncertain.discard(region)
        return call.done(Value())

    def contract_arena_release(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, args, effect = call.state, call.args, call.effect
        receiver = args[0] if args else Value(poison=True)
        loaded = self.memory_load(state, receiver) if effect == 'arena-reset' else receiver
        marker = loaded.constant if isinstance(loaded.constant, str) and loaded.constant.startswith('arena:') else None
        slot = state.arena_slots.get(marker) if marker else None
        handles = handle_regions(receiver) if effect == 'arena-reset' else frozenset([loaded.origin[0]]) if loaded.origin else frozenset()
        exact = (marker is not None and slot is not None and marker not in state.ambiguous_arenas
                 and not state.merges and not loaded.poison and loaded.initialization == 'definite'
                 and (loaded.origin == slot if effect == 'arena-deinit' else
                      len(receiver.tokens) == 1 and not receiver.poison
                      and (next(iter(receiver.tokens)).region, next(iter(receiver.tokens)).path) == slot))
        if not exact:
            self.unknown('arena-origin')
        for region, owner in state.owner.items():
            if owner & handles:
                state.status[region] = state.loc
                if exact and owner == handles:
                    state.uncertain.discard(region)
                else:
                    self.unknown('arena-origin')
                    state.uncertain.add(region)
        return call.done(Value())

    def contract_alignment_units(self, call: ContractCall) -> list[tuple[State, Value]]:
        units = call.args[0] if len(call.args) == 1 else Value(poison=True)
        known = (units.constant if not units.poison and units.initialization == 'definite' and not units.tokens
                 and not units.fields and type(units.constant) is int else None)
        if known is None or not 0 < known < 2**64 or known & (known - 1):
            return call.done(Value())
        return call.done(Value(constant=known.bit_length() - 1))

    def contract_print(self, call: ContractCall) -> list[tuple[State, Value]]:
        node = call.node
        if node.operands is None and not print_scope(node.text):
            self.unknown('contract-scope')
        return self.contract_read_arguments(call)

    def contract_reads(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, args = call.state, call.args
        for arg in args:
            self.use(state, arg)
        return call.done(Value())

    def contract_read_arguments(self, call: ContractCall) -> list[tuple[State, Value]]:
        state = call.state
        pointers = set()
        for argument in call.args:
            for value in nested_values(argument):
                self.use(state, value)
                if not value.tokens and value.length not in ('unknown', 'zero', 0):
                    self.unknown('argument-provenance')
                pointers.update(value.tokens)
        stored = frozenset(token for (region, path), cell in state.memory.items() for pointer in pointers
                           if region == pointer.region and path[:len(pointer.path)] == pointer.path for token in cell.tokens)
        self.use(state, Value(stored))
        return call.done(Value())

    def contract_observe(self, call: ContractCall) -> list[tuple[State, Value]]:
        return call.done(Value())

    def contract_key_table(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, node, args, frame, effect = call.state, call.node, call.args, call.frame, call.effect
        if node.operands is not None:
            no_allocation = effect == 'key-table-put' and self.key_table_put_fits(state, args, call.policy)
            value = self.key_table_effect(state, node, frame, effect, args, call.policy)
            if no_allocation and call.failure is not None and not value.poison:
                call.failure = None
                value = dataclasses.replace(value, exit_kind='success')
            return call.done(value)
        return call.done(self.key_table_storage_effect(state, node, frame, effect, args))

    def contract_sqlite(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, node, args, frame, effect = call.state, call.node, call.args, call.frame, call.effect
        outcomes = self.sqlite_effect(state, node, frame, effect, args)
        if call.failure is not None:
            return call.done(outcomes[0][1])
        return outcomes

    def contract_byte_list(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, args, effect = call.state, call.args, call.effect
        value, no_allocation = self.byte_list_effect(state, effect, args)
        if no_allocation and call.failure is not None:
            call.failure = None
            value = dataclasses.replace(value, exit_kind='success')
        return call.done(value)

    def contract_intern_list(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, args, effect = call.state, call.args, call.effect
        value, no_allocation = self.intern_list_effect(state, effect, args)
        if no_allocation and call.failure is not None:
            call.failure = None
            value = dataclasses.replace(value, exit_kind='success')
        return call.done(value)

    def contract_list(self, call: ContractCall) -> list[tuple[State, Value]]:
        state, node, args, frame, effect = call.state, call.node, call.args, call.frame, call.effect
        return call.done(self.list_effect(state, node, frame, effect, args))

    def call(self, state: State, node: Instruction, args: list[Value], name: str | None, frame: str) -> list[tuple[State, Value]]:
        failure = None

        def done(value: Value) -> list[tuple[State, Value]]:
            if failure is None:
                return [(state, value)]
            return [(state, dataclasses.replace(value, exit_kind='success')), (failure, Value(exit_kind='error'))]
        if not name or len(self.functions.get(name, [])) != 1:
            state.word_contents.clear()
            for argument in args:
                for marker, slot in state.arena_slots.items():
                    if slot is not None and (any(token.region == slot[0] for token in argument.tokens)
                                             or contains_arena(argument, marker)):
                        state.ambiguous_arenas.add(marker)
            target = node.operands[0].value if node.operands else None
            external = isinstance(target, ExternalFunction)
            self.unresolved.add((self.active[-1], state.loc, target.symbol if external else name or '<indirect>'))
            self.unknown('undeclared-external' if external else 'unresolved-callee')
            return done(Value(poison=True))
        self.reached_instances.add(name)
        callee = self.functions[name][0]
        if node.operands is None:
            contract = DECLARED.bind_name(name, frozenset({'sqlite'}) if self.sqlite else frozenset())
        else:
            if node.result_type is None:
                self.unknown('missing-call-type')
            parameters = [arg for arg in callee.body if arg.tag == 'arg']
            callers = self.functions.get(self.active[-1], []) if self.active and len(parameters) == len(args) else []
            contract = structured_contract(
                callee, node.result_type, self.functions,
                reviewed_fixtures=self.corpus is not None and self.corpus.reviewed_fixtures,
                intern_pool=self.corpus is not None and self.corpus.intern_pool,
                caller=callers[0] if callers else None,
                call_site=CallSite(node.tag, node.origin) if node.origin is not None else None,
            )
            if contract and contract[1] in ('allocate-one', 'free-one', 'allocate-many', 'free-many',
                                             'allocate-slice'):
                provider = interface_provider(args[0]) if args else None
                if provider is None:
                    contract = None
                elif provider.constructor == ALLOCATOR_INTERFACE:
                    self.requirements.add(('allocator-interface', provider.region, (), ()))
        if contract and node.operands is not None:
            receiver = args[0] if args else Value()
            if contract[1] == 'allocator-deinit':
                if (not receiver.tokens or receiver.poison or receiver.initialization != 'definite'
                        or any(token.path or token.region not in state.reviewed_backings for token in receiver.tokens)):
                    self.unknown('allocator-backing')
                    return done(Value(poison=True))
            for argument in args:
                if isinstance(argument.constant, AllocatorHandle):
                    bodies = self.functions.get(argument.constant.constructor, ())
                    if (len(bodies) == 1 and bodies[0].source_digest == DEBUG_ALLOCATOR_SOURCE
                            and (not argument.tokens or any(token.path or token.region not in state.reviewed_backings
                                                           for token in argument.tokens))):
                        self.unknown('allocator-backing')
                        return done(Value(poison=True))
        if contract:
            state.word_contents.clear()
            identity, effect, _reason = contract
            self.contracts.add(identity)
            self.contract_instances.add(name)
            failure = clone_state(state) if effect in FALLIBLE_EFFECTS and error_union_call(node) else None
            policy = contract.table_policy if isinstance(contract, BoundContract) else None
            return CONTRACT_EFFECTS[effect](self, ContractCall(state, node, args, frame, callee, effect, failure, policy))
        for argument in args:
            for marker, slot in state.arena_slots.items():
                if (slot is not None and not (isinstance(argument.constant, AllocatorHandle) and argument.constant.marker == marker)
                        and (any(token.region == slot[0] for token in argument.tokens) or contains_arena(argument, marker))):
                    state.ambiguous_arenas.add(marker)
        if callee.declaration is None and not name.startswith(self.root_prefixes):
            self.missing.add(name)
            self.unknown('missing-effect')
            return done(Value(poison=True))
        arg_positions: list[int] | None = None
        if node.operands is not None:
            parameters = [arg for arg in callee.body if arg.tag == 'arg']
            if parameters and parameters[0].parameter_index is not None:
                positions = [arg.parameter_index for arg in parameters]
                if any(index is None or index >= len(args) for index in positions):
                    self.unknown('call-argument-position')
                    return done(Value(poison=True))
                arg_positions = positions
                args = [args[index] for index in positions]
            elif parameters and len(parameters) != len(args):
                self.unknown('call-argument-position')
                return done(Value(poison=True))
        heap_arguments = frozenset(token.region for arg in args if len(arg.tokens) == 1 and not arg.poison
                                   and arg.initialization == 'definite' for token in arg.tokens
                                   if state.kind.get(token.region) == 'heap' and not token.region.endswith(SUMMARY)
                                   and token.region not in state.status and token.region not in state.uncertain)
        if name in self.active:
            depth = self.active.count(name)
            if (self.inference is not None or node.operands is None or depth >= 8 or self.active[-1] != name
                    or len(self.heap_arguments) < depth or not all(self.heap_arguments[-depth:])
                    or not heap_arguments.difference(*self.heap_arguments[-depth:])):
                self.unknown('recursive-summary')
                return done(Value(poison=True))
        if self.engine is not None and self.param_recorder is None:
            applied = self.engine.apply(state, node, args, name, frame)
            if applied is not None:
                return applied
        if self.param_recorder is not None:
            if self.has_indexed_loop(name):
                recorder = self.param_recorder
                arg_specs = []
                for idx, arg in enumerate(args):
                    op_idx = arg_positions[idx] if arg_positions is not None else idx
                    op = node.operands[op_idx + 1] if node.operands and op_idx + 1 < len(node.operands) else None
                    sym = recorder.sym_env.get((frame, op.value)) if op is not None and op.kind == 'ref' else None
                    if _is_expr(sym):
                        arg_specs.append(SymArgVal(sym))
                    elif isinstance(sym, SymPtr) and len(arg.tokens) == 1:
                        tok, = arg.tokens
                        arg_specs.append(SymPtrArg(sym.region, sym.path_parts, tok.borrow, tok.identity, arg.constant))
                    elif len(arg.tokens) == 1 and next(iter(arg.tokens)).region in recorder.region_map:
                        tok, = arg.tokens
                        arg_specs.append(SymPtrArg(recorder.region_map[tok.region], tok.path, tok.borrow, tok.identity, arg.constant))
                    elif isinstance(sym, SymAgg) and len(sym.fields) == len(arg.fields):
                        arg_specs.append(SymAggVal(tuple(SymArgVal(fs) if _is_expr(fs) else f for fs, f in zip(sym.fields, arg.fields))))
                    else:
                        arg_specs.append(arg)
                recorder.flush_checks()
                recorder.steps.append(SymCall(name, tuple(arg_specs), node.result_type))
                before_v, before_u, before_r = len(self.violations), len(self.unproven), len(self.requirements)
                self.param_recorder = None
                try:
                    outcomes = self.call(state, node, args, name, frame)
                finally:
                    self.param_recorder = recorder
                if (len(outcomes) != 1 or outcomes[0][1].exit_kind not in ('normal', 'success')
                        or len(self.violations) != before_v or len(self.unproven) != before_u
                        or len(self.requirements) != before_r):
                    recorder.disqualified = True
                else:
                    recorder.invalidate_entry_mem()
                    recorder.return_sym = None
                return outcomes
            arg_syms = []
            for idx in range(len(args)):
                op_idx = arg_positions[idx] if arg_positions is not None else idx
                op = node.operands[op_idx + 1] if node.operands and op_idx + 1 < len(node.operands) else None
                sym = self.param_recorder.sym_env.get((frame, op.value)) if op is not None and op.kind == 'ref' else None
                arg_syms.append(sym)
            self.param_recorder.pending_arg_syms.append(arg_syms)
        pkey = self.param_call_key(name, args) if self.param_recorder is None else None
        if pkey is not None:
            for summary in self.param_caches.get(pkey, ()):
                replayed = param_replay_summary(self, state, node, args, frame, summary)
                if replayed is not None:
                    return replayed
        record_this = pkey is not None and pkey in self.param_seen
        if pkey is not None and not record_this and len(self.param_seen) < PARAM_BUCKET_LIMIT:
            self.param_seen.add(pkey)
        before_loc = state.loc
        frame_id = frame + '/' + node.number
        recording: ParametricRecorder | None = None
        if record_this:
            before_v, before_u, before_r = len(self.violations), len(self.unproven), len(self.requirements)
            before_reached = frozenset(self.reached_instances)
            before_interpreted = frozenset(self.interpreted_instances)
            before_contracts = frozenset(self.contracts)
            before_contract_instances = frozenset(self.contract_instances)
            before_kind = dict(state.kind)
            before_status = dict(state.status)
            before_uncertain = set(state.uncertain)
            before_merges = set(state.merges)
            before_maps = dict(state.maps)
            before_lists = dict(state.lists)
            before_list_storage = dict(state.list_storage)
            before_arena_slots = dict(state.arena_slots)
            before_ambiguous = set(state.ambiguous_arenas)
            before_bytes = dict(state.byte_contents)
            before_reviewed = set(state.reviewed_backings)
            entry_regions = frozenset(
                r for r in state.kind
                if r not in state.status and r not in state.uncertain
                and not r.startswith('stack:' + frame_id + ':')
                and not r.startswith('stack:' + frame_id + '/')
            )
            recording = ParametricRecorder(frame_id, entry_regions, args)
            self.param_recorder = recording
        state.callers.append(Frame(state.env, state.assumptions))
        state.env = {}
        state.assumptions = {}
        self.active.append(name)
        self.heap_arguments.append(heap_arguments)
        self.call_sites.append(node)
        self.discharged.add(name)
        try:
            normal, errors = self.function(self.functions[name][0], state, args, frame_id)
        finally:
            self.call_sites.pop()
            self.heap_arguments.pop()
            self.active.pop()
            if recording is not None:
                self.param_recorder = None
            elif self.param_recorder is not None and self.param_recorder.pending_arg_syms:
                self.param_recorder.pending_arg_syms.pop()
        is_fallible = error_union_call(node)
        outcomes = [(self.resume(exit_state, before_loc),
                     dataclasses.replace(result, exit_kind='success') if is_fallible else result)
                    for exit_state, result in normal]
        if (node.operands is not None and node.result_type == 'mem.Allocator'
                and callee.declaration == 'std:heap/debug_allocator.zig::@14227'
                and callee.source_digest == DEBUG_ALLOCATOR_SOURCE and len(parameters) == len(args) == 1):
            outcomes = [(exit_state, self.allocator_handle_result(callee, parameters[0].result_type, args[0], exit_state, result))
                        for exit_state, result in outcomes]
        for error in errors:
            result = error.result if error.result.exit_kind == 'error' else Value(exit_kind='error')
            outcomes.append((self.resume(error, before_loc), result))
        if (recording is not None and not recording.disqualified and len(outcomes) == 1 and not errors
                and len(self.violations) == before_v and len(self.unproven) == before_u
                and len(self.requirements) == before_r):
            out_state, out_val = outcomes[0]
            callee_prefix = 'stack:' + frame_id + ':'
            sub_prefix = 'stack:' + frame_id + '/'
            new_regions = set(out_state.kind) - set(before_kind)
            clean_regions = (all((r.startswith(callee_prefix) or r.startswith(sub_prefix))
                                 and out_state.kind.get(r) == 'stack' and r not in out_state.uncertain
                                 for r in new_regions)
                             and all(out_state.kind.get(r) == before_kind.get(r)
                                     and out_state.status.get(r) == before_status.get(r)
                                     and (r in out_state.uncertain) == (r in before_uncertain)
                                     for r in recording.entry_regions))
            if (clean_regions and out_state.merges == before_merges and out_state.maps == before_maps
                    and out_state.lists == before_lists and out_state.list_storage == before_list_storage
                    and out_state.arena_slots == before_arena_slots and out_state.ambiguous_arenas == before_ambiguous
                    and out_state.byte_contents == before_bytes and out_state.reviewed_backings == before_reviewed
                    and not any(t.region not in recording.entry_regions for t in out_val.tokens)):
                recording.flush_checks()
                rsym = recording.return_sym if _is_expr(recording.return_sym) else None
                rptr = None
                if rsym is None and isinstance(recording.return_sym, SymPtr) and len(out_val.tokens) == 1 and not out_val.fields:
                    rtok, = out_val.tokens
                    rptr = SymPtrArg(recording.return_sym.region, recording.return_sym.path_parts, rtok.borrow, rtok.identity, out_val.constant)
                leaks_region = (rsym is None and rptr is None and (
                    any(t.region in recording.region_map for t in out_val.tokens)
                    or any(t.region in recording.region_map for f in out_val.fields for t in f.tokens)
                ))
                if leaks_region:
                    return outcomes
                rspec = ReturnSpec(rsym, rptr, None if (rsym is not None or rptr is not None) else out_val, out_val.exit_kind)
                summary = ParametricSummary(
                    steps=tuple(recording.steps),
                    result=rspec,
                    reached=frozenset(self.reached_instances - before_reached),
                    interpreted=frozenset(self.interpreted_instances - before_interpreted),
                    contracts=frozenset(self.contracts - before_contracts),
                    contract_instances=frozenset(self.contract_instances - before_contract_instances),
                    distinct_regions=tuple(recording.region_map.values()),
                )
                assert pkey is not None
                bucket = self.param_caches.setdefault(pkey, [])
                if len(bucket) >= PARAM_CACHE_LIMIT:
                    bucket.pop(0)
                bucket.append(summary)
        return outcomes

    def allocator_handle_result(self, callee: Function, receiver_type: str | None, receiver: Value, state: State, result: Value) -> Value:
        reviewed_fixture = self.corpus is not None and self.corpus.reviewed_fixtures
        if receiver_type not in (DEBUG_ALLOCATOR_RECEIVER, RETAINED_DEBUG_ALLOCATOR_RECEIVER):
            return result
        if (len(result.fields) != 2 or result.poison or result.initialization != 'definite' or len(receiver.tokens) != 1
                or receiver.poison or receiver.initialization != 'definite' or result.fields[0].tokens != receiver.tokens):
            return result
        table = result.fields[1].constant
        if not isinstance(table, FunctionTable) or receiver_type is None or not reviewed_debug_table(self.functions, table, receiver_type):
            return result
        token, = receiver.tokens
        marker = ''
        if (reviewed_fixture and receiver_type == DEBUG_ALLOCATOR_RECEIVER and not token.path
                and state.kind.get(token.region) == 'stack' and token.region not in state.status
                and token.region not in state.uncertain and not token.region.endswith(SUMMARY)):
            marker = 'debug-allocator'
        return dataclasses.replace(result, constant=CallbackAllocatorHandle(callee.name, marker, callbacks=table.fields))

    def anchored_location(self, node: Instruction) -> Location:
        return self.anchored(instruction_location(node))

    def anchored(self, location: Location) -> Location:
        if self.anchors.isdisjoint(self.active):
            return location
        for depth in range(1, len(self.active)):
            if self.active[depth] in self.anchors:
                return instruction_location(self.call_sites[depth - 1])
        return location

    def interface_field(self, projection: Instruction) -> tuple[Interface, InterfaceField] | None:
        index = field_index(projection)
        if (index is None or not self.active or not projection.operands or projection.result_type is None
                or not projection.result_type.startswith('*const *const fn ')):
            return None
        entries = self.functions.get(self.active[-1])
        if not entries:
            return None
        return DECLARED.bind_interface(self.source_type(projection.operands[0]), index, projection.result_type[len('*const '):],
                                       self.source_digests, entries[0].target)

    def releases_through_interface(self, node: Instruction) -> bool:
        bound = self.interface_call(node)
        return bound is not None and bound[1].effect in INTERFACE_RELEASES

    def reaches_interface_release(self, name: str) -> bool:
        """Whether interpreting instance `name` can free or move an allocation through the allocator interface:
        its body, or a body it reaches through direct calls that bind no contract, calls the interface's free or remap."""
        if name in self.interface_releases:
            return self.interface_releases[name]
        self.interface_releases[name] = False
        self.active.append(name)
        try:
            pending = list(self.functions[name][0].body)
            found = False
            while pending and not found:
                node = pending.pop()
                pending.extend(child for arm in node.arms for child in arm)
                if node.tag not in ('call', 'call_never_tail', 'call_always_tail', 'call_never_inline') or not node.operands:
                    continue
                callee = node.operands[0]
                if callee.kind == 'function' and isinstance(callee.value, str):
                    entries = self.functions.get(callee.value, [])
                    found = (len(entries) == 1 and structured_contract(entries[0], node.result_type, self.functions) is None
                             and self.reaches_interface_release(entries[0].name))
                else:
                    found = self.releases_through_interface(node)
        finally:
            self.active.pop()
        self.interface_releases[name] = found
        return found

    def interface_call(self, node: Instruction) -> tuple[Interface, InterfaceField] | None:
        if not self.active or not node.operands:
            return None
        load = self.dispatch.body(self.active[-1]).source(node)
        return self.interface_load(load) if load is not None and load.tag == 'load' else None

    def interface_load(self, load: Instruction) -> tuple[Interface, InterfaceField] | None:
        projection = self.dispatch.body(self.active[-1]).source(load) if self.active else None
        if projection is None or projection.result_type != '*const ' + (load.result_type or ''):
            return None
        return self.interface_field(projection)

    def table_definition(self, table: FunctionTable) -> str | None:
        if table.declaration:
            return 'global:decl:' + table.declaration
        if self.table_definitions is None:
            found: dict[FunctionTable, set[str]] = {}
            for name, entries in self.functions.items():
                pending = list(entries[0].body)
                while pending:
                    node = pending.pop()
                    pending.extend(child for arm in node.arms for child in arm)
                    operands = list(node.operands or ())
                    while operands:
                        operand = operands.pop()
                        if isinstance(operand.value, FunctionTable):
                            found.setdefault(operand.value, set()).add(name)
                        elif isinstance(operand.value, tuple):
                            operands.extend(operand.value)
            self.table_definitions = {key: frozenset(names) for key, names in found.items()}
        definers = self.table_definitions.get(table, frozenset())
        return next(iter(definers)) if len(definers) == 1 else None

    def declared_implementation(self, interface: Interface, table: FunctionTable) -> tuple[Function, Implementation] | None:
        definer = self.table_definition(table)
        if definer is None or definer.startswith('global:decl:'):
            return None
        function = self.functions[definer][0]
        implementation = interface.implementation(function)
        return (function, implementation) if implementation is not None else None

    def parameter_context(self, state: State, context: Value) -> bool:
        if context.poison or context.initialization != 'definite' or len(context.tokens) != 1:
            return False
        token, = context.tokens
        return token.region.startswith('param:') and token.path == (('field', 0),) and state.kind.get(token.region) == 'param'

    def reviewed_context(self, state: State, context: Value) -> bool:
        return (not context.poison and context.initialization == 'definite' and len(context.tokens) == 1
                and all(not token.path and token.region in state.reviewed_backings for token in context.tokens))

    def interface_handle(self, state: State, ctx: Value, table: FunctionTable | None) -> Value | None:
        if ctx.poison or ctx.initialization != 'definite' or len(ctx.tokens) != 1:
            return None
        token, = ctx.tokens
        if table is None:
            if self.parameter_context(state, ctx):
                self.requirements.add((ALLOCATOR_INTERFACE, token.region, (), ()))
                return Value(frozenset({Token(token.region, (), token.borrow, token.identity)}))
            return None
        definer = self.table_definition(table)
        if definer is None:
            return None
        table_value = Value(constant=table)
        return Value(ctx.tokens, fields=(ctx, table_value), constant=CallbackAllocatorHandle(definer, '', callbacks=table.fields))

    def interface_effect(self, state: State, node: Instruction, interface: Interface, field: InterfaceField,
                         table: FunctionTable | None, args: list[Value], frame: str) -> list[tuple[State, Value]]:
        self.contracts.add(interface.identity)
        declared = self.declared_implementation(interface, table) if table is not None else None
        if (field.effect != 'allocator-alloc' or declared is None or declared[1].context != 'reviewed-backing'
                or not args or not self.reviewed_context(state, args[0])):
            state.word_contents.clear()
        if args:
            forget_context_scalars(state, args[0])
        reviewed_backing = False
        if table is not None:
            target = table.fields[field.index].target
            self.reached_instances.add(target)
            self.contract_instances.add(target)
            if declared is None:
                self.unknown('unproven-allocation-provider')
                return [(state, Value(poison=True))]
            definer, implementation = declared
            if definer.declaration is not None:
                self.contracts.add(definer.declaration)
            if implementation.context == 'reviewed-backing':
                if not self.reviewed_context(state, args[0] if args else Value(poison=True)):
                    self.unknown('allocator-backing')
                    return [(state, Value(poison=True))]
                reviewed_backing = True
        handle = self.interface_handle(state, args[0], table) if args else None
        provider = interface_provider(handle) if handle is not None else None
        if handle is None or provider is None:
            self.unknown('unproven-allocation-provider')
            result = Value(poison=True)
            return [(state, result)]
        if field.effect == 'allocator-remap':
            return self.interface_remap(state, node, handle, provider, args, frame, reviewed_backing=reviewed_backing)
        return INTERFACE_EFFECTS[field.effect](self, state, node, handle, provider, args, frame)

    def interface_length(self, state: State, value: Value) -> int | ObservedByteCount | None:
        length = value.constant if not value.poison and value.initialization == 'definite' and not value.tokens and not value.fields else None
        if type(length) is int and length > 0:
            return length
        if isinstance(length, ObservedByteCount) and state.kind.get(length.region) == 'byte-count' and not length.region.endswith(SUMMARY):
            return length
        return None

    def interface_allocation(self, state: State, node: Instruction, frame: str, handle: Value, provider: AllocationProvider,
                             length: int | ObservedByteCount | None) -> str:
        region = fresh(state, 'heap:' + frame + ':' + node.number)
        state.kind[region] = 'heap'
        state.byte_regions.add(region)
        state.allocation_providers[region] = provider
        state.owner[region] = handle_regions(handle)
        state.extent[region] = 'many'
        if length is None:
            self.unknown('allocation-length')
        else:
            state.allocation_lengths[region] = length
        state.status.pop(region, None)
        state.uncertain.discard(region)
        return region

    def interface_address(self, region: str, alignment: Value, loc: Location) -> Value:
        exponent = alignment.constant if not alignment.poison and alignment.initialization == 'definite' else None
        aligned = AddressAlignment(1 << exponent) if type(exponent) is int and 0 <= exponent < 64 else None
        return Value(frozenset({Token(region, (), loc)}), constant=aligned)

    def interface_alloc(self, state: State, node: Instruction, handle: Value, provider: AllocationProvider,
                        args: list[Value], frame: str) -> list[tuple[State, Value]]:
        if len(args) != 4:
            self.unknown('missing-effect')
            return [(state, Value(poison=True))]
        failure = clone_state(state)
        region = self.interface_allocation(state, node, frame, handle, provider, self.interface_length(state, args[1]))
        return [(state, self.interface_address(region, args[2], state.loc)), (failure, Value(constant=NullPointer(node.result_type or '')))]

    def interface_region(self, state: State, memory: Value, handle: Value) -> str | None:
        if memory.poison or memory.initialization != 'definite' or len(memory.tokens) != 1:
            self.unknown('unknown-provenance')
            return None
        token, = memory.tokens
        if (token.path or state.kind.get(token.region) != 'heap' or token.region in state.status
                or token.region.endswith(SUMMARY) or token.region not in state.owner):
            return None
        length = memory.length
        recorded = state.allocation_lengths.get(token.region)
        if (recorded is None or length != recorded
                or isinstance(length, ObservedByteCount) and (state.kind.get(length.region) != 'byte-count' or length.region.endswith(SUMMARY))):
            self.unknown('free-extent')
            return ''
        return token.region

    def interface_free(self, state: State, node: Instruction, handle: Value, provider: AllocationProvider,
                       args: list[Value], frame: str) -> list[tuple[State, Value]]:
        if len(args) != 4:
            self.unknown('missing-effect')
            return [(state, Value())]
        memory = args[1]
        region = self.interface_region(state, memory, handle)
        if region and isinstance(memory.length, ObservedByteCount) and region not in state.allocation_providers:
            self.unknown('unproven-allocation-provider')
        elif region != '':
            self.free(state, memory, handle, state.extent.get(region, 'many') if region else 'many', state.loc)
        return [(state, Value())]

    def interface_retained(self, state: State, memory: Value, handle: Value) -> str | None:
        self.use(state, memory)
        region = self.interface_region(state, memory, handle)
        if not region:
            if region is None:
                self.unknown('allocation-resize')
            return None
        if (not (state.owner.get(region, frozenset()) & handle_regions(handle)) or len(state.owner[region]) != 1
                or state.allocation_providers.get(region) != interface_provider(handle)):
            self.unknown('unproven-allocation-provider')
            return None
        return region

    def resized(self, state: State, region: str, length: int | ObservedByteCount | None):
        old = state.allocation_lengths.get(region)
        shrinks = length is None or type(old) is not int or type(length) is not int or length < old
        if shrinks:
            for value in [*state.env.values(), *state.memory.values(), *(frame.env[key] for frame in state.callers for key in frame.env)]:
                if any(token.region == region and token.path and byte_offset(token) != 0 for token in value.tokens):
                    self.unknown('allocation-tail')
                    break
        forget_written_bytes(state, Value(frozenset({Token(region, (), state.loc)})))
        if length is None:
            self.unknown('allocation-length')
            state.allocation_lengths.pop(region, None)
        else:
            state.allocation_lengths[region] = length

    def interface_resize(self, state: State, node: Instruction, handle: Value, provider: AllocationProvider,
                         args: list[Value], frame: str) -> list[tuple[State, Value]]:
        if len(args) != 5:
            self.unknown('missing-effect')
            return [(state, Value(poison=True))]
        region = self.interface_retained(state, args[1], handle)
        if region is None:
            return [(state, Value(poison=True))]
        unchanged = clone_state(state)
        self.resized(state, region, self.interface_length(state, args[3]))
        return [(state, Value(constant=True)), (unchanged, Value(constant=False))]

    def interface_remap(self, state: State, node: Instruction, handle: Value, provider: AllocationProvider,
                        args: list[Value], frame: str, *, reviewed_backing: bool = False) -> list[tuple[State, Value]]:
        if len(args) != 5:
            self.unknown('missing-effect')
            return [(state, Value(poison=True))]
        region = self.interface_retained(state, args[1], handle)
        if region is None:
            return [(state, Value(poison=True))]
        old_len = state.allocation_lengths.get(region)
        length = self.interface_length(state, args[3])
        if (reviewed_backing and type(old_len) is int and type(length) is int
                and 0 < old_len <= 32768 and 0 < length <= 32768
                and not args[2].poison and args[2].initialization == 'definite'
                and type(args[2].constant) is int and 0 <= args[2].constant < 64):
            align = 1 << args[2].constant
            if (max(old_len, align) - 1).bit_length() == (max(length, align) - 1).bit_length():
                self.resized(state, region, length)
                return [(state, self.interface_address(region, args[2], state.loc))]
            return [(state, Value(constant=NullPointer(node.result_type or '')))]
        unchanged = clone_state(state)
        moved = clone_state(state)
        self.resized(state, region, length)
        in_place = self.interface_address(region, args[2], state.loc)
        target = self.interface_allocation(moved, node, frame, handle, provider, length)
        for (stored, path), value in list(moved.memory.items()):
            if stored == region:
                moved.memory[(target, path)] = value
        moved.status[region] = moved.loc
        moved.uncertain.discard(region)
        moved_address = self.interface_address(target, args[2], moved.loc)
        return [(state, in_place), (moved, moved_address), (unchanged, Value(constant=NullPointer(node.result_type or '')))]

    def resume(self, state: State, loc: Location) -> State:
        frame = state.callers.pop() if state.callers else Frame({})
        state.env = frame.env
        state.assumptions = frame.assumptions
        state.loc = loc
        state.flow = ''
        state.result = Value()
        return state

    def function(self, fn: Function, state: State, args: list[Value], frame: str) -> tuple[list[tuple[State, Value]], list[State]]:
        source = self.source_for(fn.name)
        baseline = source_line(source, fn.name)
        if fn.declaration is not None and fn.name not in self.live_after_cache:
            try:
                self.live_after_cache[fn.name] = live_after(fn.body, structured_uses, branch_target)
            except ValueError:
                self.live_after_cache[fn.name] = None
        if fn.declaration is not None and self.live_after_cache.get(fn.name) is None:
            self.unknown('unsupported-structured-cfg')
        if fn.name not in self.summaries:
            self.summaries[fn.name] = ((infer_parameter_return(fn) or infer_ordered_effects(fn))
                                       if self.summary_mode == 'patterns' else None)
        summary = self.summaries[fn.name]
        arg_index = 0
        for node in summary.parameters if summary else fn.body:
            if node.tag != 'arg':
                continue
            argument_type = node.text if node.operands is None else node.result_type or ''
            bound = args[arg_index] if arg_index < len(args) else Value(poison=pointer_type(argument_type))
            state.env[node.number] = bound
            if self.param_recorder is not None and self.param_recorder.pending_arg_syms:
                syms = self.param_recorder.pending_arg_syms[-1]
                if arg_index < len(syms) and syms[arg_index] is not None:
                    self.param_recorder.sym_env[(frame, node.number)] = syms[arg_index]
            if byte_type(argument_type):
                for token in bound.tokens:
                    state.byte_regions.add(token.region)
            arg_index += 1
        self.exit_stack.append([])
        if summary is None or self.param_recorder is not None or self.visits + len(fn.body) > self.visit_budget:
            leftover = self.walk([state], fn.body, frame, baseline)
        elif isinstance(summary, OrderedEffects):
            leftover = self.apply_effects(state, summary, frame, baseline)
        elif len(state.kind) > REGION_LIMIT:
            leftover = self.walk([state], fn.body, frame, baseline)
        else:
            self.visits += len(fn.body)
            self.interpreted_instances.add(fn.name)
            value = state.env[summary.parameter]
            for step in summary.path:
                state.loc = self.anchored(step.location)
                if isinstance(step, ReadThrough):
                    value = self.typed_load(state, value, step.result_type)
                else:
                    value = project_field(value, step.field, step.location, frame + ':' + step.site, step.origin)
                value = self.bound_tokens(value)
            state.env[summary.result_ref] = value
            leftover = self.instruction(state, summary.terminator, frame, baseline)
        exits = self.exit_stack.pop()
        for exit_state, _ in exits:
            discard_frame(exit_state.memory, frame)
            for region in tuple(exit_state.word_contents):
                if region.startswith(frame_stack(frame)):
                    del exit_state.word_contents[region]
            exit_state.env.clear()
            exit_state.assumptions.clear()
        for remaining in leftover:
            self.unknown('unresolved-branch' if remaining.flow.startswith('br:') else 'missing-return')
        errors = self.select([clone_state(exit_state) if value.exit_kind == 'unknown' else exit_state
                              for exit_state, value in exits if value.exit_kind in ('error', 'unknown')], 'error-return:' + fn.name)
        normal = self.select([exit_state for exit_state, value in exits if value.exit_kind != 'error'], 'return:' + fn.name)
        return [(exit_state, exit_state.result) for exit_state in normal], errors

    def apply_effects(self, state: State, summary: OrderedEffects, frame: str, baseline: int) -> list[State]:
        if summary.parameters:
            self.visits += len(summary.parameters)
            for parameter in summary.parameters:
                state.assumptions.pop(parameter.number, None)
            self.drop_dead_ssa(state, summary.parameters[-1])
        states = [state]
        for effect in summary.effects:
            if isinstance(effect, GuardedExit):
                states = self.apply_guard(states, effect, frame, baseline)
                continue
            site = effect.site
            outputs: list[State] = []
            for current in states:
                if not self.visit():
                    return []
                current.loc = self.anchored_location(site)
                current.assumptions.pop(site.number, None)
                if isinstance(effect, CallEffect):
                    arguments = [self.value(current, operand) for operand in effect.arguments]
                    outcomes = self.call_outputs(current, site, arguments, effect.target, frame)
                else:
                    if isinstance(effect, WriteEffect):
                        self.store(current, site, self.value(current, effect.address), self.value(current, effect.value))
                        result = Value()
                    elif isinstance(effect, ReadEffect):
                        result = self.typed_load(current, self.value(current, effect.address), effect.result_type)
                    elif isinstance(effect, FieldPointer):
                        result = self.field_address(current, site, self.value(current, effect.base), effect.field, frame)
                    elif isinstance(effect, LocalSlot):
                        result = stack_address(current, frame, site, effect.array)
                    else:
                        result = cast_array(self.value(current, effect.source), site, effect.array)
                    self.bind_result(current, site.number, result)
                    outcomes = [current]
                for output in outcomes:
                    self.drop_dead_ssa(output, site)
                outputs.extend(outcomes)
            states = outputs
        for current in states:
            if not self.visit():
                break
            self.instruction(current, summary.terminator, frame, baseline)
        return []

    def apply_guard(self, states: list[State], guard: GuardedExit, frame: str, baseline: int) -> list[State]:
        outputs: list[State] = []
        for state in states:
            if not self.visit():
                continue
            state.assumptions.pop(guard.branch.number, None)
            state.loc = self.anchored_location(guard.branch)
            for index, seed in self.branch_states(state, guard.branch, guard.predicate, frame):
                if not self.visit():
                    continue
                if (index == 0) == guard.returns_on_true:
                    self.instruction(seed, guard.returned, frame, baseline)
                else:
                    self.instruction(seed, guard.continued, frame, baseline)
                    self.drop_dead_ssa(seed, guard.continued)
                    seed.flow = ''
                    seed.env[guard.site.number] = seed.result
                    seed.result = Value()
                    outputs.append(seed)
        outputs = self.join(outputs, 'block:' + frame + ':' + guard.site.number)
        for output in outputs:
            self.drop_dead_ssa(output, guard.site)
        return outputs

    def branch_states(self, state: State, branch: Instruction, predicate: InputOperand | None, frame: str) -> Iterable[tuple[int, State]]:
        ref = operand_ref(predicate) if predicate is not None else None
        known = self.value(state, predicate) if predicate is not None else Value()
        truth = state.assumptions.get(ref) if ref is not None else None
        if isinstance(known.constant, bool):
            truth = known.constant
        conditional = branch.tag == 'cond_br' and len(branch.arms) == 2
        indices: Iterable[int] = range(len(branch.arms))
        cases = branch.switch_cases
        number = known.constant
        if (cases is not None and type(number) is int and known.initialization == 'definite'
                and not known.poison and not known.tokens and not known.fields):
            matches = [index for index, labels in enumerate(cases)
                       if any(low <= number <= high for low, high in labels)]
            if matches:
                indices = matches
            elif len(cases) < len(branch.arms):
                indices = (len(cases),)
        source = None
        selector = None
        if cases is not None and self.active:
            selector = self.dispatch.body(self.active[-1]).source(branch)
            if selector and selector.tag == 'get_union_tag' and selector.operands:
                source = operand_ref(selector.operands[0])
        value = state.env.get(source) if source is not None else None
        zero_count = None
        if conditional and truth is None and isinstance(known.constant, CountTest) and not known.poison:
            zero_count = known.constant.count, 0 if known.constant.zero_when else 1
        for index in indices:
            if conditional and truth is not None and (index == 0) != truth:
                continue
            seed = clone_state(state)
            seed.flow = ''
            seed.result = Value()
            if zero_count is not None and index == zero_count[1]:
                substitute_count(seed, zero_count[0], 0)
            if self.inference is not None and seed.trace is not None:
                self.inference.on_branch(seed, ref if conditional and truth is None else None, index == 0)
            if conditional and ref and truth is None:
                self.assume(seed, ref, index == 0)
            if source is not None and value is not None and cases is not None:
                group = value.constant
                labels = cases[index] if index < len(cases) else ()
                grouped = len(labels) > 1 or any(low != high for low, high in labels)
                if isinstance(group, UnionPayload) and not value.poison and value.initialization == 'definite':
                    if (selector is None or selector.result_type != group.tag_type
                            or self.source_type(selector.operands[0]) != group.union_type):
                        self.unknown('union-discriminant')
                        seed.env[source] = Value(poison=True)
                        yield index, seed
                        continue
                    remaining = group.in_arm(cases, index)
                    if not remaining.members:
                        continue
                    seed.env[source] = remaining.restrict(value, grouped=grouped)
                elif grouped:
                    if isinstance(group, ActiveUnionField) and not value.poison and group.number == number:
                        arm = branch.arms[index]
                        capture = arm[0] if arm else None
                        if (capture and capture.tag == 'agg_field_val' and capture.operands
                                and operand_ref(capture.operands[0]) == source and capture.union_member is not None
                                and any(low <= capture.union_member <= high for low, high in labels)):
                            selected = dataclasses.replace(group, capture=(frame, source, capture.number))
                            seed.env[source] = dataclasses.replace(value, constant=selected)
                    else:
                        seed.env[source] = Value(poison=True)
            yield index, seed

    def visit(self) -> bool:
        self.visits += 1
        if self.visits > self.visit_budget:
            self.unknown('budget:visits')
            return False
        if self.active:
            self.interpreted_instances.add(self.active[-1])
        return True

    def walk(self, states: list[State], body: list[Instruction], frame: str, baseline: int) -> list[State]:
        current = states
        for node in body:
            if node.tag in ('block', 'dbg_inline_block'):
                current = self.enter_block(current, node, frame, baseline)
                for output in current:
                    if node.operands is not None and not output.flow:
                        self.drop_dead_ssa(output, node)
            else:
                produced = []
                for state in current:
                    if state.flow:
                        produced.append(state)
                        continue
                    if not self.visit():
                        return []
                    outputs = self.instruction(state, node, frame, baseline)
                    for output in outputs:
                        if not output.flow or node.tag in ('br', 'repeat') or node.operands is None:
                            self.drop_dead_ssa(output, node)
                    produced.extend(outputs)
                current = produced
            if not current:
                break
        return current

    def drop_dead_ssa(self, state: State, node: Instruction):
        if node.operands is None:
            for ref in re.findall(r'%([0-9]+)!', node.text):
                state.env.pop(ref, None)
            if node.last_use:
                state.env.pop(node.number, None)
            return
        liveness = self.live_after_cache.get(self.active[-1])
        if liveness is not None:
            live = liveness[node.number]
            state.env = {ref: value for ref, value in state.env.items() if ref in live}
            state.assumptions = {ref: value for ref, value in state.assumptions.items() if ref in live}

    def enter_block(self, states: list[State], node: Instruction, frame: str, baseline: int) -> list[State]:
        outputs = []
        entering = []
        for state in states:
            if not state.flow or state.flow == 'br:' + node.number:
                state.flow = ''
                entering.append(state)
            else:
                outputs.append(state)
        if entering and self.active:
            self.interpreted_instances.add(self.active[-1])
        for state in entering:
            if not node.arms:
                state.env[node.number] = Value()
                outputs.append(state)
                continue
            for output in self.walk([state], node.arms[0], frame, baseline):
                if output.flow == 'br:' + node.number:
                    output.flow = ''
                if not output.flow:
                    output.env[node.number] = output.result
                    output.result = Value()
                outputs.append(output)
        return self.join(outputs, 'block:' + frame + ':' + node.number)

    def join(self, states: list[State], site: str) -> list[State]:
        groups: dict[str, list[State]] = {}
        for state in states:
            groups.setdefault(state.flow, []).append(state)
        joined = []
        for flow in sorted(groups):
            joined.extend(self.select(groups[flow], site + ('' if not flow else ':' + flow)))
        return joined

    def has_indexed_loop(self, name: str) -> bool:
        if name not in self.param_has_indexed_loop:
            fn = self.functions[name][0]
            if fn.declaration is not None and fn.name not in self.live_after_cache:
                try:
                    self.live_after_cache[fn.name] = live_after(fn.body, structured_uses, branch_target)
                except ValueError:
                    self.live_after_cache[fn.name] = None
            live = self.live_after_cache.get(fn.name)
            found = False
            if live is not None:
                pending = list(fn.body)
                while pending:
                    ins = pending.pop()
                    if ins.tag == 'loop' and len(ins.arms) == 1 and len(ins.arms[0]) == 5:
                        try:
                            if infer_indexed_update(ins, live) is not None:
                                found = True
                                break
                        except ValueError:
                            pass
                    for arm in ins.arms:
                        pending.extend(arm)
            self.param_has_indexed_loop[name] = found
        return self.param_has_indexed_loop[name]

    def param_call_key(self, name: str, args: list[Value]) -> tuple[str, tuple] | None:
        if self.summary_mode == 'off' or self.inference is not None or self.range_recorder is not None:
            return None
        cache: CanonicalCache = {}
        parts = []
        has_param = False
        for arg in args:
            if (not arg.poison and arg.initialization == 'definite' and not arg.tokens and not arg.fields
                    and type(arg.constant) in (int, bool)):
                parts.append(('scalar',))
                has_param = True
            elif (not arg.poison and arg.initialization == 'definite' and not arg.tokens and arg.fields
                  and all(not f.poison and f.initialization == 'definite' and not f.tokens and not f.fields
                          for f in arg.fields)):
                parts.append(('agg', len(arg.fields), tuple(type(f.constant) in (int, bool) for f in arg.fields)))
                has_param = True
            elif (not arg.poison and arg.initialization == 'definite' and len(arg.tokens) == 1 and not arg.fields
                  and next(iter(arg.tokens)).region.startswith('heap:')
                  and not any(i == '?' for _, i in next(iter(arg.tokens)).path)):
                tok, = arg.tokens
                parts.append(('heap_ptr', tok.path, tok.borrow, arg.constant))
                has_param = True
            else:
                parts.append(canonical(arg, cache))
        return (name, tuple(parts)) if has_param else None

    def indexed_update(self, loop: Instruction) -> IndexedUpdate | None:
        if self.summary_mode == 'off' or self.inference is not None or not self.active:
            return None
        key = self.active[-1], loop.number
        if key not in self.indexed_updates:
            live = self.live_after_cache.get(key[0])
            record = infer_indexed_update(loop, live) if live is not None else None
            if record is not None and self.source_type(record.bound) not in ('usize', 'u64'):
                record = None
            self.indexed_updates[key] = record
        return self.indexed_updates[key]

    def apply_indexed_update(self, state: State, loop: Instruction, update: IndexedUpdate,
                             frame: str, baseline: int) -> list[State]:
        load, *tail = loop.arms[0]
        states = self.walk([state], [load], frame, baseline)
        if not states:
            return []
        current, = states
        index = current.env.get(load.number)
        bound = self.value(current, update.bound)
        if (index is None or type(index.constant) is not int or type(bound.constant) is not int
                or any(value.poison or value.initialization != 'definite' or value.tokens or value.fields
                       for value in (index, bound))
                or not 0 <= index.constant < bound.constant <= min(update.capacity, 2**64 - 1)):
            self.indexed_fallbacks += 1
            return self.walk(states, tail, frame, baseline)
        self.indexed_applications += 1
        current.result = Value()
        return self.walk(states, list(update.effects), frame, baseline)

    def range_loop_bounds(self, state: State, loop: Instruction, update: IndexedUpdate) -> tuple[tuple[str, Path], int, int, str | None] | None:
        load, _, _, store_node, _ = loop.arms[0]
        if not load.operands:
            return None
        counter_ptr = self.value(state, load.operands[0])
        if counter_ptr.poison or counter_ptr.initialization != 'definite' or len(counter_ptr.tokens) != 1:
            return None
        ctok, = counter_ptr.tokens
        if (ctok.region.endswith(SUMMARY) or ctok.region in state.status or ctok.region in state.uncertain
                or any(index == '?' for _, index in ctok.path) or (self.strict and ctok in state.suspended)):
            return None
        counter = load_cell(state.memory, ctok.region, ctok.path)
        bound = self.value(state, update.bound)
        if (type(counter.constant) is not int or type(bound.constant) is not int
                or any(value.poison or value.initialization != 'definite' or value.tokens or value.fields
                       for value in (counter, bound))
                or not 0 <= counter.constant < bound.constant <= min(update.capacity, 2**64 - 1)):
            return None
        store_type = self.source_type(store_node.operands[1]) if store_node.operands and len(store_node.operands) == 2 else None
        if store_type and store_node.operands and self.source_type(store_node.operands[0]) != '*' + store_type:
            store_type = None
        return (ctok.region, ctok.path), counter.constant, bound.constant, store_type

    def range_env_key(self, state: State, frame: str, loop: Instruction, update: IndexedUpdate,
                      to_slot: dict[str, str]) -> tuple:
        cache: CanonicalCache = {}
        bound_ref = update.bound.value if update.bound.kind == 'ref' and isinstance(update.bound.value, str) else None
        live = self.live_after_cache.get(self.active[-1]) if self.active else None
        keep = live.get(loop.arms[0][-1].number) if live is not None else None
        return tuple((ref, canonical(norm_value(value, frame, to_slot), cache))
                     for ref, value in sorted(state.env.items())
                     if ref != bound_ref and (keep is None or ref in keep))

    def range_probe_key(self, state: State, frame: str, env_key: tuple, probe_cells: tuple[tuple[str, Path], ...],
                        to_slot: dict[str, str], from_slot: dict[str, str]) -> tuple:
        cache: CanonicalCache = {}
        values = tuple(canonical(norm_value(load_cell(state.memory, inst_region(region, frame, from_slot), path),
                                            frame, to_slot, strip_origin=True), cache)
                       for region, path in probe_cells)
        return env_key, values

    def range_step_valid(self, state: State, step: RangeStep, frame: str, from_slot: dict[str, str]) -> bool:
        for region, expected_kind in step.read_kinds:
            actual_region = inst_region(region, frame, from_slot)
            if state.kind.get(actual_region) != expected_kind or actual_region in state.status or actual_region in state.uncertain:
                return False
        for token in step.field_parent_tokens:
            actual = inst_token(token, frame, from_slot)
            if actual.region in state.status or actual.region in state.uncertain or actual in state.suspended:
                return False
        for token in step.used_tokens:
            actual = inst_token(token, frame, from_slot)
            if actual.region in state.status or actual.region in state.uncertain:
                return False
            if self.strict and actual in state.suspended:
                return False
        for region, path, expected, keep_origin in step.mem_reads:
            actual_region = inst_region(region, frame, from_slot)
            actual_val = load_cell(state.memory, actual_region, path)
            expected_val = inst_value(expected, frame, from_slot)
            if not keep_origin:
                actual_val = norm_value(actual_val, frame, strip_origin=True)
                actual_val = inst_value(actual_val, frame)
            if actual_val != expected_val:
                return False
        for address, _, _, _ in step.writes:
            actual_addr = inst_value(address, frame, from_slot)
            if len(actual_addr.tokens) != 1 or actual_addr.poison or actual_addr.initialization != 'definite':
                return False
            wtok, = actual_addr.tokens
            if (wtok.region in state.status or wtok.region in state.uncertain
                    or state.kind.get(wtok.region) in ('const', 'param')
                    or (self.strict and wtok in state.suspended)):
                return False
        return True

    def try_apply_range_summary(self, state: State, loop: Instruction, update: IndexedUpdate, frame: str) -> bool:
        if self.range_recorder is not None or not self.active:
            return True
        bounds = self.range_loop_bounds(state, loop, update)
        if bounds is None:
            return True
        counter_slot, start, bound, _ = bounds
        loop_key = (self.active[-1], loop.number)
        loop_cache = self.range_caches.get(loop_key)
        if loop_cache is None:
            return True
        to_slot, from_slot = frame_slot_maps(state, frame)
        env_key = self.range_env_key(state, frame, loop, update, to_slot)
        probe_key = self.range_probe_key(state, frame, env_key, loop_cache.probe_cells, to_slot, from_slot)
        entry = loop_cache.entries.get(probe_key)
        if entry is None or (inst_region(entry.counter_slot[0], frame, from_slot), entry.counter_slot[1]) != counter_slot:
            return True
        replayed = 0
        for index in range(start, bound):
            step = entry.steps.get(index)
            if step is None or not self.range_step_valid(state, step, frame, from_slot):
                break
            for address, value, store_type, has_word_write in step.writes:
                actual_addr = inst_value(address, frame, from_slot)
                actual_val = inst_value(value, frame, from_slot)
                word_upd = self.word_write(state, actual_addr, actual_val) if has_word_write else None
                self.memory_store(state, actual_addr, actual_val, store_type=store_type)
                if word_upd:
                    region, field, words = word_upd
                    state.word_contents[region] = field, words
            self.reached_instances.update(step.reached)
            self.interpreted_instances.update(step.interpreted)
            self.contracts.update(step.contracts)
            self.contract_instances.update(step.contract_instances)
            replayed += 1
        if replayed > 0:
            if not self.visit():
                return False
            write_cell(state.memory, counter_slot[0], counter_slot[1], Value(constant=start + replayed), store_type=entry.counter_type)
            self.range_applications += 1
            self.range_replayed_steps += replayed
            self.indexed_applications += 1
        return True

    def record_indexed_step(self, head_state: State, body_state: State, loop: Instruction, update: IndexedUpdate,
                            frame: str, baseline: int) -> list[State]:
        bounds = self.range_loop_bounds(head_state, loop, update)
        if bounds is None or self.range_recorder is not None or not self.active:
            return self.apply_indexed_update(body_state, loop, update, frame, baseline)
        counter_slot, index, _, store_type = bounds
        to_slot, from_slot = frame_slot_maps(head_state, frame)
        env_key = self.range_env_key(head_state, frame, loop, update, to_slot)
        live = self.live_after_cache.get(self.active[-1])
        keep = live.get(loop.arms[0][-1].number) if live is not None else None
        entry_env = {ref: value for ref, value in head_state.env.items() if keep is None or ref in keep}
        entry_assumptions = {ref: value for ref, value in head_state.assumptions.items() if keep is None or ref in keep}
        entry_regions = frozenset(head_state.kind)
        before_violations = len(self.violations)
        before_unproven = len(self.unproven)
        before_requirements = len(self.requirements)
        before_reached = frozenset(self.reached_instances)
        before_interpreted = frozenset(self.interpreted_instances)
        before_contracts = frozenset(self.contracts)
        before_contract_instances = frozenset(self.contract_instances)
        before_status = dict(head_state.status)
        before_uncertain = set(head_state.uncertain)
        before_merges = set(head_state.merges)
        before_maps = dict(head_state.maps)
        before_lists = dict(head_state.lists)
        before_list_storage = dict(head_state.list_storage)
        before_arena_slots = dict(head_state.arena_slots)
        before_ambiguous = set(head_state.ambiguous_arenas)
        before_bytes = dict(head_state.byte_contents)
        before_reviewed = set(head_state.reviewed_backings)
        recorder = RangeRecorder(frame, counter_slot, entry_regions, to_slot)
        self.range_recorder = recorder
        try:
            produced = self.apply_indexed_update(body_state, loop, update, frame, baseline)
        finally:
            self.range_recorder = None
        if (not recorder.disqualified and len(produced) == 1 and produced[0].flow == 'repeat'
                and len(self.violations) == before_violations and len(self.unproven) == before_unproven
                and len(self.requirements) == before_requirements):
            out = produced[0]
            callee_prefix = 'stack:' + frame + '/'
            new_regions = set(out.kind) - entry_regions
            clean_regions = (all(r.startswith(callee_prefix) and out.kind.get(r) == 'stack' and r not in out.uncertain for r in new_regions)
                             and all(out.kind.get(r) == head_state.kind.get(r)
                                     and out.status.get(r) == before_status.get(r)
                                     and (r in out.uncertain) == (r in before_uncertain)
                                     for r in entry_regions))
            if (clean_regions and out.merges == before_merges and out.env == entry_env and out.assumptions == entry_assumptions
                    and out.maps == before_maps and out.lists == before_lists and out.list_storage == before_list_storage
                    and out.arena_slots == before_arena_slots and out.ambiguous_arenas == before_ambiguous
                    and out.byte_contents == before_bytes and out.reviewed_backings == before_reviewed
                    and load_cell(out.memory, counter_slot[0], counter_slot[1]).constant == index + 1):
                step = RangeStep(
                    index=index,
                    mem_reads=tuple((r, p, v, ko) for (r, p), (v, ko) in sorted(recorder.mem_reads.items())),
                    read_kinds=tuple(sorted(recorder.read_kinds.items())),
                    used_tokens=tuple(sorted(recorder.used_tokens, key=lambda t: (t.region, str(t.path), t.borrow, t.identity))),
                    field_parent_tokens=tuple(sorted(recorder.field_parent_tokens, key=lambda t: (t.region, str(t.path), t.borrow, t.identity))),
                    writes=tuple(recorder.writes),
                    reached=frozenset(self.reached_instances - before_reached),
                    interpreted=frozenset(self.interpreted_instances - before_interpreted),
                    contracts=frozenset(self.contracts - before_contracts),
                    contract_instances=frozenset(self.contract_instances - before_contract_instances),
                )
                loop_key = (self.active[-1], loop.number)
                loop_cache = self.range_caches.get(loop_key)
                if loop_cache is None:
                    probes = tuple(cell for cell in sorted(recorder.mem_reads) if cell[0].startswith(ENV_SLOT_MARKER))
                    loop_cache = RangeLoopCache(probe_cells=probes)
                    self.range_caches[loop_key] = loop_cache
                probe_key = self.range_probe_key(head_state, frame, env_key, loop_cache.probe_cells, to_slot, from_slot)
                entry = loop_cache.entries.get(probe_key)
                if entry is None:
                    if len(loop_cache.entries) >= RANGE_CACHE_LIMIT:
                        del loop_cache.entries[next(iter(loop_cache.entries))]
                    entry = RangeEntry((norm_region(counter_slot[0], frame, to_slot), counter_slot[1]), store_type)
                    loop_cache.entries[probe_key] = entry
                if entry.counter_slot == (norm_region(counter_slot[0], frame, to_slot), counter_slot[1]):
                    entry.steps[index] = step
        return produced

    def teardown(self, state: State, body: list[Instruction]) -> tuple[str, str] | None:
        nodes: list[Instruction] = []

        def operands(node: Instruction) -> tuple[InputOperand, ...]:
            return tuple(parts(node.text)) if node.operands is None else node.operands

        def references(node: Instruction) -> list[str]:
            if node.operands is None:
                return re.findall(r'%([0-9]+)', node.text)
            return [ref for operand in node.operands if (ref := operand_ref(operand)) is not None]

        def collect(instructions: list[Instruction]):
            for node in instructions:
                nodes.append(node)
                for arm in node.arms:
                    collect(arm)

        def contains(instructions: list[Instruction], marker: str) -> bool:
            return any(node.number == marker or node.tag == marker or any(contains(arm, marker) for arm in node.arms)
                       for node in instructions)

        collect(body)
        definitions = {node.number: node for node in nodes}
        if self.active:
            enclosing: list[Instruction] = []

            def collect_enclosing(instructions: list[Instruction]):
                for node in instructions:
                    enclosing.append(node)
                    for arm in node.arms:
                        collect_enclosing(arm)

            collect_enclosing(self.functions[self.active[-1]][0].body)
            for node in enclosing:
                definitions.setdefault(node.number, node)
        tainted: dict[str, tuple[str, str]] = {}
        destructor: tuple[str, str, str] | None = None
        propagation = {'ptr_cast', 'bit_cast', 'addrspace_cast', 'optional_payload', 'unwrap_errunion_payload',
                       'wrap_errunion_payload', 'intcast', 'trunc', 'optional_payload_ptr', 'unwrap_errunion_payload_ptr',
                       'struct_field_ptr', 'slice_elem_ptr', 'ptr_elem_ptr', 'ptr_slice_ptr_ptr', 'ptr_slice_len_ptr',
                       'aggregate_init', 'union_init', 'splat'}
        for node in nodes:
            refs = references(node)
            tag = node.tag
            if tag in ('slice_elem_val', 'ptr_elem_val', 'array_elem_val'):
                values = operands(node)
                if len(values) >= 2:
                    sequence, index = operand_ref(values[0]), operand_ref(values[1])
                    if sequence is not None and index is not None:
                        tainted[node.number] = (index, sequence)
            elif tag == 'load':
                if refs and refs[-1] in tainted:
                    tainted[node.number] = tainted[refs[-1]]
            elif tag.startswith('struct_field_ptr_index_') or tag in propagation:
                if refs and refs[-1] in tainted:
                    tainted[node.number] = tainted[refs[-1]]
            elif tag in ('store', 'store_safe', 'memcpy', 'memmove', 'memset', 'memset_safe'):
                if len(refs) >= 2 and refs[1] in tainted:
                    tainted[refs[0]] = tainted[refs[1]]
            elif tag in ('call', 'call_never_tail', 'call_always_tail', 'call_never_inline'):
                if node.operands is None:
                    functions = re.findall(r"\(function '([^']+)'\)", node.text)
                    contract = DECLARED.bind_name(functions[-1], frozenset()) if functions else None
                else:
                    callee = node.operands[0] if node.operands else None
                    entries = self.functions.get(callee.value, []) if callee and callee.kind == 'function' and isinstance(callee.value, str) else []
                    contract = structured_contract(entries[0], node.result_type, self.functions, reviewed_fixtures=self.corpus is not None and self.corpus.reviewed_fixtures) if len(entries) == 1 else None
                    if contract is None and (self.releases_through_interface(node) or len(entries) == 1
                                             and self.reaches_interface_release(entries[0].name)):
                        return None
                if contract and contract[1] in ('free-one', 'free-many'):
                    sources = [ref for ref in refs if ref in tainted]
                    if sources:
                        if destructor is not None:
                            return None
                        destructor = (node.number, *tainted[sources[-1]])
        if destructor is None:
            return None
        destructor_ref, index, sequence = destructor
        index_node = definitions.get(index)
        if index_node is None or index_node.tag != 'load':
            return None
        load_operands = operands(index_node)
        slot = operand_ref(load_operands[-1]) if load_operands else None
        if slot is None:
            return None
        slot_value = state.env.get(slot)
        if slot_value is None or not slot_value.tokens:
            return None
        for token in slot_value.tokens:
            if load_cell(state.memory, token.region, token.path).constant != 0:
                return None
        updates = []
        for node in nodes:
            refs = references(node)
            if node.tag in ('store', 'store_safe') and refs and refs[0] == slot:
                updates.append(node)
        if len(updates) != 1:
            return None
        update_refs = references(updates[0])
        update = definitions.get(update_refs[1]) if len(update_refs) > 1 else None
        if update is None or update.tag not in ('add', 'add_safe', 'add_wrap'):
            return None
        add_operands = operands(update)
        if not any(operand_ref(operand) == index for operand in add_operands):
            return None
        if not any((operand.kind == 'constant' and operand.value == 1) if isinstance(operand, Operand)
                   else operand.strip().rstrip('!') in ('@.one_usize', '@.one_u64', '1') for operand in add_operands):
            return None

        def resolve(operand: InputOperand) -> str | None:
            ref = operand_ref(operand)
            seen = set()
            while ref is not None and ref not in seen:
                seen.add(ref)
                node = definitions.get(ref)
                if node is None or node.tag not in ('bit_cast', 'ptr_cast', 'addrspace_cast', 'intcast', 'trunc'):
                    break
                values = operands(node)
                target = operand_ref(values[-1]) if values else None
                if target is None:
                    break
                ref = target
            return ref

        guard = None
        for node in nodes:
            if node.tag not in ('cond_br', 'switch_br') or len(node.arms) != 2:
                continue
            if node.tag == 'switch_br' and node.operands is not None:
                continue
            condition = operands(node)
            condition_ref = operand_ref(condition[0]) if condition else None
            comparison = definitions.get(condition_ref) if condition_ref is not None else None
            if comparison is None or comparison.tag not in ('cmp_lt', 'cmp_lte', 'cmp_neq', 'cmp_gt', 'cmp_gte'):
                continue
            comparison_refs = [resolve(operand) for operand in operands(comparison)]
            if index not in comparison_refs:
                continue
            others = [ref for ref in comparison_refs if ref != index]
            if len(others) != 1 or others[0] is None:
                continue
            bound = definitions.get(others[0])
            if bound is None or bound.tag not in ('slice_len', 'ptr_slice_len_ptr'):
                continue
            bound_operands = operands(bound)
            if not bound_operands or resolve(bound_operands[-1]) != sequence:
                continue
            if contains(node.arms[0], destructor_ref) and not contains(node.arms[1], destructor_ref):
                continue_arm, exit_arm = node.arms
            elif contains(node.arms[1], destructor_ref) and not contains(node.arms[0], destructor_ref):
                continue_arm, exit_arm = node.arms[1], node.arms[0]
            else:
                continue
            if not contains(exit_arm, 'br') and not contains(exit_arm, 'ret'):
                continue
            if not (contains(continue_arm, 'repeat') or contains(body, 'repeat')):
                continue
            guard = node
            break
        if guard is None:
            return None
        if sum(1 for node in nodes if node.tag == 'repeat') != 1:
            return None
        if any(node.tag in ('ret', 'ret_safe', 'ret_load', 'trap', 'unreach') for node in nodes):
            return None
        for node in nodes:
            refs = references(node)
            if node.tag in ('store', 'store_safe', 'memcpy', 'memmove') and refs and refs[0] == sequence:
                return None
        return index, sequence

    def instruction(self, state: State, node: Instruction, frame: str, baseline: int) -> list[State]:
        tag, text = node.tag, node.text
        state.assumptions.pop(node.number, None)
        if tag == 'arg':
            return [state]
        operands: tuple[InputOperand, ...]
        if node.operands is None:
            operands = tuple(parts(text))
        else:
            operands = node.operands
            state.loc = self.anchored_location(node)
            if node.source is None and tag in SOURCE_TAGS and node.origin != 'error_trace_bookkeeping':
                self.unknown('missing-source')
            if any(operand.kind in UNINTERPRETED_OPERAND_KINDS and integer_address(operand) is None for operand in node.operands):
                self.unknown('unsupported-structured-operand')
            needs_type = tag in TYPE_PREFIX_TAGS or tag.startswith('struct_field_ptr_index_')
            if needs_type and (not operands or node.operands[0].kind != 'type'):
                if node.result_type is None:
                    self.unknown('missing-result-type')
                operands = (Operand('type', node.result_type), *operands)
        get = lambda i: self.value(state, operands[i]) if i < len(operands) else Value(poison=True)
        out = Value()
        if tag == 'dbg_stmt':
            m = re.search(r'(\d+):(\d+)', text)
            if m:
                state.loc = (baseline + int(m[1]) - 1, int(m[2]))
        elif tag in ('dbg_var_ptr', 'dbg_var_val', 'dbg_arg_inline', 'save_err_return_trace_index', 'dbg_empty_stmt', 'dbg_block_begin', 'dbg_block_end'):
            pass
        elif tag == 'set_err_return_trace':
            if node.origin == 'error_trace_bookkeeping':
                self.use(state, get(0))
            elif node.operands is not None:
                self.unknown('unsupported:set_err_return_trace')
        elif tag == 'err_return_trace':
            if node.operands is not None and node.origin != 'error_trace_bookkeeping':
                self.unknown('unsupported:err_return_trace')
            state.kind['internal:trace'] = 'internal'
            out = Value(frozenset([Token('internal:trace', (), state.loc)]))
        elif tag in ('alloc', 'ret_ptr'):
            out = stack_address(state, frame, node, array_pointer_type(node.result_type) if tag == 'alloc' else None)
        elif tag in ('store', 'store_safe'):
            self.store(state, node, get(0), get(1))
        elif tag == 'load':
            address = get(1)
            callback = None if isinstance(address.constant, InterfaceSlot) else self.dispatch.callback(self.active, self.call_sites, node)
            if isinstance(address.constant, InterfaceSlot):
                out = Value(constant=address.constant)
            elif callback:
                out = Value(constant=callback)
            elif self.interface_load(node):
                out = Value()
            else:
                out = self.typed_load(state, address, operands[0])
            if (out.poison and out.origin and not out.tokens and node.result_type is not None and many_pointer_type(node.result_type)
                    and self.loaded_empty_slice_pointer(state, node, get(1), out.origin)):
                out = Value(poison=True, constant=EmptySlicePointer(node.result_type))
        elif tag == 'wrap_errunion_err':
            out = dataclasses.replace(get(len(operands) - 1), exit_kind='error') if operands else Value(exit_kind='error')
        elif tag == 'unwrap_errunion_err':
            wrapped = get(len(operands) - 1) if operands else Value()
            if wrapped.exit_kind == 'error':
                out = dataclasses.replace(wrapped, exit_kind='normal')
        elif tag in ('is_err', 'is_non_err'):
            source = get(0)
            if source.exit_kind in ('success', 'error'):
                out = Value(constant=(source.exit_kind == 'error') == (tag == 'is_err'))
        elif tag == 'wrap_errunion_payload':
            out = dataclasses.replace(get(len(operands) - 1), exit_kind='success')
        elif tag in ('unwrap_errunion_payload', 'unwrap_errunion_payload_ptr'):
            out = dataclasses.replace(get(len(operands) - 1), exit_kind='normal')
        elif tag in ('intcast', 'int_cast', 'int_cast_safe', 'trunc'):
            integer = get(len(operands) - 1)
            target = re.fullmatch(r'([ui])(size|[0-9]{1,4})', operand_type(operands[0]))
            if target and type(integer.constant) is int and integer.initialization == 'definite' and not integer.poison:
                width = 64 if target[2] == 'size' else int(target[2])
                signed = target[1] == 'i'
                if 0 < width <= 4096:
                    sign_bit = 1 << (width - 1)
                    minimum, maximum = (-sign_bit, sign_bit - 1) if signed else (0, (1 << width) - 1)
                    number = integer.constant
                    if tag == 'trunc':
                        number &= (1 << width) - 1
                        if signed and number >= sign_bit:
                            number -= 1 << width
                    if minimum <= number <= maximum:
                        out = Value(constant=number)
        elif node.integer_cast is not None:
            integer = get(len(operands) - 1)
            if ((type(integer.constant) is int and integer.initialization == 'definite'
                 and not integer.poison and not integer.tokens and not integer.fields
                 and node.integer_cast.contains(integer.constant))
                    or (node.integer_cast.bits == 64 and not node.integer_cast.signed
                        and self.symbolic_count(state, integer) is not None
                        and self.source_type(operands[-1]) in ('usize', 'u64'))):
                out = Value(constant=integer.constant)
        elif tag == 'borrow':
            out = get(0)
        elif tag == 'lifetime_end':
            for token in get(0).tokens:
                if state.kind.get(token.region) == 'stack':
                    state.status.setdefault(token.region, state.loc)
        elif tag in ('ptr_cast', 'addrspace_cast', 'bit_cast') and node.operands is not None:
            out = get(len(operands) - 1)
            raw = state.env.get(operand_ref(operands[-1]) or '')
            if (tag == 'ptr_cast' and raw is not None and isinstance(raw.constant, EmptySlicePointer) and not raw.tokens
                    and node.result_type is not None and many_pointer_type(node.result_type)):
                out = Value(poison=True, constant=EmptySlicePointer(node.result_type))
            if tag == 'bit_cast' and not pointer_type(operands[0]):
                integer = out
                out = Value()
                if (self.active and node.result_type in ('u64', 'usize') and type(integer.constant) is int
                        and 0 <= integer.constant < 2**64 and not integer.poison
                        and integer.initialization == 'definite' and not integer.tokens and not integer.fields):
                    source_type = self.source_type(operands[-1])
                    if source_type in ('usize', 'u64'):
                        out = Value(constant=integer.constant)
            array = array_pointer_type(node.result_type)
            if (tag == 'ptr_cast' and array is not None and out.array is None and not out.poison
                    and out.initialization == 'definite' and len(out.tokens) == 1
                    and self.source_type(operands[-1]) in ('[*]' + array[1], '[*]const ' + array[1])
                    and all(state.kind.get(token.region) in ('stack', 'heap', 'param') and not token.path for token in out.tokens)):
                out = dataclasses.replace(out, array=array)
            out = cast_array(out, node, array)
        elif tag == 'bit_cast':
            if pointer_type(operands[0]):
                out = get(len(operands) - 1)
        elif tag == 'array_to_slice' and node.operands is not None:
            base = get(len(operands) - 1)
            supported = (base.array is not None and base.array[2] == 'pointer' and len(base.tokens) == 1
                         and all((t.region.startswith('stack:') or state.kind.get(t.region) in ('heap', 'param')) and not t.path for t in base.tokens))
            length = base.array[0] if supported and base.array is not None else None
            out = dataclasses.replace(base, poison=base.poison or not supported,
                                      length='zero' if length == 0 else length if length is not None else 'unknown',
                                      array=(base.array[0], base.array[1], 'slice') if supported and base.array is not None else None)
        elif tag == 'slice_ptr' and node.operands is not None:
            base = get(len(operands) - 1)
            if (base.length == 'zero' and not base.tokens and not base.poison and base.initialization == 'definite'
                    and node.result_type is not None and node.result_type.startswith('[*]')):
                out = Value(poison=True, constant=EmptySlicePointer(node.result_type))
            elif base.length == 'zero' and not base.tokens:
                self.unknown('unknown-provenance')
                out = Value(poison=True)
            else:
                out = base
        elif node.operands is not None and (tag in ('cmp_vector', 'select', 'reduce', 'array_to_vector', 'splat')
                                            or tag == 'sub_wrap' and (node.result_type or '').startswith('@Vector(')):
            out = self.vector(state, node, operands)
            if out.poison:
                self.unknown('vector-operands')
        elif tag == 'errunion_payload_ptr_set' and node.operands is not None:
            base = get(0)
            body = self.dispatch.body(self.active[-1]) if self.active else None
            slot = body.source(node) if body else None
            field_count = node.payload_fields
            if (slot and slot.tag == 'ret_ptr' and field_count is not None and field_count <= REGION_LIMIT
                    and not base.poison and base.initialization == 'definite' and len(base.tokens) == 1
                    and all(use is node or (use.tag in ('ret_load', 'is_err_ptr', 'is_non_err_ptr') and index == 0)
                            for use, index in body.uses[slot.number])):
                token, = base.tokens
                if not token.path and not token.region.endswith(SUMMARY) and state.kind.get(token.region) == 'stack':
                    out = Value(frozenset({dataclasses.replace(token, path=(('payload', 0),))}))
                    undefined = Value(poison=True, initialization='partial')
                    self.memory_store(state, base, Value(exit_kind='success', poison=True))
                    self.memory_store(state, out, aggregate((undefined,) * field_count))
            if not out.tokens:
                self.unknown('error-union-payload-slot')
                out = Value(poison=True)
        elif tag in ('ptr_cast', 'addrspace_cast', 'wrap_optional', 'optional_payload', 'optional_payload_ptr', 'error_cast', 'array_to_slice', 'slice_ptr', 'errunion_payload_ptr_set', 'optional_payload_ptr_set', 'union_init', 'splat'):
            out = get(len(operands) - 1)
        elif tag.startswith('struct_field_ptr_index_'):
            out = self.field_address(state, node, get(1), int(tag.rsplit('_', 1)[1]), frame)
        elif tag == 'struct_field_ptr' and node.field_origin is not None:
            out = self.field_address(state, node, get(1), node.field_origin.index, frame)
        elif tag in ('struct_field_ptr', 'ptr_elem_ptr', 'slice_elem_ptr'):
            if self.strict and node.number in state.env:
                self.unknown('loop-borrow-reuse')
            base = get(1)
            index = operands[2] if len(operands) > 2 else '?'
            if isinstance(index, Operand):
                index_value = self.value(state, index)
                index = (index_value.constant if type(index_value.constant) is int and not index_value.poison
                         and index_value.initialization == 'definite' else '?')
            elif index == '@.zero_usize':
                index = 0
            elif index == '@.one_usize':
                index = 1
            elif index.isdecimal():
                index = int(index)
            else:
                constant = re.fullmatch(r'<\w+, (\d+)>', index)
                index = int(constant[1]) if constant else '?'
            field = 'field' if tag == 'struct_field_ptr' else 'elem'
            array_slice = tag == 'slice_elem_ptr' and base.array is not None and base.array[2] == 'slice'
            array_pointer = tag == 'ptr_elem_ptr' and base.array is not None and base.array[2] == 'pointer'
            if array_slice or array_pointer:
                length = base.array[0] if base.array is not None else None
                valid = (type(length) is int and type(index) is int and 0 <= index < length
                         and len(base.tokens) == 1 and all(t.region.startswith('stack:') and not t.path for t in base.tokens))
                if not valid:
                    self.unknown('array-slice-bounds')
                field = 'field'
                base = dataclasses.replace(base, poison=base.poison or not valid)
            out = Value(frozenset(Token(t.region, t.path + ((field, index),), state.loc, frame + ':' + node.number) for t in base.tokens), poison=base.poison)
            if (isinstance(base.constant, WordRange) and type(index) is int and 0 <= index < base.constant.length
                    and node.result_type in ('*u16', '*const u16')):
                out.constant = dataclasses.replace(base.constant, start=base.constant.start + index, length=1)
            if tag == 'slice_elem_ptr' and node.operands is not None and base.length == 'zero' and not base.tokens:
                self.unknown('unknown-provenance')
                out.poison = True
        elif tag == 'aggregate_init':
            if node.operands is not None:
                out = aggregate(tuple(self.value(state, item) for item in operands[1:]))
            elif len(operands) != 2 or not isinstance(operands[1], str) or not operands[1].startswith('[') or not operands[1].endswith(']'):
                self.unknown('aggregate-operands')
                out.poison = True
            else:
                raw = operands[1][1:-1]
                values = tuple(self.value(state, item) for item in parts(raw)) if raw else ()
                out = union(values)
                out.fields = values
        elif tag in ('agg_field_val', 'struct_field_val'):
            base = get(0)
            field = operands[-1]
            if isinstance(field, Operand):
                index = field.value if field.kind == 'constant' and type(field.value) is int else -1
            else:
                digits = re.findall(r'\d+', field)
                index = int(digits[-1]) if digits else -1
            if isinstance(base.constant, ActiveUnionField):
                active = base.constant
                member = node.union_member
                same_field = index == active.field.index and member == active.number
                grouped = member is not None and active.capture == (frame, operand_ref(operands[0]), node.number)
                if (not base.poison and node.result_type == active.field.payload_type and (same_field or grouped)
                        and self.source_type(operands[0]) == active.union_type and active.field.index < len(base.fields)):
                    out = base.fields[active.field.index]
                else:
                    self.unknown('union-payload')
                    out = Value(poison=True)
            else:
                out = base.fields[index] if 0 <= index < len(base.fields) else Value(poison=base.poison)
            if base.initialization == 'partial':
                out = dataclasses.replace(out, initialization='partial', poison=True, constant=None)
            if not base.fields:
                self.unknown('aggregate-field')
        elif tag in ('call', 'call_never_tail', 'call_always_tail', 'call_never_inline'):
            if node.operands is not None:
                callee = node.operands[0] if node.operands else None
                name = callee.value if callee and callee.kind == 'function' and isinstance(callee.value, str) else None
                if callee and callee.kind == 'ref':
                    target = self.value(state, callee)
                    bound = self.interface_call(node)
                    args = [self.value(state, operand) for operand in node.operands[1:]] if bound is not None else []
                    if bound is not None and (isinstance(target.constant, InterfaceSlot)
                                              or (not isinstance(target.constant, FunctionPointer) and args
                                                  and self.parameter_context(state, args[0]))):
                        interface, field = bound
                        table = target.constant.table if isinstance(target.constant, InterfaceSlot) else None
                        outcomes = self.interface_effect(state, node, interface, field, table, args, frame)
                        for outcome, result in outcomes:
                            outcome.env[node.number] = result
                        return [outcome for outcome, _ in outcomes]
                    if (isinstance(target.constant, FunctionPointer) and not target.poison
                            and target.initialization == 'definite' and self.source_type(callee) == target.constant.pointer_type):
                        name = target.constant.target
                args = [self.value(state, operand) for operand in node.operands[1:]]
            else:
                name = None
                end = text.rfind("')>, [")
                if end >= 0:
                    starts = [match.end() for match in re.finditer(r"\(function '", text[:end])]
                    candidates = [text[start:end] for start in starts if text[start:end] in self.functions]
                    if len(candidates) == 1:
                        name = candidates[0]
                    elif not candidates and starts:
                        name = text[starts[0]:end]
                if name is None and re.search(r'<\*const fn ', text):
                    match = re.search(r'&([\w.]+)>', text)
                    name = match[1] if match else None
                if len(operands) != 2 or not isinstance(operands[1], str) or not operands[1].startswith('[') or not operands[1].endswith(']'):
                    self.unknown('call-operands')
                    args = [Value(poison=True)]
                else:
                    raw = operands[1][1:-1]
                    args = [self.value(state, part) for part in parts(raw)] if raw else []
            return self.call_outputs(state, node, args, name, frame)
        elif tag in ('try', 'try_cold', 'try_ptr'):
            value = get(0)
            outputs = []
            if value.exit_kind != 'success':
                if value.exit_kind in ('normal', 'unknown'):
                    self.unknown('error-refinement')
                if node.arms:
                    outputs.extend(self.walk([clone_state(state)], node.arms[0], frame, baseline))
            if value.exit_kind != 'error':
                state.env[node.number] = dataclasses.replace(value, exit_kind='normal')
                outputs.append(state)
            if self.param_recorder is not None:
                if len(outputs) != 1 or value.exit_kind != 'success':
                    self.param_recorder.disqualified = True
                elif node.operands and node.operands[0].kind == 'ref':
                    tsym = self.param_recorder.sym_env.get((frame, node.operands[0].value))
                    if tsym is not None:
                        self.param_recorder.sym_env[(frame, node.number)] = tsym
            return outputs
        elif tag in ('block', 'dbg_inline_block'):
            return [state]
        elif tag in ('cond_br', 'switch_br', 'switch_dispatch'):
            if not node.arms:
                self.unknown('unsupported:' + tag)
                return [state]
            targets = list(self.branch_states(state, node, operands[0] if operands else None, frame))
            if self.param_recorder is not None:
                if len(targets) != 1:
                    self.param_recorder.disqualified = True
                elif operands and operands[0].kind == 'ref':
                    sym = self.param_recorder.sym_env.get((frame, operands[0].value))
                    if _is_expr(sym):
                        cval = self.value(state, operands[0])
                        if type(cval.constant) in (int, bool):
                            self.param_recorder.record_guard(sym, cval.constant)
                        else:
                            self.param_recorder.disqualified = True
            branches = []
            for index, seed in targets:
                for output in self.walk([seed], node.arms[index], frame, baseline):
                    if not output.flow:
                        output.env[node.number] = Value()
                    branches.append(output)
            return self.join(branches, 'branch:' + frame + ':' + node.number)
        elif tag == 'loop_switch_br' and node.operands is not None:
            self.unknown('unsupported:loop_switch_br')
            return [state]
        elif tag in ('loop', 'loop_switch_br'):
            if not node.arms:
                return [state]
            limit = counted_iterations(node, state)
            shape = self.teardown(state, node.arms[0]) if limit is None else None
            if shape:
                sequence = state.env.get(shape[1], Value(poison=True))
                if sequence.length == 'zero':
                    return [clone_state(state)]
                head = [clone_state(state)]
                produced = []
                self.iterations += 1
                for head_state in head:
                    body_state = clone_state(head_state)
                    body_state.flow = ''
                    self.teardown_depth += 1
                    try:
                        produced.extend(self.walk([body_state], node.arms[0], frame, baseline))
                    finally:
                        self.teardown_depth -= 1
                backedges = []
                exits = []
                for output in produced:
                    if output.flow == 'repeat':
                        output.flow = ''
                        backedges.append(output)
                    else:
                        if output.flow == 'br:' + node.number:
                            output.flow = ''
                        exits.append(output)
                widen_loop(head + backedges)
                return self.join(head + exits + backedges, 'loop:' + frame + ':' + node.number)
            head = [clone_state(state)]
            previous = None
            exits = []
            site = 'loop:' + frame + ':' + node.number
            update = self.indexed_update(node) if limit is not None else None
            saved_param_recorder = None
            if update is not None and len(head) == 1:
                if self.param_recorder is not None:
                    rec = self.param_recorder
                    bounds = self.range_loop_bounds(head[0], node, update)
                    if bounds is not None and not rec.disqualified:
                        counter_cell, start_val, bound_val, _ = bounds
                        load_node = node.arms[0][0]
                        start_expr = rec.sym_mem.get(counter_cell)
                        if not _is_expr(start_expr):
                            start_expr = SymConst(start_val)
                        bound_expr = (rec.sym_env.get((frame, update.bound.value))
                                      if update.bound.kind == 'ref' and isinstance(update.bound.value, str) else None)
                        if not _is_expr(bound_expr):
                            bound_expr = SymConst(bound_val)
                        body_rec = ParametricRecorder(rec.root_frame, rec.entry_regions, [], region_map=rec.region_map)
                        body_rec.sym_env = dict(rec.sym_env)
                        body_rec.sym_mem = dict(rec.sym_mem)
                        body_rec.sym_mem[counter_cell] = SymIter()
                        body_rec.sym_env[(frame, load_node.number)] = SymIter()
                        probe = clone_state(head[0])
                        probe.env[load_node.number] = Value(constant=start_val)
                        bv, bu, br = len(self.violations), len(self.unproven), len(self.requirements)
                        self.param_recorder = body_rec
                        try:
                            iter_out = self.walk([probe], list(update.effects), frame, baseline)
                        finally:
                            self.param_recorder = None
                        if (not body_rec.disqualified and len(iter_out) == 1
                                and len(self.violations) == bv and len(self.unproven) == bu
                                and len(self.requirements) == br):
                            body_rec.flush_checks()
                            if body_rec.steps:
                                rec.flush_checks()
                                rec.steps.append(SymRangeLoop(start_expr, bound_expr, tuple(body_rec.steps)))
                                rec.invalidate_entry_mem()
                                rec.sym_mem[counter_cell] = bound_expr
                            else:
                                rec.disqualified = True
                        else:
                            rec.disqualified = True
                        saved_param_recorder = rec
                if not self.try_apply_range_summary(head[0], node, update, frame):
                    if saved_param_recorder is not None:
                        self.param_recorder = saved_param_recorder
                    return []
            try:
                for iteration in range(32 if limit is None else min(limit, self.visit_budget + 1)):
                    produced = []
                    self.iterations += 1
                    for head_state in head:
                        body_state = clone_state(head_state)
                        body_state.flow = ''
                        if update is None:
                            produced.extend(self.walk([body_state], node.arms[0], frame, baseline))
                        elif len(head) == 1:
                            produced.extend(self.record_indexed_step(head_state, body_state, node, update, frame, baseline))
                        else:
                            produced.extend(self.apply_indexed_update(body_state, node, update, frame, baseline))
                    backedges = []
                    for output in produced:
                        if output.flow == 'repeat':
                            output.flow = ''
                            backedges.append(output)
                        else:
                            if output.flow == 'br:' + node.number:
                                output.flow = ''
                            if limit is None:
                                self.normalize(output, keep_heap=iteration <= 1 and len(produced) == 1 and not exits)
                            exits.append(output)
                    exits = self.join(exits, site + ':exit')
                    if not backedges:
                        break
                    if limit is not None:
                        if self.exit_stack and len(self.exit_stack[-1]) > max(32, 4 * self.alternatives):
                            self.bound_returns(frame)
                        head = self.select(backedges, site)
                        continue
                    if iteration == 0 and len(produced) == len(backedges) == 1:
                        head = backedges
                        continue
                    widen_loop(head + backedges)
                    self.normalize_alternatives(backedges)
                    head = self.select(backedges, site)
                    signature = (frozenset(state_signature(candidate) for candidate in head),
                                 frozenset(state_signature(candidate) for candidate in exits))
                    if signature == previous:
                        break
                    previous = signature
                else:
                    self.unknown('budget:loop')
            finally:
                if saved_param_recorder is not None:
                    self.param_recorder = saved_param_recorder
            return exits
        elif tag == 'br':
            target = branch_target(node)
            state.flow = 'br:' + target if target else 'br:?'
            state.result = get(1)
            if self.param_recorder is not None and target:
                op = node.operands[1] if node.operands and len(node.operands) >= 2 else None
                bsym = self.param_recorder.sym_env.get((frame, op.value)) if op is not None and op.kind == 'ref' else None
                if bsym is not None:
                    self.param_recorder.sym_env[(frame, target)] = bsym
                else:
                    self.param_recorder.sym_env.pop((frame, target), None)
            return [state]
        elif tag == 'repeat':
            state.flow = 'repeat'
            return [state]
        elif tag in ('ret', 'ret_safe', 'ret_load'):
            state.result = self.memory_load(state, get(0)) if tag == 'ret_load' else get(0)
            if self.param_recorder is not None:
                if tag == 'ret_load' and operands:
                    raddr = get(0)
                    if len(raddr.tokens) == 1:
                        rtok, = raddr.tokens
                        rsym = self.param_recorder.sym_mem.get((rtok.region, rtok.path))
                        if rsym is None and state.result.fields:
                            for prefix in (rtok.path, rtok.path + (('payload', 0),)):
                                rfields = tuple(self.param_recorder.sym_mem.get((rtok.region, prefix + (('field', i),)))
                                                for i in range(len(state.result.fields)))
                                if any(f is not None for f in rfields):
                                    rsym = SymAgg(rfields)
                                    break
                        self.param_recorder.return_sym = rsym
                    else:
                        self.param_recorder.return_sym = None
                elif operands and operands[0].kind == 'ref':
                    self.param_recorder.return_sym = self.param_recorder.sym_env.get((frame, operands[0].value))
                else:
                    self.param_recorder.return_sym = None
            for marker, slot in state.arena_slots.items():
                if slot is not None and (any(token.region == slot[0] for token in state.result.tokens)
                                         or contains_arena(state.result, marker)):
                    state.ambiguous_arenas.add(marker)
            if state.result.poison and not self.conditional_pointer_return(state, node):
                self.unknown('unknown-provenance')
            for token in state.result.tokens:
                if token.region.startswith('stack:' + frame + ':'):
                    self.violation(state, 'R3', token.borrow, state.loc, state.loc)
            for (region, _), value in state.memory.items():
                if region.startswith(('global:', 'param:')) or outlives_frame(state, region, frame):
                    for token in value.tokens:
                        if token.region.startswith('stack:' + frame + ':'):
                            self.violation(state, 'R3', token.borrow, state.loc, state.loc)
            state.flow = 'return'
            self.exit_stack[-1].append((clone_state(state), state.result))
            return []
        elif tag in ('unreach', 'trap'):
            if self.inference is not None and state.trace is not None:
                self.inference.dead_end(state)
            return []
        elif tag in ('memset', 'memset_safe', 'memcpy', 'memmove'):
            zero_length = len(operands) >= 3 and (
                operands[2] in ('@.zero_usize', '0')
                or (isinstance(operands[2], Operand) and operands[2].kind == 'constant' and operands[2].value == 0)
            )
            destination = get(0)
            if (node.operands is not None and len(node.operands) == 2 and destination.length == 'zero'
                    and not destination.poison and destination.initialization == 'definite'):
                zero_length = True
            source_bytes = None
            destination_span = None
            if node.operands is not None and not zero_length:
                destination_span = live_byte_span(state, destination)
                if tag in ('memcpy', 'memmove') and destination_span is not None:
                    source = get(1)
                    available = 0 if source.length == 'zero' else source.length
                    if available == 'unknown' or (type(available) is int and available >= destination_span[2]):
                        source_bytes = known_bytes(state, dataclasses.replace(source, length=destination_span[2]))
                forget_written_bytes(state, destination, destination_span)
            if not zero_length and state.arena_slots:
                touched = [destination] if tag in ('memset', 'memset_safe') else [destination, get(1)]
                regions = {slot[0] for slot in state.arena_slots.values() if slot is not None}
                if any(value.poison or not value.tokens or any(token.region in regions for token in value.tokens) for value in touched):
                    state.ambiguous_arenas.update(state.arena_slots)
            if not zero_length and not destination.tokens:
                self.unknown('unknown-provenance')
            if not zero_length:
                update = self.word_write(state, destination, get(1)) if (node.operands is not None
                    and tag in ('memset', 'memset_safe') and len(operands) > 1 and self.source_type(operands[1]) == 'u16') else None
                self.invalidate_raw_storage(state, destination)
                self.use(state, destination, write=True)
                if update:
                    region, field, words = update
                    view = destination.constant
                    assert isinstance(view, WordRange)
                    for index in range(view.start, view.start + view.length):
                        cell = field + (('elem', index),)
                        if (region, cell) in state.memory:
                            write_cell(state.memory, region, cell, Value())
                    state.word_contents[region] = field, words
            if tag in ('memset', 'memset_safe') and not zero_length:
                for token in destination.tokens:
                    if token.region in state.byte_regions:
                        write_cell(state.memory, token.region, token.path, Value())
                        write_cell(state.memory, token.region, token.path + (('elem', '?'),), Value())
            if tag not in ('memset', 'memset_safe') and not zero_length:
                source = get(1)
                if not source.tokens:
                    self.unknown('unknown-provenance')
                self.use(state, source)
                content = copied_content(state, source)
                pending = [content]
                while pending:
                    part = pending.pop()
                    if isinstance(part.constant, (ActiveUnionField, UnionPayload)):
                        self.unknown('union-storage-copy')
                        content = Value(content.tokens, poison=True)
                        break
                    if isinstance(part.constant, ObservedByteCount) or isinstance(part.length, ObservedByteCount):
                        self.unknown('byte-count-storage-copy')
                        content = Value(content.tokens, poison=True)
                        break
                    pending.extend(part.fields)
                if ((content.poison or content.initialization == 'partial')
                        and not all(token.region in state.byte_regions for token in destination.tokens)):
                    self.unknown('memory-copy')
                covered = (destination.length + POINTER_BYTES - 1) // POINTER_BYTES if isinstance(destination.length, int) else None
                if not self.copy_array_fields(state, node, destination, source):
                    for token in destination.tokens:
                        copy_into(state.memory, token, content, covered)
                if destination_span is not None and source_bytes is not None:
                    region, start, _ = destination_span
                    if state.kind[region] == 'heap':
                        state.byte_contents[(region, start)] = source_bytes
        elif tag == 'slice':
            out = get(1)
            size = get(2)
            length = size.constant if not size.poison and size.initialization == 'definite' else None
            if type(length) is int and length >= 0:
                length = 'zero' if length == 0 else length
            elif (node.operands is not None and len(node.operands) == 2 and (count := self.symbolic_count(state, size)) is not None
                    and self.source_type(node.operands[1]) == 'usize'):
                length = count
            else:
                length = 'unknown' if node.operands is not None else out.length
            view = out.constant
            if (not isinstance(view, WordRange) or type(size.constant) is not int or size.poison
                    or size.initialization != 'definite' or not 0 <= size.constant <= view.length
                    or node.result_type not in ('[]u16', '[]const u16')):
                view = None
            else:
                view = dataclasses.replace(view, length=size.constant)
            address = out.constant if isinstance(out.constant, IntegerAddress) and not out.tokens and not out.poison else None
            out = Value(out.tokens, poison=out.poison, length=length, constant=view)
            if address is not None:
                out = Value(length='zero') if length == 'zero' else Value(poison=True)
            if (length == 'zero' and out.poison and node.result_type is not None and many_pointer_type('[*]' + node.result_type[2:])
                    and node.result_type.startswith('[]')
                    and node.operands and len(node.operands) == 2 and self.source_type(node.operands[1]) == 'usize'
                    and not size.tokens and not size.fields):
                pointer = self.empty_slice_pointer(state, node)
                if pointer and pointer.pointer_type == '[*]' + node.result_type[2:]:
                    out = Value(length='zero')
            if byte_type(operands[0]):
                for token in out.tokens:
                    state.byte_regions.add(token.region)
        elif tag in ('ptr_add', 'ptr_sub'):
            base = get(1)
            out = Value(frozenset(element(t) for t in base.tokens), poison=base.poison)
            offset = get(2) if node.operands is not None and len(node.operands) == 2 else Value(poison=True)
            if (base.tokens and not base.poison and base.initialization == 'definite' and type(offset.constant) is int
                    and offset.constant == 0 and not offset.poison and offset.initialization == 'definite'
                    and not offset.tokens and not offset.fields):
                out = dataclasses.replace(base, length='unknown', array=None)
            if isinstance(base.constant, IntegerAddress) and not base.tokens:
                zero = (type(offset.constant) is int and offset.constant == 0 and not offset.poison
                        and offset.initialization == 'definite' and not offset.tokens and not offset.fields)
                out = base if zero and not base.poison else Value(poison=True)
            if tag == 'ptr_add' and base.poison and node.operands and len(node.operands) == 2:
                index = get(2)
                if (type(index.constant) is int and index.constant == 0 and not index.poison
                        and index.initialization == 'definite' and not index.tokens and not index.fields
                        and self.source_type(node.operands[1]) == 'usize'):
                    pointer = self.empty_slice_pointer(state, node)
                    if pointer and pointer.pointer_type == node.result_type:
                        out = Value(poison=True, constant=pointer)
            if tag == 'ptr_add' and isinstance(base.constant, WordRange) and node.result_type in ('[*]u16', '[*]const u16'):
                index = get(2)
                view = base.constant
                if (type(index.constant) is int and not index.poison and index.initialization == 'definite'
                        and 0 <= index.constant <= view.length):
                    out.constant = dataclasses.replace(view, start=view.start + index.constant, length=view.length - index.constant)
            if (tag == 'ptr_add' and node.operands is not None and node.result_type in ('[*]u8', '[*]const u8')
                    and len(base.tokens) == 1):
                index = get(2)
                token = next(iter(base.tokens))
                start = byte_offset(token)
                if (start is not None and not index.poison and index.initialization == 'definite'
                        and type(index.constant) is int and index.constant >= 0):
                    offset = start + index.constant
                    path = (('elem', offset),) if offset else ()
                    out = dataclasses.replace(base, tokens=frozenset({dataclasses.replace(token, path=path)}),
                                              length='unknown', array=None)
        elif tag in ('ptr_slice_ptr_ptr', 'ptr_slice_len_ptr'):
            base = get(1)
            step = ('slice', 'ptr' if tag == 'ptr_slice_ptr_ptr' else 'len')
            out = Value(frozenset(Token(t.region, t.path + (step,), t.borrow, t.identity) for t in base.tokens), poison=base.poison)
        elif tag in ('ptr_elem_val', 'slice_elem_val', 'atomic_load'):
            base = get(0)
            tracked_elements = (tag == 'slice_elem_val' and node.operands is not None and base.tokens
                                and any(r == t.region and p and p[0][0] == 'elem' and p[0][1] != '?'
                                        and (v.fields or v.tokens)
                                        for t in base.tokens for (r, p), v in state.memory.items()))
            if tracked_elements:
                index = get(1) if len(operands) > 1 else Value(poison=True)
                token = next(iter(base.tokens)) if len(base.tokens) == 1 else None
                valid = (token is not None and not token.path and not token.region.endswith(SUMMARY)
                         and state.kind.get(token.region) == 'heap' and state.extent.get(token.region) == 'many'
                         and type(state.allocation_lengths.get(token.region)) is int
                         and token.region not in state.status and token.region not in state.uncertain
                         and not base.poison and base.initialization == 'definite'
                         and type(base.length) is int and type(index.constant) is int
                         and not index.poison and index.initialization == 'definite'
                         and 0 <= index.constant < base.length
                         and base.length <= state.allocation_lengths[token.region]
                         and (token.region, (('elem', index.constant),)) in state.memory
                         and not any(region == token.region and any(step == ('elem', '?') for step in path)
                                     and not empty(val)
                                     for (region, path), val in state.memory.items()))
                if not valid:
                    self.unknown('slice-element-bounds')
                    out = Value(poison=True)
                else:
                    pointer = Value(frozenset({Token(token.region, (('elem', index.constant),), token.borrow, token.identity)}))
                    out = self.memory_load(state, pointer, node.result_type)
            elif tag == 'slice_elem_val' and node.operands is not None and base.length == 'zero' and not base.tokens:
                self.unknown('unknown-provenance')
                out = Value(poison=True)
            elif tag != 'atomic_load' and base.length == 'zero':
                out = Value()
            else:
                pointer = base if tag == 'atomic_load' else Value(frozenset(element(t) for t in base.tokens), poison=base.poison)
                out = self.memory_load(state, pointer, node.result_type)
        elif tag in ('array_elem_val', 'legalize_vec_elem_val'):
            base = get(0)
            out = union(base.fields) if base.fields else Value(base.tokens, poison=base.poison)
        elif tag in ('legalize_vec_store_elem', 'atomic_store_unordered', 'atomic_store_monotonic', 'atomic_store_release', 'atomic_store_seq_cst'):
            pointer = get(0)
            if tag == 'legalize_vec_store_elem':
                pointer = Value(frozenset(element(t) for t in pointer.tokens), poison=pointer.poison)
            self.memory_store(state, pointer, get(2 if tag == 'legalize_vec_store_elem' else 1))
        elif tag in ('is_err_ptr', 'is_non_err_ptr') and node.operands is not None:
            pointer = get(0)
            wrapped = self.memory_load(state, pointer)
            if (not pointer.poison and pointer.initialization == 'definite' and not wrapped.poison
                    and wrapped.initialization == 'definite' and wrapped.exit_kind in ('success', 'error')):
                out = Value(constant=(wrapped.exit_kind == 'error') == (tag == 'is_err_ptr'))
        elif tag == 'set_union_tag':
            pointer = get(0)
            field = node.union_field
            stored = Value(poison=True)
            if (field and field.index < REGION_LIMIT and len(pointer.tokens) == 1 and not pointer.poison
                    and pointer.initialization == 'definite' and node.operands and node.operands[1].kind == 'constant'):
                token, = pointer.tokens
                literal = node.operands[1]
                pointer_type_name = self.source_type(node.operands[0]) or ''
                if (state.kind.get(token.region) == 'stack' and token.region not in state.status
                        and token.region not in state.uncertain and not token.region.endswith(SUMMARY)
                        and all(kind in ('field', 'payload') and type(index) is int for kind, index in token.path)
                        and pointer_type_name.startswith('*') and type(literal.value) is int and literal.type_name):
                    active = ActiveUnionField(pointer_type_name[1:], literal.value, literal.type_name, field)
                    fields = (Value(poison=True),) * (field.index + 1)
                    stored = Value(fields=fields, constant=active, poison=field.payload_type != 'void')
            if stored.constant is None:
                self.unknown('unsupported:set_union_tag')
            self.memory_store(state, pointer, stored)
        elif tag == 'get_union_tag' and isinstance((base := get(0)).constant, (ActiveUnionField, UnionPayload)):
            active = base.constant
            if (active.tag_type == node.result_type and self.source_type(operands[0]) == active.union_type
                    and base.initialization == 'definite' and not base.poison):
                number = active.number if isinstance(active, ActiveUnionField) else None
                out = Value(constant=NamedUnionTag(active.tag_type, number))
            else:
                self.unknown('union-discriminant')
                out = Value(poison=True)
        elif tag == 'is_named_enum_value' and node.operands and len(node.operands) == 1 and self.active:
            source = self.dispatch.body(self.active[-1]).source(node)
            if source and source.tag == 'get_union_tag' and node.result_type == 'bool':
                value = state.env.get(source.number)
                if (value and isinstance(value.constant, NamedUnionTag) and value.constant.tag_type == source.result_type
                        and not value.poison and value.initialization == 'definite' and not value.tokens and not value.fields):
                    out = Value(constant=True)
        elif tag in ('is_non_err_ptr', 'is_err_ptr', 'is_non_null_ptr', 'is_null_ptr', 'unwrap_errunion_err_ptr'):
            self.use(state, get(0))
        elif tag == 'int_from_ptr':
            pointer = get(0)
            if (isinstance(pointer.constant, AddressAlignment) and pointer.tokens and not pointer.poison
                    and pointer.initialization == 'definite' and all(not token.path for token in pointer.tokens)):
                out = Value(constant=pointer.constant)
        elif tag == 'field_parent_ptr' and node.field_origin is not None:
            field = get(0)
            witness = field.constant
            if (isinstance(witness, ProjectedField) and witness.origin == node.field_origin and len(field.tokens) == 1
                    and not field.poison and field.initialization == 'definite'):
                token, = field.tokens
                if (token.path[-1:] == (('field', witness.origin.index),) and not token.region.endswith(SUMMARY)
                        and token not in state.suspended):
                    if self.range_recorder is not None:
                        self.range_recorder.record_field_parent(token)
                    if self.param_recorder is not None:
                        self.param_recorder.record_field_parent(token)
                    out = Value(frozenset({Token(token.region, token.path[:-1], witness.parent_borrow, witness.parent_identity)}))
            if not out.tokens:
                self.unknown('field-parent-provenance')
                out.poison = True
        elif tag in ('ptr_from_int', 'assembly', 'field_parent_ptr', 'atomic_rmw', 'cmpxchg_strong', 'cmpxchg_weak'):
            self.unknown('unsupported:' + tag)
            out.poison = True
        elif tag in ('add_with_overflow', 'sub_with_overflow', 'mul_with_overflow', 'shl_with_overflow'):
            out.fields = (Value(), Value())
            shape = re.fullmatch(r'struct \{ ([ui](?:size|[0-9]{1,5})), u1 \}', node.result_type or '')
            bounds = integer_bounds(shape[1]) if shape and tag != 'shl_with_overflow' else None
            values = [get(0), get(1)]
            if (bounds is not None and len(operands) == 2 and all(self.source_type(op) == shape[1] for op in operands)
                    and all(type(v.constant) is int and v.initialization == 'definite' and not v.poison
                            and not v.tokens and not v.fields and bounds[0] <= v.constant <= bounds[1] for v in values)):
                arithmetic = {'add_with_overflow': operator.add, 'sub_with_overflow': operator.sub,
                              'mul_with_overflow': operator.mul}[tag]
                exact = arithmetic(values[0].constant, values[1].constant)
                out = aggregate((Value(constant=wrap_integer(exact, bounds)),
                                 Value(constant=int(not bounds[0] <= exact <= bounds[1]))))
            elif shape and len(operands) == 2 and tag != 'shl_with_overflow':
                count = self.neutral_count(state, tag.removesuffix('_with_overflow'), operands, values, shape[1])
                if count is not None:
                    out = aggregate((Value(constant=count), Value(constant=0)))
        elif tag == 'slice_len':
            value = get(len(operands) - 1)
            if value.poison:
                self.unknown('unknown-provenance')
            length = 0 if value.length == 'zero' else value.length
            out = Value(constant=length if (type(length) is int or isinstance(length, ObservedByteCount)) and not value.poison and value.initialization == 'definite' else None)
        elif (node.operands is not None and node.result_type
              and (tag in ('clz', 'ctz') or tag in ('shl', 'shr', 'div_trunc', 'mul_safe', 'add_safe', 'sub_safe')
                   and node.result_type.startswith('u'))):
            widths = [unsigned_width(self.source_type(operand)) for operand in operands]
            width = widths[0] if widths else 0
            if tag in ('clz', 'ctz'):
                typed = len(widths) == 1 and node.result_type == f'u{width.bit_length()}'
            else:
                typed = (len(widths) == 2 and width == unsigned_width(node.result_type)
                         and (widths[1] > 0 if tag in ('shl', 'shr') else widths[1] == width))
            if width and typed:
                values = [self.value(state, operand) for operand in operands]
                limit = 1 << width
                if all(type(v.constant) is int and v.initialization == 'definite' and not v.poison
                       and not v.tokens and not v.fields and 0 <= v.constant < (1 << bits)
                       for v, bits in zip(values, widths)):
                    left = values[0].constant
                    assert type(left) is int
                    if tag == 'clz':
                        out = Value(constant=width - left.bit_length())
                    elif tag == 'ctz':
                        out = Value(constant=(left & -left).bit_length() - 1 if left else width)
                    else:
                        right = values[1].constant
                        if tag == 'shl' and right < width:
                            out = Value(constant=(left << right) % limit)
                        elif tag == 'shr' and right < width:
                            out = Value(constant=left >> right)
                        elif tag == 'div_trunc' and right:
                            out = Value(constant=left // right)
                        elif tag == 'mul_safe' and left * right < limit:
                            out = Value(constant=left * right)
                        elif tag == 'add_safe' and left + right < limit:
                            out = Value(constant=left + right)
                        elif tag == 'sub_safe' and left >= right:
                            out = Value(constant=left - right)
        elif tag in SCALAR_TAGS:
            out = self.scalar(state, tag, operands, node.result_type)
            if tag in ('cmp_gte', 'bit_or'):
                out = self.copy_alias_check(state, node, out, frame)
        else:
            self.unknown('unsupported:' + tag)
            out.poison = True
        if isinstance(out.constant, NamedCallbackSlot) and not tag.startswith('struct_field_ptr'):
            out = dataclasses.replace(out, constant=None)
        if isinstance(out.constant, InterfaceSlot) and not tag.startswith('struct_field_ptr') and tag != 'load':
            out = dataclasses.replace(out, constant=None)
        if (isinstance(out.constant, AddressAlignment)
                and tag not in ('alloc', 'int_from_ptr', 'ptr_cast', 'load', 'struct_field_val', 'agg_field_val',
                                'wrap_optional', 'optional_payload', 'wrap_errunion_payload', 'unwrap_errunion_payload')):
            out = dataclasses.replace(out, constant=None)
        if (isinstance(out.constant, WordRange) and not tag.startswith('struct_field_ptr')
                and tag not in ('load', 'ptr_cast', 'ptr_add', 'ptr_elem_ptr', 'slice_elem_ptr', 'slice')):
            out = dataclasses.replace(out, constant=None)
        if (isinstance(out.constant, ProjectedField) and not tag.startswith('struct_field_ptr')
                and tag not in ('load', 'ptr_cast', 'wrap_optional', 'optional_payload', 'wrap_errunion_payload',
                                'unwrap_errunion_payload', 'struct_field_val', 'agg_field_val')):
            out = dataclasses.replace(out, constant=None)
        if self.param_recorder is not None and node.operands is not None:
            param_record_instruction(self.param_recorder, self, state, node, node.operands, out, frame, WordRange)
        self.bind_result(state, node.number, out)
        return [state]

    def call_outputs(self, state: State, node: Instruction, args: list[Value], name: str | None, frame: str) -> list[State]:
        if self.inference is not None and state.trace is not None:
            outcomes = self.inference.observe_call(lambda: self.call(state, node, args, name, frame))
        else:
            outcomes = self.call(state, node, args, name, frame)
        if ' noreturn,' in node.text or node.result_type == 'noreturn':
            if self.inference is not None:
                for outcome, _ in outcomes:
                    if outcome.trace is not None:
                        self.inference.dead_end(outcome)
            return []
        if self.param_recorder is not None:
            if len(outcomes) == 1 and self.param_recorder.return_sym is not None:
                self.param_recorder.sym_env[(frame, node.number)] = self.param_recorder.return_sym
            self.param_recorder.return_sym = None
        for outcome, result in outcomes:
            outcome.env[node.number] = result
        return [outcome for outcome, _ in outcomes]

    def field_address(self, state: State, node: Instruction, base: Value, field: int, frame: str) -> Value:
        if self.strict and node.number in state.env:
            self.unknown('loop-borrow-reuse')
        projected = project_field(base, field, state.loc, frame + ':' + node.number, node.field_origin)
        table = base.constant
        if (isinstance(table, FunctionTable) and table.declaration and 0 <= field < len(table.fields)
                and node.operands and self.source_type(node.operands[0]) == table.pointer_type
                and node.result_type == '*const ' + table.fields[field].pointer_type
                and not base.poison and base.initialization == 'definite' and len(base.tokens) == 1):
            token, = base.tokens
            if not token.path and token.region == 'global:decl:' + table.declaration:
                projected.constant = NamedCallbackSlot(table.declaration, field, table.fields[field])
        bound = (self.interface_field(node) if isinstance(table, FunctionTable) and 0 <= field < len(table.fields)
                 and not base.poison and base.initialization == 'definite' else None)
        if bound is not None and isinstance(table, FunctionTable) and self.declared_implementation(bound[0], table) is not None:
            projected.constant = InterfaceSlot(table, field)
        array = array_pointer_type(node.result_type)
        if (array and array[1] == 'u16' and array[0] <= 64 and self.active
                and not base.poison and base.initialization == 'definite' and len(base.tokens) == 1):
            parent, = base.tokens
            if (not parent.path and not parent.region.endswith(SUMMARY) and state.kind.get(parent.region) in ('stack', 'heap')
                    and (projected.constant is None or isinstance(projected.constant, ProjectedField))):
                token, = projected.tokens
                projected.constant = WordRange(token.path, array[0], 0, array[0])
        return projected

    def bind_result(self, state: State, number: str, out: Value) -> None:
        if len(state.kind) > REGION_LIMIT:
            collect_unreachable_stack(state, out)
            if len(state.kind) > REGION_LIMIT:
                self.unknown('budget:regions')
        state.env[number] = self.bound_tokens(out)

    def bound_tokens(self, value: Value) -> Value:
        if len(value.tokens) > 64 or any(len(token.path) > 64 for token in value.tokens):
            self.unknown('budget:tokens')
            return Value(poison=True)
        return value

    def bound_returns(self, frame: str):
        by_exit = {}
        for state, value in self.exit_stack[-1]:
            discard_frame(state.memory, frame)
            state.env.clear()
            state.assumptions.clear()
            by_exit.setdefault(value.exit_kind, []).append(state)
        self.exit_stack[-1] = [(state, state.result) for kind, states in by_exit.items()
                               for state in self.select(states, kind + '-return:' + self.active[-1])]

    def select(self, states: list[State], site: str) -> list[State]:
        if len(states) <= 1:
            self.peak_alternatives = max(self.peak_alternatives, len(states))
            return states
        unique = self.distinct(states)
        if len(unique) > self.alternatives:
            discard_unreferenced_rows(states)
            unique = self.distinct(states)
        ordered = subsume_zero_instances(list(unique.values()))
        self.peak_alternatives = max(self.peak_alternatives, len(ordered))
        if len(ordered) <= self.alternatives:
            return ordered
        self.merges.add(site)
        return [merge_states(ordered, site)]

    def distinct(self, states: list[State]) -> dict[tuple, State]:
        unique = {}
        cache: CanonicalCache = {}
        for state in states:
            key = state_signature(state, soft=False, cache=cache)
            if key in unique:
                kept = unique[key]
                for ref, value in list(kept.assumptions.items()):
                    if state.assumptions.get(ref) != value:
                        del kept.assumptions[ref]
            else:
                unique[key] = state
        return unique

    def check(self, name: str) -> CheckResult:
        self.unproven.clear()
        self.violations.clear()
        self.contracts.clear()
        self.contract_instances.clear()
        self.reached_instances = {name}
        self.interpreted_instances.clear()
        self.missing.clear()
        self.unresolved.clear()
        self.requirements.clear()
        self.discharged.clear()
        self.visits = 0
        self.indexed_applications = 0
        self.indexed_fallbacks = 0
        self.range_caches.clear()
        self.range_recorder = None
        self.range_applications = 0
        self.range_replayed_steps = 0
        self.param_caches.clear()
        self.param_seen.clear()
        self.param_recorder = None
        self.param_applications = 0
        self.peak_alternatives = 0
        self.merges = set()
        self.iterations = 0
        self.active = [name]
        state = State()
        fn = self.functions[name][0]
        args = []
        for node in fn.body:
            if node.tag == 'arg':
                region = 'param:' + name + ':' + node.number
                state.kind[region] = 'param'
                arg_type = node.text if node.operands is None else node.result_type or ''
                loc = (source_line(self.source_for(name), name), 1) if node.operands is None else instruction_location(node)
                if arg_type in self.interface_handles:
                    args.append(parameter_handle(Token(region, (), loc)))
                else:
                    args.append(Value(frozenset([Token(region, (), loc)])) if pointer_type(arg_type) or 'mem.Allocator' in arg_type else Value())
        if fn.unsupported_identity:
            self.unknown('unsupported:instance-identity')
        else:
            self.function(fn, state, args, name)
        verdict = 'rejected' if self.violations else 'unproven' if self.unproven else 'accepted'
        result: CheckResult = {'function': name, 'verdict': verdict, 'violations': sorted(self.violations), 'unproven': sorted(self.unproven), 'contracts': sorted(self.contracts), 'contract_instances': sorted(self.contract_instances), 'missing': sorted(self.missing), 'unresolved': sorted(self.unresolved), 'requirements': sorted(self.requirements, key=repr), 'discharged': sorted(self.discharged), 'alternatives': self.peak_alternatives, 'merges': sorted(self.merges), 'visits': self.visits, 'iterations': self.iterations}
        if fn.declaration is not None:
            trusted_only = self.contract_instances - self.interpreted_instances
            result.update(reached_instances=sorted(self.reached_instances),
                          interpreted_instances=sorted(self.interpreted_instances),
                          interpreted_instance_count=len(self.interpreted_instances),
                          trusted_instance_count=len(self.contract_instances),
                          trusted_only_instances=sorted(trusted_only),
                          trusted_only_instance_count=len(trusted_only))
        return result


INTERFACE_EFFECTS = {
    'allocator-alloc': Checker.interface_alloc,
    'allocator-resize': Checker.interface_resize,
    'allocator-remap': Checker.interface_remap,
    'allocator-free': Checker.interface_free,
}
INTERFACE_RELEASES = frozenset(('allocator-free', 'allocator-remap'))


CONTRACT_EFFECTS = {
    'allocate-slice': Checker.contract_allocate_slice,
    'allocate-one': Checker.contract_allocate,
    'allocate-many': Checker.contract_allocate,
    'free-one': Checker.contract_free,
    'free-many': Checker.contract_free,
    'allocator-handle': Checker.contract_allocator_handle,
    'arena-handle': Checker.contract_allocator_handle,
    'arena-init': Checker.contract_arena_init,
    'allocator-deinit': Checker.contract_allocator_deinit,
    'arena-reset': Checker.contract_arena_release,
    'arena-deinit': Checker.contract_arena_release,
    'print': Checker.contract_print,
    'alignment-units': Checker.contract_alignment_units,
    'panic': Checker.contract_read_arguments,
    'reads': Checker.contract_reads,
    'observe': Checker.contract_observe,
    'key-table-get': Checker.contract_key_table,
    'key-table-put': Checker.contract_key_table,
    'key-table-deinit': Checker.contract_key_table,
    'sqlite-open': Checker.contract_sqlite,
    'sqlite-prepare': Checker.contract_sqlite,
    'sqlite-close': Checker.contract_sqlite,
    'sqlite-step': Checker.contract_sqlite,
    'sqlite-reset': Checker.contract_sqlite,
    'sqlite-finalize': Checker.contract_sqlite,
    'sqlite-parameter-name': Checker.contract_sqlite,
    'sqlite-column': Checker.contract_sqlite,
    'list-byte-append': Checker.contract_byte_list,
    'intern-names-grow': Checker.contract_intern_list,
    'intern-names-push': Checker.contract_intern_list,
    'intern-names-pop': Checker.contract_intern_list,
    'intern-names-deinit': Checker.contract_intern_list,
    'intern-chunks-append': Checker.contract_intern_list,
    'intern-chunks-deinit': Checker.contract_intern_list,
    'list-grow': Checker.contract_list,
    'list-append': Checker.contract_list,
    'list-add': Checker.contract_list,
    'list-push': Checker.contract_list,
    'list-slot': Checker.contract_list,
    'list-pop': Checker.contract_list,
    'list-storage': Checker.contract_list,
    'list-deinit': Checker.contract_list,
}


PRINT_ARGUMENT = re.compile(r'(?:[ui]\d+|f\d+|usize|isize|bool|comptime_int|comptime_float|\[(?::0)?\](?:const )?u8|\*const \[\d+(?::0)?\]u8)')


def print_scope(text: str) -> bool:
    if text.startswith('<fn (@TypeOf(.{})) void, '):
        return True
    signature = re.match(r'<fn \(struct \{(.*)\}\) void, ', text)
    if not signature:
        return False
    fields = parts(signature[1]) if signature[1].strip() else []
    return all(PRINT_ARGUMENT.fullmatch(field) for field in fields)


type Memory = dict[tuple[str, Path], Value]


SUMMARY = '#0'
ALLOCATOR_INTERFACE = 'allocator-interface'
MANY: Literal['many'] = 'many'
CURRENT = 2
POINTER_BYTES = 8


def widen_max(left: Count, right: Count) -> Count:
    if isinstance(left, str) or isinstance(right, str):
        return MANY
    return max(left, right)


def widen_min(left: Count, right: Count) -> Count:
    if isinstance(left, str):
        return right
    if isinstance(right, str):
        return left
    return min(left, right)


def widen_loop(states: list[State]):
    for state in states:
        state.word_contents.clear()
        if state.trace is not None:
            state.trace = state.trace.collapse()
    cache: CanonicalCache = {}
    keys = {key for state in states for key in state.lists}
    for key in keys:
        values = {state.lists.get(key) for state in states}
        if len(values) > 1:
            for state in states:
                if key in state.lists:
                    state.lists[key] = (MANY, MANY)
    places = {place for state in states for place in state.memory}
    for place in places:
        values = [state.memory.get(place) for state in states]
        present = [value for value in values if value is not None]
        if len(present) < 2 or any(value.tokens or value.fields or value.poison or value.length != 'unknown'
                                   or value.initialization != 'definite' or value.exit_kind != 'normal' for value in present):
            continue
        if len({canonical(value, cache) for value in present}) > 1:
            for state in states:
                if place in state.memory:
                    state.memory[place] = Value()


def heap_site(kind: str, key: frozenset[tuple[str, tuple[tuple[str, int | str], ...]]]) -> str:
    return 'heap:' + kind + ':' + '|'.join(region + repr(path) for region, path in sorted(key))


def fresh(state: State, site: str) -> str:
    count = state.generation.get(site, 0) + 1
    state.generation[site] = count
    if state.trace is not None:
        state.trace = state.trace.fresh(site, state.loc)
    return f'{site}#{count}'


def generations(state: State, site: str) -> list[int]:
    prefix = site + '#'
    return sorted({int(region[len(prefix):]) for region in state.kind if region.startswith(prefix) and region[len(prefix):].isdecimal()})


def rename_token(token: Token, old: str, new: str) -> Token:
    return Token(new, token.path, token.borrow, token.identity) if token.region == old else token


def rename_value(value: Value, old: str, new: str) -> Value:
    count_changes = isinstance(value.constant, ObservedByteCount) and value.constant.region in (old, new)
    length_changes = isinstance(value.length, ObservedByteCount) and value.length.region in (old, new)
    if not value.fields and not (value.origin and value.origin[0] == old) and not any(t.region == old for t in value.tokens) and not count_changes and not length_changes:
        return value
    tokens = frozenset(Token(new, t.path, t.borrow, t.identity) if t.region == old else t for t in value.tokens)
    fields = tuple(rename_value(field, old, new) for field in value.fields)
    origin = (new, value.origin[1]) if value.origin and value.origin[0] == old else value.origin
    length = value.length
    if length_changes:
        length = 'unknown'
    return Value(tokens, fields, origin, value.poison, value.exit_kind, length, None if count_changes else value.constant, value.initialization, value.array)


def substitute_value(value: Value, count: ObservedByteCount, number: int) -> Value:
    if value.constant != count and value.length != count and not value.fields:
        return value
    return dataclasses.replace(value, fields=tuple(substitute_value(field, count, number) for field in value.fields),
                               constant=number if value.constant == count else value.constant,
                               length=('zero' if number == 0 else number) if value.length == count else value.length)


def substitute_count(state: State, count: ObservedByteCount, number: int):
    """Records on one path that the symbolic `count` equals `number`: every value that names it takes the number."""
    state.memory = {key: substitute_value(value, count, number) for key, value in state.memory.items()}
    state.env = {key: substitute_value(value, count, number) for key, value in state.env.items()}
    state.callers = [Frame({key: substitute_value(value, count, number) for key, value in frame.env.items()},
                           dict(frame.assumptions)) for frame in state.callers]
    state.result = substitute_value(state.result, count, number)
    state.allocation_lengths = {region: number if length == count else length for region, length in state.allocation_lengths.items()}


def named_counts(state: State) -> frozenset[ObservedByteCount]:
    """The symbolic counts a state's values and allocation records name."""
    found: set[ObservedByteCount] = set()

    def visit(value: Value):
        if isinstance(value.constant, ObservedByteCount):
            found.add(value.constant)
        if isinstance(value.length, ObservedByteCount):
            found.add(value.length)
        for field in value.fields:
            visit(field)
    for value in [*state.env.values(), *state.memory.values(), state.result,
                  *(value for frame in state.callers for value in frame.env.values())]:
        visit(value)
    found.update(length for length in state.allocation_lengths.values() if isinstance(length, ObservedByteCount))
    return frozenset(found)


def strip_regions(value: Value, regions: set[str]) -> Value:
    if not value.fields and not any(token.region in regions for token in value.tokens) and not (value.origin and value.origin[0] in regions):
        return value
    return dataclasses.replace(value, tokens=frozenset(token for token in value.tokens if token.region not in regions),
                               fields=tuple(strip_regions(field, regions) for field in value.fields),
                               origin=None if value.origin and value.origin[0] in regions else value.origin)


def erase_empty_allocations(state: State):
    """Removes every heap allocation whose recorded byte length is zero. Such an allocation has no bytes, so no
    load, store or copy can reach it, and freeing it is a no-op in the zero arm of every free wrapper: what is left
    of it is the address, which is all a zero-byte allocation returns."""
    regions = {region for region, length in state.allocation_lengths.items()
               if type(length) is int and length == 0 and state.kind.get(region) == 'heap' and not region.endswith(SUMMARY)}
    if not regions:
        return
    for table in (state.allocation_lengths, state.kind, state.owner, state.extent, state.allocation_providers, state.status,
                  state.word_contents):
        for region in regions:
            table.pop(region, None)
    state.uncertain -= regions
    state.byte_regions -= regions
    state.reviewed_backings -= regions
    state.byte_contents = {key: value for key, value in state.byte_contents.items() if key[0] not in regions}
    state.memory = {key: strip_regions(value, regions) for key, value in state.memory.items() if key[0] not in regions}
    state.env = {key: strip_regions(value, regions) for key, value in state.env.items()}
    state.callers = [Frame({key: strip_regions(value, regions) for key, value in frame.env.items()}, dict(frame.assumptions))
                     for frame in state.callers]
    state.result = strip_regions(state.result, regions)
    state.suspended = {token: suspension for token, suspension in state.suspended.items() if token.region not in regions}
    for region in sorted(regions, key=lambda name: -int(name.rsplit('#', 1)[1]) if name.rsplit('#', 1)[1].isdigit() else 0):
        site, _, number = region.rpartition('#')
        if number.isdigit() and state.generation.get(site) == int(number):
            if int(number) == 1:
                del state.generation[site]
            else:
                state.generation[site] = int(number) - 1


def zero_instance(state: State, count: ObservedByteCount | None) -> State:
    """The state with `count` equal to zero, as the zero arm of a test on it would see it, without its empty
    allocations and its unreachable stack slots. Generation counters only name future objects, so they are
    cleared."""
    instance = clone_state(state)
    if count is not None:
        substitute_count(instance, count, 0)
    erase_empty_allocations(instance)
    collect_unreachable_stack(instance, Value())
    instance.generation = {}
    return instance


def covers(general: Value, specific: Value, cache: CanonicalCache) -> bool:
    """Whether `general` describes every value `specific` describes: they are equal, except that an unknown
    integer or boolean in `general` stands for any known one in `specific`."""
    if canonical(general, cache) == canonical(specific, cache):
        return True
    if (general.tokens != specific.tokens or general.origin != specific.origin or general.poison != specific.poison
            or general.exit_kind != specific.exit_kind or general.length != specific.length
            or general.initialization != specific.initialization or general.array != specific.array
            or len(general.fields) != len(specific.fields)):
        return False
    if general.constant != specific.constant and not (general.constant is None and type(specific.constant) in (int, bool)):
        return False
    return all(covers(left, right, cache) for left, right in zip(general.fields, specific.fields, strict=True))


def generalized(specific: State, general: State) -> State:
    """`specific` with each memory cell and SSA value that `general` covers replaced by `general`'s."""
    result = clone_state(specific)
    cache: CanonicalCache = {}
    for key, value in specific.memory.items():
        wider = general.memory.get(key)
        if wider is not None and wider is not value and covers(wider, value, cache):
            result.memory[key] = wider
    for key, value in specific.env.items():
        wider = general.env.get(key)
        if wider is not None and wider is not value and covers(wider, value, cache):
            result.env[key] = wider
    if len(specific.callers) == len(general.callers):
        for frame, wider_frame in zip(result.callers, general.callers, strict=True):
            for key, value in list(frame.env.items()):
                wider = wider_frame.env.get(key)
                if wider is not None and wider is not value and covers(wider, value, cache):
                    frame.env[key] = wider
    return result


def subsume_zero_instances(states: list[State]) -> list[State]:
    """Drops each alternative that is the zero instance of another one.

    An alternative S0 is subsumed by S1 when S1 names a symbolic count n that S0 does not, and S0 equals S1 with
    n replaced by zero, up to allocations of zero bytes. S1 keeps no fact that n is nonzero (the nonzero arm of a
    count test records nothing), so every later transfer on S1 also covers n = 0, and a later test of n splits S1
    into an arm that is S0 again. The typical pair is a zero-length request, which returns an address and
    allocates nothing, beside the allocation of n bytes. Summary inference traces its states lazily, so states
    that carry a trace are left alone."""
    if len(states) < 2 or any(state.trace is not None for state in states):
        return states
    counts = [named_counts(state) for state in states]
    kept = list(states)
    dropped: set[int] = set()
    plain: dict[int, State] = {}
    for low, candidate in enumerate(states):
        for high, general in enumerate(states):
            if low == high or high in dropped or low in dropped:
                continue
            extra = counts[high] - counts[low]
            if not extra or not counts[low] <= counts[high]:
                continue
            for count in sorted(extra):
                if (general.kind.get(count.region) != 'byte-count' or candidate.kind.get(count.region) != 'byte-count'
                        or count.region.endswith(SUMMARY)):
                    continue
                if low not in plain:
                    plain[low] = zero_instance(candidate, None)
                instance = zero_instance(general, count)
                if (state_signature(generalized(plain[low], instance), soft=False, cache={})
                        == state_signature(instance, soft=False, cache={})):
                    dropped.add(low)
                    for ref, value in list(general.assumptions.items()):
                        if candidate.assumptions.get(ref) != value:
                            del general.assumptions[ref]
                    general.merges = general.merges | candidate.merges
                    break
            if low in dropped:
                break
    return [state for index, state in enumerate(kept) if index not in dropped]


def rename_region(state: State, old: str, new: str):
    memory: Memory = {}
    for (region, path), value in state.memory.items():
        key = (new if region == old else region, path)
        renamed = rename_value(value, old, new)
        memory[key] = union([memory[key], renamed]) if key in memory else renamed
    state.memory = memory
    state.env = {key: rename_value(value, old, new) for key, value in state.env.items()}
    state.callers = [Frame({key: rename_value(value, old, new) for key, value in frame.env.items()},
                           dict(frame.assumptions)) for frame in state.callers]
    state.result = rename_value(state.result, old, new)
    existed = new in state.kind
    state.maps = {(frozenset((new if region == old else region, path) for region, path in key)):
                  MapSummary(frozenset(rename_token(token, old, new) for token in summary.keys),
                             frozenset(new if table == old else table for table in summary.tables), summary.empty,
                             None if summary.entries is None or (existed and
                                  (any(region in (old, new) for region, _ in key)
                                   or any(entry.token is not None and entry.token.region in (old, new) for entry in summary.entries)))
                             else tuple(dataclasses.replace(entry, token=rename_token(entry.token, old, new))
                                        if entry.token is not None else entry for entry in summary.entries),
                             None if existed and (old in summary.tables or new in summary.tables or
                                                  any(region in (old, new) for region, _ in key)) else summary.table_shape)
                  for key, summary in state.maps.items()}
    state.lists = {(frozenset((new if region == old else region, path) for region, path in key)): value
                   for key, value in state.lists.items()}
    renamed_storage = {}
    storage_conflicts = set()
    for key, value in state.list_storage.items():
        if existed and (value in (old, new) or any(region in (old, new) for region, _ in key)):
            continue
        renamed_key = frozenset((new if region == old else region, path) for region, path in key)
        renamed_value = new if value == old else value
        if renamed_key in renamed_storage and renamed_storage[renamed_key] != renamed_value:
            storage_conflicts.add(renamed_key)
        renamed_storage[renamed_key] = renamed_value
    state.list_storage = {key: value for key, value in renamed_storage.items() if key not in storage_conflicts}
    if old in state.status:
        if existed and new not in state.status:
            state.uncertain.add(new)
        state.status.setdefault(new, state.status[old])
        if old in state.uncertain:
            state.uncertain.add(new)
    elif new in state.status:
        state.uncertain.add(new)
    state.status.pop(old, None)
    state.uncertain.discard(old)
    reviewed = old in state.reviewed_backings
    state.reviewed_backings.discard(old)
    if existed or new.endswith(SUMMARY):
        state.reviewed_backings.discard(new)
    elif reviewed:
        state.reviewed_backings.add(new)
    words = state.word_contents.pop(old, None)
    state.word_contents.pop(new, None)
    if words is not None and not existed and not new.endswith(SUMMARY):
        state.word_contents[new] = words
    if old in state.kind:
        state.kind[new] = state.kind.pop(old)
    state.owner = {(new if region == old else region): frozenset(new if handle == old else handle for handle in handles)
                   for region, handles in state.owner.items()}
    if old in state.extent:
        extent = state.extent.pop(old)
        state.extent[new] = extent if state.extent.get(new, extent) == extent else 'mixed'
    for region, provider in tuple(state.allocation_providers.items()):
        if provider is None:
            continue
        if existed and provider.region in (old, new):
            state.allocation_providers[region] = None
        elif provider.region == old:
            state.allocation_providers[region] = dataclasses.replace(provider, region=new)
    if old in state.allocation_providers or (existed and new in state.allocation_providers):
        provider = state.allocation_providers.pop(old, None)
        if existed and state.allocation_providers.get(new) != provider:
            provider = None
        state.allocation_providers[new] = provider
    for allocation, count in tuple(state.allocation_lengths.items()):
        if isinstance(count, ObservedByteCount) and count.region in (old, new):
            del state.allocation_lengths[allocation]
    old_length = state.allocation_lengths.pop(old, None)
    if isinstance(old_length, ObservedByteCount):
        old_length = None
    if not existed:
        if old_length is not None:
            state.allocation_lengths[new] = old_length
    elif old_length is None or state.allocation_lengths.get(new) != old_length:
        state.allocation_lengths.pop(new, None)
    for (region, start), data in tuple(state.byte_contents.items()):
        if region == old:
            del state.byte_contents[(old, start)]
            if not existed:
                state.byte_contents[(new, start)] = data
        if existed and region == new:
            state.byte_contents.pop((region, start), None)
    state.suspended = {Token(new, t.path, t.borrow, t.identity) if t.region == old else t: v for t, v in state.suspended.items()}
    state.byte_regions = {new if region == old else region for region in state.byte_regions}
    state.arena_slots = {marker: (new, slot[1]) if slot is not None and slot[0] == old else slot
                         for marker, slot in state.arena_slots.items()}
    for marker, slot in state.arena_slots.items():
        if slot is not None and any(other != marker and other_slot == slot for other, other_slot in state.arena_slots.items()):
            state.ambiguous_arenas.add(marker)


def rename_state(state: State, old: str, new: str):
    rename_region(state, old, new)
    state.generation = {site.replace(old, new): count for site, count in state.generation.items()}
    derived = {region: region.replace(old, new) for region in list(state.kind)
               if region.startswith(('heap:list:', 'heap:map:')) and old in region}
    for source, target in derived.items():
        if source in state.kind:
            rename_region(state, source, target)


def copied_content(state: State, source: Value) -> Value:
    if source.poison or not source.tokens:
        return Value(poison=True)
    values = []
    for token in source.tokens:
        if token.region in state.byte_regions:
            values.append(Value())
            continue
        content = content_at(state.memory, token.region, token.path)
        if content is not None:
            values.append(content)
        else:
            return Value(poison=True)
    content = union(values)
    return content


def content_at(memory: Memory, region: str, path: Path) -> Value | None:
    direct = memory.get((region, path))
    if direct is not None:
        return direct
    if path and path[-1][0] == 'elem':
        found = load_cell(memory, region, path)
        if found != Value():
            return found
    cells = [value for (cell_region, cell_path), value in memory.items()
             if cell_region == region and len(cell_path) > len(path) and cell_path[:len(path)] == path]
    return union(cells) if cells else None


def with_content(value: Value, content: Value) -> Value:
    initialization = 'partial' if 'partial' in (value.initialization, content.initialization) else 'definite'
    return Value(content.tokens, tuple(with_content(field, content) for field in value.fields),
                 value.origin, value.poison or content.poison, value.exit_kind, content.length, None, initialization)


def copy_into(memory: Memory, token: Token, content: Value, covered: int | None = None):
    if covered == 0:
        return
    if content.fields and covered is not None and covered < len(content.fields):
        for index in range(covered):
            write_cell(memory, token.region, token.path + (('field', index),), content.fields[index])
    elif content.fields:
        for key in [key for key in memory if key[0] == token.region and len(key[1]) > len(token.path) and key[1][:len(token.path)] == token.path]:
            del memory[key]
        store_tree(memory, token.region, token.path, content)
    else:
        existing = memory.get((token.region, token.path))
        if existing is not None and existing.fields:
            memory[(token.region, token.path)] = Value(existing.tokens, existing.fields, existing.origin, True, existing.exit_kind,
                                                       existing.length, existing.constant, existing.initialization)
        else:
            memory[(token.region, token.path)] = content
    target = token.path[:-1] if token.path and token.path[-1][0] == 'elem' else token.path
    key = (token.region, target + (('elem', '?'),))
    memory[key] = with_content(memory.get(key, Value()), content)


def element(token: Token) -> Token:
    path = token.path[:-1] if token.path and token.path[-1][0] == 'elem' else token.path
    return Token(token.region, path + (('elem', '?'),), token.borrow, token.identity)


def load_cell(memory: Memory, region: str, path: Path) -> Value:
    if region.startswith('global:decl:') and (region, path) not in memory:
        return Value(poison=True, initialization='partial')
    if path and path[-1] == ('slice', 'ptr'):
        parent = read_cell(memory, region, path[:-1])
        return Value(parent.tokens, poison=parent.poison, initialization=parent.initialization)
    if path and path[-1] == ('slice', 'len'):
        if (region, path) in memory:
            return Value(poison=True)
        parent = load_cell(memory, region, path[:-1])
        length = 0 if parent.length == 'zero' else parent.length
        return Value(poison=parent.poison, initialization=parent.initialization,
                     constant=length if (type(length) is int or isinstance(length, ObservedByteCount)) and not parent.poison and parent.initialization == 'definite' else None)
    if any(kind == 'elem' for kind, _ in path):
        cells = [value for (cell_region, cell_path), value in memory.items()
                 if cell_region == region and len(cell_path) == len(path)
                 and all(left == right or (left[0] == right[0] == 'elem' and '?' in (left[1], right[1]))
                         for left, right in zip(path, cell_path))]
        if cells:
            found = union(cells)
            exact = memory.get((region, path))
            concrete = all(index != '?' for _, index in path)
            if concrete and exact is not None and exact.initialization == 'definite':
                others = [v for v in cells if v is not exact]
                poison = exact.poison if all(empty(v) for v in others) else found.poison
                return dataclasses.replace(found, initialization='definite', poison=poison)
            if any(value.initialization == 'partial' for value in cells):
                found.poison = True
            return found
    return read_cell(memory, region, path)


def read_cell(memory: Memory, region: str, path: Path) -> Value:
    value = memory.get((region, path))
    if value is not None:
        return value
    indices = {key[1][len(path)][1] for key in memory
               if key[0] == region and len(key[1]) > len(path) and key[1][:len(path)] == path
               and key[1][len(path)][0] == 'field' and isinstance(key[1][len(path)][1], int)}
    if not indices:
        return covering_content(memory, region, path)
    fields = tuple(read_cell(memory, region, path + (('field', i),)) if i in indices else Value(poison=True)
                   for i in range(max(indices) + 1))
    return aggregate(fields)


def covering_content(memory: Memory, region: str, path: Path) -> Value:
    """What the nearest stored ancestor of an unwritten path says about it.

    A store of a whole value (for example `undefined`) and later stores to some of its fields
    leave the other fields without a cell. Their bytes are still the ancestor's, so a value that
    may be uninitialized there stays so; an ancestor with field values is resolved by read_cell.
    """
    for depth in range(len(path) - 1, -1, -1):
        ancestor = memory.get((region, path[:depth]))
        if ancestor is None:
            continue
        if ancestor.initialization == 'partial':
            return Value(ancestor.tokens, poison=True, initialization='partial')
        return Value()
    return Value()


def write_cell(memory: Memory, region: str, path: Path, value: Value, *, store_type: str | None = None,
               allocation_lengths: Mapping[str, int | ObservedByteCount] | None = None):
    if path and path[-1] == ('slice', 'len') and allocation_lengths is not None:
        ancestor = path[:-1]
        old = memory.get((region, ancestor))
        if (old is not None and not old.poison and old.initialization == 'definite' and len(old.tokens) == 1
                and not value.poison and value.initialization == 'definite' and not value.tokens and not value.fields
                and type(value.constant) is int and value.constant >= 0):
            target = next(iter(old.tokens))
            allocated = allocation_lengths.get(target.region)
            if not target.path and type(allocated) is int and value.constant <= allocated:
                memory.pop((region, path), None)
                memory[(region, ancestor)] = dataclasses.replace(old, length=value.constant)
                for depth in range(len(ancestor) - 1, -1, -1):
                    parent = ancestor[:depth]
                    parent_old = memory.get((region, parent))
                    if parent_old is None:
                        continue
                    step = ancestor[depth]
                    if step[0] == 'field' and isinstance(step[1], int) and step[1] < len(parent_old.fields):
                        fields = tuple(read_cell(memory, region, parent + (('field', i),)) for i in range(len(parent_old.fields)))
                        memory[(region, parent)] = dataclasses.replace(aggregate(fields), initialization=parent_old.initialization)
                return
    for key in [key for key in memory if key[0] == region and len(key[1]) > len(path) and key[1][:len(path)] == path]:
        del memory[key]
    store_tree(memory, region, path, value)
    for depth in range(len(path) - 1, -1, -1):
        ancestor = path[:depth]
        old = memory.get((region, ancestor))
        if old is None:
            continue
        step = path[depth]
        if isinstance(old.constant, ActiveUnionField):
            active = old.constant
            if depth == len(path) - 1 and step == ('field', active.field.index) and store_type == active.field.payload_type:
                fields = (*old.fields[:-1], value)
                memory[(region, ancestor)] = Value(value.tokens, fields, constant=active, poison=value.poison,
                                                    initialization=value.initialization)
            else:
                fields = tuple(Value(poison=True) for _ in old.fields)
                for key in [key for key in memory if key[0] == region and key[1][:depth] == ancestor and len(key[1]) > depth]:
                    del memory[key]
                store_tree(memory, region, ancestor, Value(old.tokens | value.tokens, fields, poison=True))
        elif step == ('slice', 'ptr') and depth == len(path) - 1:
            memory.pop((region, path), None)
            memory[(region, ancestor)] = dataclasses.replace(
                old,
                tokens=value.tokens,
                poison=old.poison or value.poison,
                initialization='partial' if 'partial' in (old.initialization, value.initialization) else 'definite',
            )
        elif step == ('slice', 'len'):
            memory[(region, ancestor)] = dataclasses.replace(old, length='unknown')
        elif step == ('payload', 0) and old.exit_kind == 'success':
            payload = read_cell(memory, region, ancestor + (step,))
            memory[(region, ancestor)] = dataclasses.replace(payload, exit_kind='success')
        elif step[0] == 'field' and isinstance(step[1], int) and step[1] < len(old.fields):
            fields = tuple(read_cell(memory, region, ancestor + (('field', i),)) for i in range(len(old.fields)))
            rebuilt = aggregate(fields)
            memory[(region, ancestor)] = dataclasses.replace(rebuilt, initialization=old.initialization)
        else:
            memory[(region, ancestor)] = union([old, Value(value.tokens, poison=value.poison)])


def store_tree(memory: Memory, region: str, path: Path, value: Value):
    memory[(region, path)] = value
    for index, field_value in enumerate(value.fields):
        store_tree(memory, region, path + (('field', index),), field_value)


def overlap(a: tuple[tuple[str, int | str], ...], b: tuple[tuple[str, int | str], ...]) -> str:
    for x, y in zip(a, b):
        if x[0] == y[0] and x[1] != '?' and y[1] != '?' and x[1] != y[1]:
            return ''
        if x[1] == '?' or y[1] == '?':
            return 'possible'
    return 'definite'


@dataclasses.dataclass(frozen=True)
class SliceElement:
    child: str
    sentinel: str | None
    qualified: bool

    @property
    def extent(self) -> str:
        return 'many' if self.child == 'u8' else 'many:' + self.child


def slice_element(type_name: str) -> SliceElement | None:
    match = re.fullmatch(r'\[(?::([^\]]+))?\]((?:(?:const|volatile|allowzero) |align\(\d+\) )*)(.+)', type_name)
    if match is None or match.group(3).startswith(('const ', 'volatile ', 'allowzero ', 'align(')):
        return None
    return SliceElement(match.group(3), match.group(1), bool(match.group(2)))


def error_union_payload(type_name: str) -> str:
    return type_name.partition('!')[2] if '!' in type_name else type_name


def forget_context_scalars(state: State, context: Value):
    pending = [context]
    regions: set[str] = set()
    while pending:
        value = pending.pop()
        pending.extend(value.fields)
        for token in value.tokens:
            if token.region not in regions:
                regions.add(token.region)
                pending.extend(stored for (region, _), stored in state.memory.items() if region == token.region)
    for key, stored in list(state.memory.items()):
        if key[0] in regions:
            state.memory[key] = forget_scalars(stored)
    for region in regions:
        state.word_contents.pop(region, None)
        forget_written_bytes(state, Value(frozenset({Token(region, (), state.loc)})))


def forget_scalars(value: Value) -> Value:
    if not value.tokens and not value.fields and type(value.constant) in (int, bool):
        return Value(initialization=value.initialization)
    if not value.fields:
        return value
    return dataclasses.replace(value, fields=tuple(forget_scalars(field) for field in value.fields))


def handle_regions(handle: Value) -> frozenset[str]:
    identity = handle.fields[0] if handle.fields else handle
    return frozenset(t.region for t in identity.tokens)


def frame_stack(frame: str) -> tuple[str, str]:
    return ('stack:' + frame + ':', 'stack:' + frame + '/')


def referenced_regions(state: State, pending: Value) -> set[str]:
    reachable = {region for region, _ in state.memory}
    values = [pending, state.result, *state.env.values(), *state.memory.values()]
    for frame in state.callers:
        values.extend(frame.env.values())
    seen = set()
    while values:
        value = values.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        reachable.update(token.region for token in value.tokens)
        if value.origin is not None:
            reachable.add(value.origin[0])
        values.extend(value.fields)
    for owners in state.owner.values():
        reachable.update(owners)
    for key in (*state.lists, *state.maps, *state.list_storage):
        reachable.update(region for region, _ in key)
    reachable.update(state.list_storage.values())
    for summary in state.maps.values():
        reachable.update(token.region for token in summary.keys)
        reachable.update(summary.tables)
        if summary.entries is not None:
            reachable.update(entry.token.region for entry in summary.entries if entry.token is not None)
    reachable.update(slot[0] for slot in state.arena_slots.values() if slot is not None)
    return reachable


def discard_unreferenced_rows(states: list[State]) -> None:
    collected_sites: set[str] = set()
    for state in states:
        expired = {region for region in state.status if state.kind.get(region) == 'sqlite-row'
                   and region not in state.uncertain and not region.endswith(SUMMARY)}
        if expired:
            for region in expired - referenced_regions(state, state.result):
                del state.kind[region]
                del state.status[region]
                state.owner.pop(region, None)
                state.suspended = {t: suspension for t, suspension in state.suspended.items() if t.region != region}
                collected_sites.add(region.rsplit('#', 1)[0])
    for source in collected_sites:
        if any(generations(state, source) for state in states):
            continue
        latest = max(state.generation.get(source, 0) for state in states)
        for state in states:
            state.generation[source] = latest


def collect_unreachable_stack(state: State, pending: Value) -> None:
    reachable = referenced_regions(state, pending)
    unreachable = {region for region, kind in state.kind.items() if kind == 'stack' and region not in reachable}
    if not unreachable:
        return
    for region in unreachable:
        state.reviewed_backings.discard(region)
        state.word_contents.pop(region, None)
        del state.kind[region]
        state.status.pop(region, None)
        state.owner.pop(region, None)
        state.extent.pop(region, None)
        state.allocation_lengths.pop(region, None)
        state.allocation_providers.pop(region, None)
    state.byte_regions.difference_update(unreachable)
    state.uncertain.difference_update(unreachable)
    state.suspended = {token: at for token, at in state.suspended.items() if token.region not in unreachable}


def outlives_frame(state: State, region: str, frame: str) -> bool:
    """A live stack region of a caller frame: storage that a callee interpreted in its caller's state can reach and that outlives the callee's return."""
    return (state.kind.get(region) == 'stack' and not region.startswith(frame_stack(frame))
            and (region not in state.status or region in state.uncertain))


def discard_frame(memory: Memory, frame: str):
    exited = frame_stack(frame)
    for key in [key for key in memory if key[0].startswith(exited)]:
        del memory[key]


type ReferenceSlot = tuple[str | int | tuple[str, int | str], ...]


def reference_slots(state: State) -> tuple[dict[str, set[ReferenceSlot]], set[ReferenceSlot]]:
    aliases: dict[str, set[ReferenceSlot]] = {}
    opaque: set[ReferenceSlot] = set()

    def visit(value: Value, slot: ReferenceSlot):
        carried_by_fields = {token for field in value.fields for token in field.tokens}
        for token in value.tokens - carried_by_fields:
            aliases.setdefault(token.region, set()).add(slot)
        if (not value.fields and value.poison) or value.initialization == 'partial':
            opaque.add(slot)
        for index, field in enumerate(value.fields):
            visit(field, (*slot, ('field', index)))

    for (region, path), value in state.memory.items():
        visit(value, ('memory', region, *path))
    for ref, value in state.env.items():
        visit(value, ('ssa', ref))
    for index, frame in enumerate(state.callers):
        for ref, value in frame.env.items():
            visit(value, ('caller', index, ref))
    visit(state.result, ('result',))
    for summary in state.maps.values():
        for region in summary.tables | {token.region for token in summary.keys}:
            aliases.setdefault(region, set())
    return aliases, opaque


def opaque_covers(reference: ReferenceSlot, opaque: ReferenceSlot) -> bool:
    if len(opaque) > len(reference):
        return False
    for known, unknown in zip(reference, opaque):
        if known == unknown:
            continue
        if (isinstance(known, tuple) and isinstance(unknown, tuple)
                and known[0] == unknown[0] == 'elem' and '?' in (known[1], unknown[1])):
            continue
        return False
    return True


def join_status(states: list[State]) -> tuple[dict[str, Location], set[str]]:
    status: dict[str, Location] = {}
    uncertain: set[str] = set()
    dead_regions = {region for state in states for region in state.status}
    if not dead_regions:
        return status, uncertain
    references_by_state = [reference_slots(state) for state in states]
    for region in sorted(dead_regions):
        dead = [index for index, state in enumerate(states) if region in state.status]
        if len(dead) < len(states):
            slots = {slot for aliases, _ in references_by_state for slot in aliases.get(region, ())}
            if (all(states[i].kind.get(region) == 'sqlite-statement' and region not in states[i].uncertain for i in dead)
                    and all(region in state.status or (region not in state.kind and region not in aliases
                                                       and not any(opaque_covers(slot, hidden) for slot in slots for hidden in opaque))
                            for state, (aliases, opaque) in zip(states, references_by_state, strict=True))):
                status[region] = min(states[i].status[region] for i in dead)
                continue
            reachable = any(
                region in references_by_state[index][0]
                or any(opaque_covers(slot, opaque) for slot in slots for opaque in references_by_state[index][1])
                for index in dead
            )
            if not reachable:
                continue
            uncertain.add(region)
        if any(region in states[index].uncertain for index in dead):
            uncertain.add(region)
        status[region] = min(states[index].status[region] for index in dead)
    return status, uncertain


def intersect_facts(target: dict, other: dict):
    for key in set(target) | set(other):
        if target.get(key) != other.get(key):
            target.pop(key, None)


def merge_frames(target: Frame, other: Frame):
    for key, value in other.env.items():
        target.env[key] = union([target.env[key], value]) if key in target.env else value
    intersect_facts(target.assumptions, other.assumptions)


def merge_into(target: State, other: State):
    if target.trace is not None:
        target.trace = target.trace.join(other.trace)
    for key, region in list(target.list_storage.items()):
        if (other.list_storage.get(key) != region or target.owner.get(region) != other.owner.get(region)
                or target.kind.get(region) != other.kind.get(region) or target.extent.get(region) != other.extent.get(region)):
            target.list_storage.pop(key)
    for key in target.memory.keys() | other.memory.keys():
        left = target.memory.get(key)
        right = other.memory.get(key)
        if left is not None and right is not None:
            target.memory[key] = union([left, right])
        else:
            present = left if left is not None else right
            assert present is not None
            target.memory[key] = dataclasses.replace(present, initialization='partial', constant=None)
    for region in target.allocation_providers.keys() | other.allocation_providers.keys():
        if region not in target.kind:
            target.allocation_providers[region] = other.allocation_providers[region]
        elif region in other.kind and (region not in target.allocation_providers or region not in other.allocation_providers
                                       or target.allocation_providers[region] != other.allocation_providers[region]):
            target.allocation_providers[region] = None
    target.kind.update(other.kind)
    target.owner.update(other.owner)
    target.extent.update(other.extent)
    intersect_facts(target.allocation_lengths, other.allocation_lengths)
    target.reviewed_backings.intersection_update(other.reviewed_backings)
    intersect_facts(target.word_contents, other.word_contents)
    intersect_facts(target.byte_contents, other.byte_contents)
    intersect_facts(target.list_storage, other.list_storage)
    for site, count in other.generation.items():
        target.generation[site] = max(target.generation.get(site, 0), count)
    target.status.update(other.status)
    target.uncertain |= other.uncertain
    for token, suspension in other.suspended.items():
        if token in target.suspended and target.suspended[token][0] != suspension[0]:
            target.suspended[token] = ('possible', suspension[1])
        else:
            target.suspended[token] = suspension
    for key, value in other.env.items():
        target.env[key] = union([target.env[key], value]) if key in target.env else value
    target.byte_regions |= other.byte_regions
    for marker in target.arena_slots.keys() | other.arena_slots.keys():
        if marker not in target.arena_slots or marker not in other.arena_slots or target.arena_slots[marker] != other.arena_slots[marker]:
            target.ambiguous_arenas.add(marker)
        if marker not in target.arena_slots:
            target.arena_slots[marker] = other.arena_slots[marker]
    target.ambiguous_arenas |= other.ambiguous_arenas
    intersect_facts(target.assumptions, other.assumptions)
    for key in target.maps.keys() - other.maps.keys():
        target.maps[key].entries = None
        target.maps[key].table_shape = None
    for key, summary in other.maps.items():
        if key in target.maps:
            current = target.maps[key]
            target.maps[key] = MapSummary(current.keys | summary.keys, current.tables | summary.tables,
                                          current.empty and summary.empty,
                                          current.entries if current.entries == summary.entries else None,
                                          current.table_shape if current.table_shape == summary.table_shape else None)
        else:
            target.maps[key] = MapSummary(summary.keys, summary.tables, summary.empty)
    for key, (count, capacity) in other.lists.items():
        if key in target.lists:
            current_count, current_capacity = target.lists[key]
            target.lists[key] = (widen_max(current_count, count), widen_min(current_capacity, capacity))
        else:
            target.lists[key] = (count, 0)
    if len(target.callers) == len(other.callers):
        for target_frame, other_frame in zip(target.callers, other.callers):
            merge_frames(target_frame, other_frame)
    else:
        target.callers = []


def merge_states(states: list[State], site: str) -> State:
    # The merged state keeps the control flow its alternatives share: a merge of
    # alternatives that branch out of a block must still skip the code up to
    # the block's end. Every join groups alternatives by flow before merging.
    if any(state.flow != states[0].flow for state in states[1:]):
        raise ValueError('merge_states requires alternatives with one control flow')
    status, uncertain = join_status(states)
    merged = clone_state(states[0])
    for other in states[1:]:
        merge_into(merged, other)
    merged.status = status
    merged.uncertain = uncertain
    merged.result = union(state.result for state in states)
    merged.merges = frozenset(set().union(*(state.merges for state in states)) | {site})
    return merged



def canonical(value: Value, cache: CanonicalCache | None = None) -> Canonical:
    if cache is None:
        cache = {}
    cached = cache.get(id(value))
    if cached is not None and cached[0] is value:
        return cached[1]
    key = (tuple(sorted(token_key(token) for token in value.tokens)),
           tuple(canonical(field, cache) for field in value.fields),
           value.origin, value.poison, value.exit_kind, value.length, (type(value.constant).__name__, value.constant), value.initialization, value.array)
    cache[id(value)] = (value, key)
    return key


def token_key(token: Token) -> TokenKey:
    return token.region, tuple((name, str(index)) for name, index in token.path), token.borrow, token.identity


def place_key(place: tuple[str, Path]) -> PlaceKey:
    return place[0], tuple((name, str(index)) for name, index in place[1])


def state_signature(state: State, soft: bool = True, cache: CanonicalCache | None = None) -> tuple:
    if cache is None:
        cache = {}
    frames = tuple((tuple(sorted((key, canonical(value, cache)) for key, value in frame.env.items())),
                    tuple(sorted(frame.assumptions.items()))) for frame in state.callers)
    maps = tuple(sorted((tuple(sorted(place_key(item) for item in key)), tuple(sorted(token_key(token) for token in summary.keys)),
                         tuple(sorted(summary.tables)), summary.empty, repr(summary.entries),
                         repr(summary.table_shape)) for key, summary in state.maps.items()))
    return (tuple(sorted(state.status.items())), tuple(sorted(state.uncertain)), tuple(sorted(state.kind.items())),
            tuple(sorted((region, tuple(sorted(owner))) for region, owner in state.owner.items())), tuple(sorted(state.extent.items())), tuple(sorted(state.allocation_providers.items())), tuple(sorted(state.allocation_lengths.items())),
            tuple(sorted(state.reviewed_backings)), tuple(sorted(state.word_contents.items())), tuple(sorted(state.byte_contents.items())), tuple(sorted(state.generation.items())),
            tuple(sorted(state.assumptions.items())) if soft else (),
            tuple(sorted(state.byte_regions)), tuple(sorted((k, repr(v)) for k, v in state.arena_slots.items())),
            tuple(sorted(state.ambiguous_arenas)), state.flow, canonical(state.result, cache),
            tuple(sorted((place_key(k), canonical(v, cache)) for k, v in state.memory.items())), tuple(sorted((k, canonical(v, cache)) for k, v in state.env.items())),
            tuple(sorted((token_key(k), v) for k, v in state.suspended.items())), frames, maps,
            tuple(sorted((tuple(sorted(place_key(item) for item in key)), repr(count), repr(capacity)) for key, (count, capacity) in state.lists.items())),
            tuple(sorted((tuple(sorted(place_key(item) for item in key)), region) for key, region in state.list_storage.items())),
            state.trace)


FALLIBLE_EFFECTS = frozenset(('allocate-one', 'allocate-many', 'allocate-slice', 'list-byte-append', 'list-grow', 'list-append', 'list-add', 'intern-names-grow', 'intern-chunks-append',
                              'key-table-put', 'sqlite-open', 'sqlite-prepare',
                              'sqlite-column'))


def error_union_call(node: Instruction) -> bool:
    if node.operands is not None:
        return node.result_type is not None and '!' in node.result_type
    signature = parts(node.text)[0].rsplit(", (function ", 1)[0]
    return '!' in signature.rsplit(') ', 1)[-1]


SOURCE_TAGS = frozenset(('alloc', 'ret_ptr', 'load', 'store', 'store_safe', 'ptr_elem_val', 'slice_elem_val',
                         'call', 'call_never_tail', 'call_always_tail', 'call_never_inline', 'ret_load',
                         'memcpy', 'memmove', 'memset', 'memset_safe'))


SCALAR_TAGS = frozenset('add add_safe sub sub_safe mul mul_safe div div_floor div_trunc div_exact rem mod cmp_eq cmp_neq cmp_lt cmp_lte cmp_gt cmp_gte cmp_lte_errors_len bool_not not and or xor bit_and bit_or shl shl_exact shr min max add_wrap sub_wrap mul_wrap add_sat sub_sat shl_sat abs clz ctz popcount byte_swap bit_reverse int_cast fpext reduce get_union_tag is_named_enum_value tag_name error_name int_from_error error_from_int error_set_has_value ret_addr is_null is_non_null is_err is_non_err unwrap_errunion_err wrap_errunion_err err_name int_from_bool slice_len breakpoint fence'.split())


if __package__:
    from . import summary_apply, summary_infer
else:
    import summary_apply
    import summary_infer
