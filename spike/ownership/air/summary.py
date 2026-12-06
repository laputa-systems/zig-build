import dataclasses
import hashlib
import json
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

SCHEMA = 'ownership-summary/1'
DEPTH_LIMIT = 3
FOOTPRINT_LIMIT = 64

type Certainty = Literal['must', 'may']
type Extent = Literal['one', 'many']
type ExitKind = Literal['normal', 'error', 'unknown', 'noreturn']
type Location = (tuple[int, int] | tuple[int, int, str] | tuple[int, int, str, str]
                 | tuple[int, int, str, str, int, int])

CERTAINTIES = ('must', 'may')
EXTENTS = ('one', 'many')
EXIT_KINDS = ('normal', 'error', 'unknown', 'noreturn')
RULES = ('R1', 'R2', 'R3', 'R4', 'R5', 'R6')
SENSITIVITY_KINDS = ('constant', 'length', 'provider', 'container', 'liveness')
TRUST_LEVELS = ('trusted', 'checked')
ANY_ERROR = 'any'
HEX = frozenset('0123456789abcdef')


class SummaryError(ValueError):
    pass


def require(condition: bool, message: str):
    if not condition:
        raise SummaryError(message)


def is_int(value: object) -> bool:
    return type(value) is int


def is_name(value: object) -> bool:
    return type(value) is str and value != ''


def is_digest(value: object) -> bool:
    return type(value) is str and len(value) == 64 and set(value) <= HEX


def check_location(at: object, what: str):
    shapes = {2: (int, int), 3: (int, int, str), 4: (int, int, str, str), 6: (int, int, str, str, int, int)}
    require(type(at) is tuple and len(at) in shapes, f'{what}: location must be a tuple of 2, 3, 4 or 6 items')
    require(all(type(item) is kind and (kind is str or item >= 0) for item, kind in zip(at, shapes[len(at)])),
            f'{what}: location {at!r} has the wrong item types')


def check_members(values: object, kinds: tuple[type, ...], what: str, container: type = frozenset):
    require(type(values) is container, f'{what} must be a {container.__name__}')
    require(all(isinstance(value, kinds) for value in values), f'{what} holds a value of the wrong type')


@dataclass(frozen=True)
class Param:
    index: int

    def __post_init__(self):
        require(is_int(self.index) and self.index >= 0, 'param root needs a non-negative index')


@dataclass(frozen=True)
class Global:
    id: str

    def __post_init__(self):
        require(is_name(self.id), 'global root needs a non-empty id')


@dataclass(frozen=True)
class Result:
    pass


type Root = Param | Global | Result


@dataclass(frozen=True)
class Field:
    index: int

    def __post_init__(self):
        require(is_int(self.index) and self.index >= 0, 'field step needs a non-negative index')


@dataclass(frozen=True)
class Elem:
    index: int | None

    def __post_init__(self):
        require(self.index is None or (is_int(self.index) and self.index >= 0), 'elem step needs a non-negative index or None')


@dataclass(frozen=True)
class Slice:
    part: Literal['ptr', 'len']

    def __post_init__(self):
        require(self.part in ('ptr', 'len'), 'slice step is ptr or len')


@dataclass(frozen=True)
class Deref:
    pass


type Step = Field | Elem | Slice | Deref


@dataclass(frozen=True)
class Path:
    root: Root
    steps: tuple[Step, ...] = ()
    family: bool = False

    def __post_init__(self):
        require(isinstance(self.root, (Param, Global, Result)), 'path root must be Param, Global or Result')
        check_members(self.steps, (Field, Elem, Slice, Deref), 'path steps', tuple)
        require(type(self.family) is bool, 'path family must be a bool')
        require(self.depth() <= DEPTH_LIMIT, f'path depth {self.depth()} exceeds {DEPTH_LIMIT}')
        require(Slice('len') not in self.steps[:-1], 'slice len must be the last step')

    def depth(self) -> int:
        return sum(1 for step in self.steps if isinstance(step, Deref))

    def loaded(self) -> tuple[Path, ...]:
        return tuple(Path(self.root, self.steps[:i]) for i, step in enumerate(self.steps) if isinstance(step, Deref))

    def base(self) -> tuple[Root, tuple[Step, ...]]:
        last = max((i for i, step in enumerate(self.steps) if isinstance(step, Deref)), default=-1)
        return self.root, self.steps[:last + 1]


@dataclass(frozen=True)
class Int:
    value: int

    def __post_init__(self):
        require(is_int(self.value), 'int constant must be an int')


@dataclass(frozen=True)
class Bool:
    value: bool

    def __post_init__(self):
        require(type(self.value) is bool, 'bool constant must be a bool')


@dataclass(frozen=True)
class Null:
    pass


@dataclass(frozen=True)
class Address:
    path: Path

    def __post_init__(self):
        require(isinstance(self.path, Path), 'address needs a path')


@dataclass(frozen=True)
class Fresh:
    site: str

    def __post_init__(self):
        require(is_name(self.site), 'fresh needs a site')


@dataclass(frozen=True)
class Poison:
    pass


type Atom = Address | Fresh | Int | Bool | Null | Poison


@dataclass(frozen=True)
class ValueExpr:
    atoms: frozenset[Atom] = frozenset()

    def __post_init__(self):
        check_members(self.atoms, (Address, Fresh, Int, Bool, Null, Poison), 'value atoms')

    def covers(self, other: ValueExpr) -> bool:
        return Poison() in self.atoms or self.atoms >= other.atoms


@dataclass(frozen=True)
class Provider:
    path: Path

    def __post_init__(self):
        require(isinstance(self.path, Path) and isinstance(self.path.root, (Param, Global)), 'provider path must start at a param or global')


@dataclass(frozen=True)
class LenConst:
    value: int

    def __post_init__(self):
        require(is_int(self.value) and self.value >= 0, 'length constant must be a non-negative int')


@dataclass(frozen=True)
class LenOf:
    path: Path

    def __post_init__(self):
        require(isinstance(self.path, Path) and isinstance(self.path.root, Param), 'length path must start at a param')


@dataclass(frozen=True)
class LenUnknown:
    pass


type Length = LenConst | LenOf | LenUnknown


def check_certainty(certainty: object):
    require(certainty in CERTAINTIES, 'certainty is must or may')


@dataclass(frozen=True)
class Use:
    path: Path
    write: bool
    certainty: Certainty
    at: Location

    def __post_init__(self):
        require(isinstance(self.path, Path) and type(self.write) is bool, 'use needs a path and a write flag')
        check_certainty(self.certainty)
        check_location(self.at, 'use')


@dataclass(frozen=True)
class Free:
    path: Path
    provider: Provider
    extent: Extent
    certainty: Certainty
    at: Location

    def __post_init__(self):
        require(isinstance(self.path, Path) and isinstance(self.provider, Provider), 'free needs a path and a provider')
        require(self.extent in EXTENTS, 'free extent is one or many')
        check_certainty(self.certainty)
        check_location(self.at, 'free')


@dataclass(frozen=True)
class Invalidate:
    path: Path
    certainty: Certainty
    at: Location

    def __post_init__(self):
        require(isinstance(self.path, Path), 'invalidate needs a path')
        check_certainty(self.certainty)
        check_location(self.at, 'invalidate')


@dataclass(frozen=True)
class Alloc:
    site: str
    provider: Provider
    extent: Extent
    length: Length
    certainty: Certainty
    at: Location

    def __post_init__(self):
        require(is_name(self.site) and isinstance(self.provider, Provider), 'alloc needs a site and a provider')
        require(self.extent in EXTENTS, 'alloc extent is one or many')
        require(isinstance(self.length, (LenConst, LenOf, LenUnknown)), 'alloc needs a length expression')
        check_certainty(self.certainty)
        check_location(self.at, 'alloc')


@dataclass(frozen=True)
class Store:
    dst: Path
    value: ValueExpr
    certainty: Certainty
    at: Location

    def __post_init__(self):
        require(isinstance(self.dst, Path) and isinstance(self.value, ValueExpr), 'store needs a path and a value')
        check_certainty(self.certainty)
        check_location(self.at, 'store')


@dataclass(frozen=True)
class Call:
    callee: Path
    args: tuple[ValueExpr, ...]
    certainty: Certainty
    at: Location

    def __post_init__(self):
        require(isinstance(self.callee, Path), 'call needs a callee path')
        check_members(self.args, (ValueExpr,), 'call args', tuple)
        check_certainty(self.certainty)
        check_location(self.at, 'call')


@dataclass(frozen=True)
class Diag:
    rule: str
    borrow: Location
    invalidated: Location
    use: Location
    certainty: Certainty

    def __post_init__(self):
        require(self.rule in RULES, f'diag rule {self.rule!r} is not one of {RULES}')
        for name in ('borrow', 'invalidated', 'use'):
            check_location(getattr(self, name), 'diag ' + name)
        check_certainty(self.certainty)


@dataclass(frozen=True)
class Unproven:
    reason: str
    at: Location | None

    def __post_init__(self):
        require(is_name(self.reason), 'unproven needs a reason')
        if self.at is not None:
            check_location(self.at, 'unproven')


@dataclass(frozen=True)
class Trust:
    ids: frozenset[str]

    def __post_init__(self):
        check_members(self.ids, (str,), 'trust ids')
        require(self.ids and all(is_name(item) for item in self.ids), 'trust needs non-empty ids')


type Event = Use | Free | Invalidate | Alloc | Store | Call | Diag | Unproven | Trust
EVENT_TYPES = (Use, Free, Invalidate, Alloc, Store, Call, Diag, Unproven, Trust)
CERTAIN_TYPES = (Use, Free, Invalidate, Alloc, Store, Call, Diag)
BARRIER_TYPES = (Free, Invalidate, Call, Store)


@dataclass(frozen=True)
class Ordered:
    events: tuple[Event, ...] = ()

    def __post_init__(self):
        check_members(self.events, EVENT_TYPES, 'ordered events', tuple)


@dataclass(frozen=True)
class Footprint:
    events: frozenset[Event] = frozenset()

    def __post_init__(self):
        check_members(self.events, EVENT_TYPES, 'footprint events')


type Effects = Ordered | Footprint


@dataclass(frozen=True)
class Eq:
    subject: Path
    value: Int | Bool

    def __post_init__(self):
        check_subject(self.subject)
        require(isinstance(self.value, (Int, Bool)), 'eq compares with an Int or Bool')


@dataclass(frozen=True)
class IsNull:
    subject: Path
    null: bool

    def __post_init__(self):
        check_subject(self.subject)
        require(type(self.null) is bool, 'is-null needs a bool')


@dataclass(frozen=True)
class HasTag:
    subject: Path
    tag: int

    def __post_init__(self):
        check_subject(self.subject)
        require(is_int(self.tag) and self.tag >= 0, 'tag must be a non-negative int')


@dataclass(frozen=True)
class CalleeError:
    site: str
    error: str | None

    def __post_init__(self):
        require(is_name(self.site), 'callee-error needs a call site')
        require(self.error is None or is_name(self.error), 'callee-error names an error or None for success')


def check_subject(subject: object):
    require(isinstance(subject, Path) and isinstance(subject.root, Param) and not subject.family,
            'guard subject must be a non-family path from a param')


type Predicate = Eq | IsNull | HasTag | CalleeError
PREDICATE_TYPES = (Eq, IsNull, HasTag, CalleeError)


@dataclass(frozen=True)
class Exit:
    kind: ExitKind
    guard: frozenset[Predicate]
    result: ValueExpr
    effects: Effects
    errors: frozenset[str] | Literal['any'] = frozenset()

    def __post_init__(self):
        require(self.kind in EXIT_KINDS, f'exit kind {self.kind!r} is not one of {EXIT_KINDS}')
        check_members(self.guard, PREDICATE_TYPES, 'guard')
        require(isinstance(self.result, ValueExpr), 'exit result must be a ValueExpr')
        require(isinstance(self.effects, (Ordered, Footprint)), 'exit effects must be Ordered or Footprint')
        if self.kind == 'error':
            require(self.errors == ANY_ERROR or (type(self.errors) is frozenset and self.errors
                                                 and all(is_name(name) for name in self.errors)),
                    'an error exit names a non-empty error set or any')
        else:
            require(self.errors == frozenset(), 'only an error exit has errors')


@dataclass(frozen=True)
class Sensitivity:
    kind: Literal['constant', 'length', 'provider', 'container', 'liveness']
    path: Path

    def __post_init__(self):
        require(self.kind in SENSITIVITY_KINDS, f'sensitivity kind is one of {SENSITIVITY_KINDS}')
        require(isinstance(self.path, Path) and isinstance(self.path.root, (Param, Global)) and not self.path.family,
                'sensitive input must be a non-family path from a param or global')


@dataclass(frozen=True)
class Dependency:
    instance: str
    digest: str

    def __post_init__(self):
        require(is_name(self.instance) and is_digest(self.digest), 'dependency needs an instance and a sha256 hex digest')


@dataclass(frozen=True)
class Binding:
    source: str
    qualified_name: str
    signatures: frozenset[str]
    declaration_sha256: str
    target: str

    def __post_init__(self):
        require(is_name(self.source) and is_name(self.qualified_name) and is_name(self.target), 'binding needs source, qualified name and target')
        check_members(self.signatures, (str,), 'binding signatures')
        require(self.signatures and all(is_name(item) for item in self.signatures), 'binding needs signatures')
        require(is_digest(self.declaration_sha256), 'binding needs a sha256 hex declaration digest')


@dataclass(frozen=True)
class Inferred:
    pass


@dataclass(frozen=True)
class Declared:
    trust: Literal['trusted', 'checked']
    binding: Binding

    def __post_init__(self):
        require(self.trust in TRUST_LEVELS and isinstance(self.binding, Binding), 'declared provenance needs a trust level and a binding')


type Provenance = Inferred | Declared


@dataclass(frozen=True)
class Summary:
    parameters: int
    exits: frozenset[Exit]
    sensitivity: frozenset[Sensitivity] = frozenset()
    dependencies: frozenset[Dependency] = frozenset()
    provenance: Provenance = Inferred()

    def __post_init__(self):
        require(is_int(self.parameters) and self.parameters >= 0, 'parameters must be a non-negative int')
        check_members(self.exits, (Exit,), 'exits')
        kinds = [exit.kind for exit in self.exits]
        require(len(kinds) == len(set(kinds)), 'at most one exit per kind')
        check_members(self.sensitivity, (Sensitivity,), 'sensitivity')
        check_members(self.dependencies, (Dependency,), 'dependencies')
        require(isinstance(self.provenance, (Inferred, Declared)), 'provenance must be Inferred or Declared')
        for path in summary_paths(self):
            if isinstance(path.root, Param):
                require(path.root.index < self.parameters, f'param {path.root.index} out of range for {self.parameters} parameters')

    def exit(self, kind: ExitKind) -> Exit | None:
        return next((exit for exit in self.exits if exit.kind == kind), None)


def value_paths(value: ValueExpr) -> Iterable[Path]:
    return (atom.path for atom in value.atoms if isinstance(atom, Address))


def event_paths(event: Event) -> tuple[Path, ...]:
    match event:
        case Use(path=path) | Invalidate(path=path):
            return (path,)
        case Free(path=path, provider=provider):
            return path, provider.path
        case Alloc(provider=provider, length=length):
            return (provider.path,) + ((length.path,) if isinstance(length, LenOf) else ())
        case Store(dst=dst, value=value):
            return (dst, *sorted(value_paths(value), key=path_key))
        case Call(callee=callee, args=args):
            return (callee, *(path for arg in args for path in sorted(value_paths(arg), key=path_key)))
    return ()


def summary_paths(summary: Summary) -> Iterable[Path]:
    for exit in summary.exits:
        yield from value_paths(exit.result)
        for predicate in exit.guard:
            if not isinstance(predicate, CalleeError):
                yield predicate.subject
        for event in exit.effects.events:
            yield from event_paths(event)
    for item in summary.sensitivity:
        yield item.path


def encode_root(root: Root) -> object:
    match root:
        case Param(index):
            return {'param': index}
        case Global(id):
            return {'global': id}
    return 'result'


def encode_step(step: Step) -> object:
    match step:
        case Field(index):
            return {'field': index}
        case Elem(index):
            return {'elem': index}
        case Slice(part):
            return {'slice': part}
    return 'deref'


def encode_path(path: Path) -> dict:
    return {'root': encode_root(path.root), 'steps': [encode_step(step) for step in path.steps], 'family': path.family}


def encode_atom(atom: Atom) -> object:
    match atom:
        case Address(path):
            return {'address': encode_path(path)}
        case Fresh(site):
            return {'fresh': site}
        case Int(value):
            return {'int': value}
        case Bool(value):
            return {'bool': value}
        case Null():
            return 'null'
    return 'poison'


def encode_value(value: ValueExpr) -> list:
    return canonical_set(encode_atom(atom) for atom in value.atoms)


def encode_length(length: Length) -> object:
    match length:
        case LenConst(value):
            return {'const': value}
        case LenOf(path):
            return {'of': encode_path(path)}
    return 'unknown'


def encode_event(event: Event) -> dict:
    match event:
        case Use(path, write, certainty, at):
            return {'event': 'use', 'path': encode_path(path), 'write': write, 'certainty': certainty, 'at': list(at)}
        case Free(path, provider, extent, certainty, at):
            return {'event': 'free', 'path': encode_path(path), 'provider': encode_path(provider.path), 'extent': extent,
                    'certainty': certainty, 'at': list(at)}
        case Invalidate(path, certainty, at):
            return {'event': 'invalidate', 'path': encode_path(path), 'certainty': certainty, 'at': list(at)}
        case Alloc(site, provider, extent, length, certainty, at):
            return {'event': 'alloc', 'site': site, 'provider': encode_path(provider.path), 'extent': extent,
                    'length': encode_length(length), 'certainty': certainty, 'at': list(at)}
        case Store(dst, value, certainty, at):
            return {'event': 'store', 'dst': encode_path(dst), 'value': encode_value(value), 'certainty': certainty, 'at': list(at)}
        case Call(callee, args, certainty, at):
            return {'event': 'call', 'callee': encode_path(callee), 'args': [encode_value(arg) for arg in args],
                    'certainty': certainty, 'at': list(at)}
        case Diag(rule, borrow, invalidated, use, certainty):
            return {'event': 'diag', 'rule': rule, 'borrow': list(borrow), 'invalidated': list(invalidated), 'use': list(use),
                    'certainty': certainty}
        case Unproven(reason, at):
            return {'event': 'unproven', 'reason': reason, 'at': None if at is None else list(at)}
        case Trust(ids):
            return {'event': 'trust', 'ids': sorted(ids)}
    raise SummaryError(f'not an event: {event!r}')


def encode_predicate(predicate: Predicate) -> dict:
    match predicate:
        case Eq(subject, value):
            return {'predicate': 'eq', 'subject': encode_path(subject), 'value': encode_atom(value)}
        case IsNull(subject, null):
            return {'predicate': 'null', 'subject': encode_path(subject), 'null': null}
        case HasTag(subject, tag):
            return {'predicate': 'tag', 'subject': encode_path(subject), 'tag': tag}
        case CalleeError(site, error):
            return {'predicate': 'callee-error', 'site': site, 'error': error}
    raise SummaryError(f'not a predicate: {predicate!r}')


def encode_exit(exit: Exit) -> dict:
    out = {'kind': exit.kind, 'guard': canonical_set(encode_predicate(p) for p in exit.guard), 'result': encode_value(exit.result)}
    if isinstance(exit.effects, Ordered):
        out['ordered'] = [encode_event(event) for event in exit.effects.events]
    else:
        out['footprint'] = canonical_set(encode_event(event) for event in exit.effects.events)
    if exit.kind == 'error':
        out['errors'] = ANY_ERROR if exit.errors == ANY_ERROR else sorted(exit.errors)
    return out


def encode_provenance(provenance: Provenance) -> dict:
    if isinstance(provenance, Inferred):
        return {'kind': 'inferred'}
    binding = provenance.binding
    return {'kind': 'declared-' + provenance.trust,
            'binding': {'source': binding.source, 'qualified_name': binding.qualified_name, 'signatures': sorted(binding.signatures),
                        'declaration_sha256': binding.declaration_sha256, 'target': binding.target}}


def to_json(summary: Summary) -> dict:
    return {'schema': SCHEMA, 'parameters': summary.parameters,
            'exits': canonical_set(encode_exit(exit) for exit in summary.exits),
            'sensitivity': canonical_set({'kind': item.kind, 'path': encode_path(item.path)} for item in summary.sensitivity),
            'dependencies': canonical_set({'instance': item.instance, 'digest': item.digest} for item in summary.dependencies),
            'provenance': encode_provenance(summary.provenance)}


def canonical_text(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)


def canonical_set(items: Iterable[object]) -> list:
    return sorted(items, key=canonical_text)


def canonical_bytes(summary: Summary) -> bytes:
    return canonical_text(to_json(summary)).encode('ascii')


def digest(summary: Summary) -> str:
    return hashlib.sha256(canonical_bytes(summary)).hexdigest()


def path_key(path: Path) -> str:
    return canonical_text(encode_path(path))


def event_key(event: Event) -> str:
    return canonical_text(encode_event(event))


def fields(obj: object, required: set[str], what: str) -> dict:
    require(type(obj) is dict, f'{what} must be an object')
    require(set(obj) == required, f'{what} has fields {sorted(obj)}, expected {sorted(required)}')
    return obj


def one_key(obj: object, choices: set[str], what: str) -> tuple[str, object]:
    require(type(obj) is dict and len(obj) == 1 and next(iter(obj)) in choices, f'{what} must be one of {sorted(choices)}')
    return next(iter(obj.items()))


def decode_list(obj: object, what: str) -> list:
    require(type(obj) is list, f'{what} must be a list')
    return obj


def decode_set(obj: object, decode: Callable[[object], object], what: str) -> frozenset:
    items = [decode(item) for item in decode_list(obj, what)]
    result = frozenset(items)
    require(len(result) == len(items), f'{what} has a duplicate entry')
    return result


def decode_int(obj: object, what: str) -> int:
    require(is_int(obj), f'{what} must be an int')
    return obj


def decode_str(obj: object, what: str) -> str:
    require(type(obj) is str, f'{what} must be a string')
    return obj


def decode_bool(obj: object, what: str) -> bool:
    require(type(obj) is bool, f'{what} must be a bool')
    return obj


def decode_root(obj: object) -> Root:
    if obj == 'result':
        return Result()
    key, value = one_key(obj, {'param', 'global'}, 'root')
    return Param(decode_int(value, 'param root')) if key == 'param' else Global(decode_str(value, 'global root'))


def decode_step(obj: object) -> Step:
    if obj == 'deref':
        return Deref()
    key, value = one_key(obj, {'field', 'elem', 'slice'}, 'step')
    if key == 'field':
        return Field(decode_int(value, 'field step'))
    if key == 'elem':
        return Elem(None if value is None else decode_int(value, 'elem step'))
    return Slice(decode_str(value, 'slice step'))


def decode_path(obj: object) -> Path:
    obj = fields(obj, {'root', 'steps', 'family'}, 'path')
    return Path(decode_root(obj['root']), tuple(decode_step(step) for step in decode_list(obj['steps'], 'steps')),
                decode_bool(obj['family'], 'family'))


def decode_atom(obj: object) -> Atom:
    if obj == 'null':
        return Null()
    if obj == 'poison':
        return Poison()
    key, value = one_key(obj, {'address', 'fresh', 'int', 'bool'}, 'value atom')
    match key:
        case 'address':
            return Address(decode_path(value))
        case 'fresh':
            return Fresh(decode_str(value, 'fresh site'))
        case 'int':
            return Int(decode_int(value, 'int constant'))
    return Bool(decode_bool(value, 'bool constant'))


def decode_value(obj: object) -> ValueExpr:
    return ValueExpr(decode_set(obj, decode_atom, 'value'))


def decode_length(obj: object) -> Length:
    if obj == 'unknown':
        return LenUnknown()
    key, value = one_key(obj, {'const', 'of'}, 'length')
    return LenConst(decode_int(value, 'length constant')) if key == 'const' else LenOf(decode_path(value))


def decode_location(obj: object) -> Location:
    return tuple(decode_list(obj, 'location'))


EVENT_FIELDS = {
    'use': {'path', 'write', 'certainty', 'at'},
    'free': {'path', 'provider', 'extent', 'certainty', 'at'},
    'invalidate': {'path', 'certainty', 'at'},
    'alloc': {'site', 'provider', 'extent', 'length', 'certainty', 'at'},
    'store': {'dst', 'value', 'certainty', 'at'},
    'call': {'callee', 'args', 'certainty', 'at'},
    'diag': {'rule', 'borrow', 'invalidated', 'use', 'certainty'},
    'unproven': {'reason', 'at'},
    'trust': {'ids'},
}


def decode_event(obj: object) -> Event:
    require(type(obj) is dict and type(obj.get('event')) is str and obj['event'] in EVENT_FIELDS, 'event needs a known event field')
    kind = obj['event']
    obj = fields(obj, EVENT_FIELDS[kind] | {'event'}, kind + ' event')
    match kind:
        case 'use':
            return Use(decode_path(obj['path']), decode_bool(obj['write'], 'write'), obj['certainty'], decode_location(obj['at']))
        case 'free':
            return Free(decode_path(obj['path']), Provider(decode_path(obj['provider'])), obj['extent'], obj['certainty'],
                        decode_location(obj['at']))
        case 'invalidate':
            return Invalidate(decode_path(obj['path']), obj['certainty'], decode_location(obj['at']))
        case 'alloc':
            return Alloc(decode_str(obj['site'], 'site'), Provider(decode_path(obj['provider'])), obj['extent'],
                         decode_length(obj['length']), obj['certainty'], decode_location(obj['at']))
        case 'store':
            return Store(decode_path(obj['dst']), decode_value(obj['value']), obj['certainty'], decode_location(obj['at']))
        case 'call':
            return Call(decode_path(obj['callee']), tuple(decode_value(arg) for arg in decode_list(obj['args'], 'args')),
                        obj['certainty'], decode_location(obj['at']))
        case 'diag':
            return Diag(obj['rule'], decode_location(obj['borrow']), decode_location(obj['invalidated']),
                        decode_location(obj['use']), obj['certainty'])
        case 'unproven':
            return Unproven(decode_str(obj['reason'], 'reason'), None if obj['at'] is None else decode_location(obj['at']))
    return Trust(decode_set(obj['ids'], lambda item: decode_str(item, 'trust id'), 'trust ids'))


PREDICATE_FIELDS = {
    'eq': {'subject', 'value'},
    'null': {'subject', 'null'},
    'tag': {'subject', 'tag'},
    'callee-error': {'site', 'error'},
}


def decode_predicate(obj: object) -> Predicate:
    require(type(obj) is dict and type(obj.get('predicate')) is str and obj['predicate'] in PREDICATE_FIELDS,
            'predicate needs a known predicate field')
    kind = obj['predicate']
    obj = fields(obj, PREDICATE_FIELDS[kind] | {'predicate'}, kind + ' predicate')
    match kind:
        case 'eq':
            value = decode_atom(obj['value'])
            require(isinstance(value, (Int, Bool)), 'eq compares with an int or bool')
            return Eq(decode_path(obj['subject']), value)
        case 'null':
            return IsNull(decode_path(obj['subject']), decode_bool(obj['null'], 'null'))
        case 'tag':
            return HasTag(decode_path(obj['subject']), decode_int(obj['tag'], 'tag'))
    return CalleeError(decode_str(obj['site'], 'site'), None if obj['error'] is None else decode_str(obj['error'], 'error'))


def decode_exit(obj: object) -> Exit:
    require(type(obj) is dict, 'exit must be an object')
    effects_key = 'ordered' if 'ordered' in obj else 'footprint'
    required = {'kind', 'guard', 'result', effects_key} | ({'errors'} if obj.get('kind') == 'error' else set())
    obj = fields(obj, required, 'exit')
    if effects_key == 'ordered':
        effects = Ordered(tuple(decode_event(event) for event in decode_list(obj['ordered'], 'ordered')))
    else:
        effects = Footprint(decode_set(obj['footprint'], decode_event, 'footprint'))
    errors = frozenset()
    if obj['kind'] == 'error':
        errors = ANY_ERROR if obj['errors'] == ANY_ERROR else decode_set(obj['errors'], lambda item: decode_str(item, 'error name'), 'errors')
    return Exit(obj['kind'], decode_set(obj['guard'], decode_predicate, 'guard'), decode_value(obj['result']), effects, errors)


def decode_provenance(obj: object) -> Provenance:
    require(type(obj) is dict, 'provenance must be an object')
    if obj.get('kind') == 'inferred':
        fields(obj, {'kind'}, 'provenance')
        return Inferred()
    obj = fields(obj, {'kind', 'binding'}, 'provenance')
    require(obj['kind'] in ('declared-trusted', 'declared-checked'), 'provenance kind is inferred, declared-trusted or declared-checked')
    binding = fields(obj['binding'], {'source', 'qualified_name', 'signatures', 'declaration_sha256', 'target'}, 'binding')
    return Declared(obj['kind'].removeprefix('declared-'), Binding(
        decode_str(binding['source'], 'source'), decode_str(binding['qualified_name'], 'qualified name'),
        decode_set(binding['signatures'], lambda item: decode_str(item, 'signature'), 'signatures'),
        decode_str(binding['declaration_sha256'], 'declaration sha256'), decode_str(binding['target'], 'target')))


def from_json(obj: object) -> Summary:
    obj = fields(obj, {'schema', 'parameters', 'exits', 'sensitivity', 'dependencies', 'provenance'}, 'summary')
    require(obj['schema'] == SCHEMA, f'schema must be {SCHEMA}')

    def sensitivity(item: object) -> Sensitivity:
        item = fields(item, {'kind', 'path'}, 'sensitivity')
        return Sensitivity(item['kind'], decode_path(item['path']))

    def dependency(item: object) -> Dependency:
        item = fields(item, {'instance', 'digest'}, 'dependency')
        return Dependency(decode_str(item['instance'], 'instance'), decode_str(item['digest'], 'digest'))

    return Summary(decode_int(obj['parameters'], 'parameters'), decode_set(obj['exits'], decode_exit, 'exits'),
                   decode_set(obj['sensitivity'], sensitivity, 'sensitivity'),
                   decode_set(obj['dependencies'], dependency, 'dependencies'), decode_provenance(obj['provenance']))


def parse(text: str | bytes) -> Summary:
    def unique(pairs: list[tuple[str, object]]) -> dict:
        result = dict(pairs)
        require(len(result) == len(pairs), 'duplicate object key')
        return result

    def reject(token: str):
        raise SummaryError(f'non-finite number {token}')

    def no_float(token: str):
        raise SummaryError(f'non-integer number {token}')

    try:
        obj = json.loads(text, object_pairs_hook=unique, parse_constant=reject, parse_float=no_float)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise SummaryError(f'not JSON: {error}') from error
    return from_json(obj)


def with_certainty(event: Event, certainty: Certainty) -> Event:
    return dataclasses.replace(event, certainty=certainty) if isinstance(event, CERTAIN_TYPES) else event


def is_barrier(event: Event) -> bool:
    return isinstance(event, BARRIER_TYPES) or (isinstance(event, Use) and event.write)


def normalize_effects(effects: Effects) -> Effects:
    if isinstance(effects, Footprint):
        return effects
    kept = []
    seen = set()
    for event in effects.events:
        if is_barrier(event):
            seen.clear()
        elif isinstance(event, Use):
            if event in seen:
                continue
            seen.add(event)
        kept.append(event)
    if len(kept) > FOOTPRINT_LIMIT:
        return Footprint(frozenset(kept))
    return Ordered(tuple(kept))


def normalize(summary: Summary) -> Summary:
    return dataclasses.replace(summary, exits=frozenset(dataclasses.replace(exit, effects=normalize_effects(exit.effects))
                                                        for exit in summary.exits))


def joined_certainty(left: Certainty, right: Certainty) -> Certainty:
    return 'must' if left == right == 'must' else 'may'


def join_footprints(left: frozenset[Event], right: frozenset[Event]) -> Footprint:
    return Footprint(frozenset(event if event in left and event in right else with_certainty(event, 'may') for event in left | right))


def join_ordered(left: tuple[Event, ...], right: tuple[Event, ...]) -> Ordered:
    lkeys = [with_certainty(event, 'must') for event in left]
    rkeys = [with_certainty(event, 'must') for event in right]
    n, m = len(left), len(right)
    table = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            table[i][j] = table[i + 1][j + 1] + 1 if lkeys[i] == rkeys[j] else max(table[i + 1][j], table[i][j + 1])
    merged: list[Event] = []
    only_left: list[Event] = []
    only_right: list[Event] = []

    def flush():
        merged.extend(with_certainty(event, 'may') for event in only_left + only_right)
        only_left.clear()
        only_right.clear()

    i = j = 0
    while i < n and j < m:
        if lkeys[i] == rkeys[j]:
            flush()
            merged.append(with_certainty(lkeys[i], joined_certainty(getattr(left[i], 'certainty', 'must'), getattr(right[j], 'certainty', 'must'))))
            i += 1
            j += 1
        elif table[i + 1][j] >= table[i][j + 1]:
            only_left.append(left[i])
            i += 1
        else:
            only_right.append(right[j])
            j += 1
    only_left.extend(left[i:])
    only_right.extend(right[j:])
    flush()
    return Ordered(tuple(merged))


def join_exit(left: Exit, right: Exit) -> Exit:
    require(left.kind == right.kind, 'exits of different kinds never join')
    left, right = sorted((left, right), key=lambda exit: canonical_text(encode_exit(exit)))
    errors = left.errors
    if left.kind == 'error':
        errors = ANY_ERROR if ANY_ERROR in (left.errors, right.errors) else left.errors | right.errors
    if isinstance(left.effects, Ordered) and isinstance(right.effects, Ordered):
        effects = join_ordered(left.effects.events, right.effects.events)
    else:
        effects = join_footprints(frozenset(left.effects.events), frozenset(right.effects.events))
    return Exit(left.kind, left.guard & right.guard, ValueExpr(left.result.atoms | right.result.atoms), normalize_effects(effects), errors)


def join(left: Summary, right: Summary) -> Summary:
    require(left.parameters == right.parameters, 'joined summaries need the same parameter count')
    require(left.provenance == right.provenance, 'joined summaries need the same provenance')
    left, right = normalize(left), normalize(right)
    exits = []
    for kind in EXIT_KINDS:
        pair = [exit for exit in (left.exit(kind), right.exit(kind)) if exit is not None]
        if len(pair) == 2:
            exits.append(join_exit(*pair))
        elif pair:
            exits.append(pair[0])
    return Summary(left.parameters, frozenset(exits), left.sensitivity | right.sensitivity,
                   left.dependencies | right.dependencies, left.provenance)


def event_covers(wide: Event, narrow: Event, wide_key: Event, narrow_key: Event) -> bool:
    if type(wide) is not type(narrow):
        return False
    if isinstance(wide, CERTAIN_TYPES) and wide.certainty == 'must' and narrow.certainty == 'may':
        return False
    if isinstance(wide, Store):
        return wide.dst == narrow.dst and wide.at == narrow.at and wide.value.covers(narrow.value)
    if isinstance(wide, Call):
        return (wide.callee == narrow.callee and wide.at == narrow.at and len(wide.args) == len(narrow.args)
                and all(a.covers(b) for a, b in zip(wide.args, narrow.args)))
    return wide_key == narrow_key


def conservative_extra(event: Event) -> bool:
    if isinstance(event, (Use, Diag, Alloc, Unproven, Trust)):
        return True
    return event.certainty == 'may'


def effects_cover(wide: Effects, narrow: Effects) -> bool:
    if isinstance(narrow, Footprint) and isinstance(wide, Ordered):
        return False
    a, b = tuple(wide.events), tuple(narrow.events)
    akeys = [with_certainty(event, 'must') for event in a]
    bkeys = [with_certainty(event, 'must') for event in b]
    covered = [[event_covers(a[i], b[j], akeys[i], bkeys[j]) for j in range(len(b))] for i in range(len(a))]
    if isinstance(wide, Footprint):
        return (all(any(covered[i][j] for i in range(len(a))) for j in range(len(b)))
                and all(conservative_extra(a[i]) or any(covered[i]) for i in range(len(a))))
    n, m = len(a), len(b)
    ok = [[False] * (m + 1) for _ in range(n + 1)]
    ok[n][m] = True
    for i in range(n - 1, -1, -1):
        ok[i][m] = ok[i + 1][m] and conservative_extra(a[i])
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            ok[i][j] = (conservative_extra(a[i]) and ok[i + 1][j]) or (covered[i][j] and ok[i + 1][j + 1])
    return ok[0][0]


def exit_covers(wide: Exit, narrow: Exit) -> bool:
    if wide.kind != narrow.kind:
        return False
    if wide.kind == 'error' and wide.errors != ANY_ERROR and (narrow.errors == ANY_ERROR or not wide.errors >= narrow.errors):
        return False
    return wide.guard <= narrow.guard and wide.result.covers(narrow.result) and effects_cover(wide.effects, narrow.effects)


def conservative(wide: Summary, narrow: Summary) -> bool:
    if wide.parameters != narrow.parameters or not wide.sensitivity >= narrow.sensitivity:
        return False
    wide, narrow = normalize(wide), normalize(narrow)
    for exit in narrow.exits:
        other = wide.exit(exit.kind)
        if other is None or not exit_covers(other, exit):
            return False
    return True


class Unknown:
    def __repr__(self) -> str:
        return 'UNKNOWN'


UNKNOWN = Unknown()


@dataclass(frozen=True)
class Place:
    token: Hashable
    steps: tuple[Step, ...] = ()
    family: bool = False


type Resolution = frozenset[Place] | Unknown
type Overlap = Literal['definite', 'possible', '']


@dataclass(frozen=True)
class NonNull:
    pass


@dataclass(frozen=True)
class Tag:
    value: int


type Fact = Int | Bool | Null | NonNull | Tag


class Actuals(Protocol):
    def root(self, root: Root) -> frozenset[Hashable] | Unknown: ...

    def deref(self, place: Place) -> frozenset[Hashable] | Unknown: ...

    def overlap(self, left: Place, right: Place) -> Overlap: ...

    def fact(self, subject: Path) -> Fact | Unknown: ...

    def callee_error(self, site: str) -> str | None | Unknown: ...

    def concrete(self, item: Sensitivity) -> bool: ...


def resolve(path: Path, actuals: Actuals, cache: dict[Path, Resolution]) -> Resolution:
    if path in cache:
        return cache[path]
    tokens = actuals.root(path.root)
    places: Resolution = UNKNOWN if tokens is UNKNOWN else frozenset(Place(token) for token in tokens)
    for step in path.steps:
        if places is UNKNOWN:
            break
        if isinstance(step, Deref):
            targets: set[Hashable] = set()
            for place in places:
                found = actuals.deref(place)
                if found is UNKNOWN:
                    places = UNKNOWN
                    break
                targets.update(found)
            else:
                places = frozenset(Place(token) for token in targets)
        else:
            places = frozenset(Place(place.token, place.steps + (step,)) for place in places)
    if path.family and places is not UNKNOWN:
        places = frozenset(dataclasses.replace(place, family=True) for place in places)
    cache[path] = places
    return places


@dataclass(frozen=True)
class SubstitutedEvent:
    event: Event
    places: tuple[tuple[Path, Resolution], ...]

    def resolution(self, path: Path) -> Resolution:
        return next(resolution for candidate, resolution in self.places if candidate == path)


def substitute(events: Iterable[Event], actuals: Actuals) -> tuple[SubstitutedEvent, ...]:
    cache: dict[Path, Resolution] = {}
    out = []
    for event in events:
        paths = []
        for path in event_paths(event):
            for needed in (*path.loaded(), path, *((family(path),) if isinstance(event, Call) else ())):
                if needed not in paths:
                    paths.append(needed)
        out.append(SubstitutedEvent(event, tuple((path, resolve(path, actuals, cache)) for path in paths)))
    return tuple(out)


def family(path: Path) -> Path:
    return dataclasses.replace(path, family=True)


def substitute_effects(effects: Effects, actuals: Actuals) -> tuple[SubstitutedEvent, ...]:
    if isinstance(effects, Ordered):
        return substitute(effects.events, actuals)
    return substitute(sorted(effects.events, key=event_key), actuals)


type Truth = bool | Unknown


def evaluate_predicate(predicate: Predicate, actuals: Actuals) -> Truth:
    if isinstance(predicate, CalleeError):
        outcome = actuals.callee_error(predicate.site)
        return UNKNOWN if outcome is UNKNOWN else outcome == predicate.error
    fact = actuals.fact(predicate.subject)
    if fact is UNKNOWN:
        return UNKNOWN
    match predicate:
        case Eq(value=value):
            require(type(fact) is type(value), f'eq on {predicate.subject!r} compares {value!r} with fact {fact!r}')
            return fact == value
        case IsNull(null=null):
            require(isinstance(fact, (Null, NonNull)), f'is-null on {predicate.subject!r} got fact {fact!r}')
            return isinstance(fact, Null) == null
        case HasTag(tag=tag):
            require(isinstance(fact, Tag), f'tag on {predicate.subject!r} got fact {fact!r}')
            return fact.value == tag
    raise SummaryError(f'not a predicate: {predicate!r}')


def evaluate_guard(guard: frozenset[Predicate], actuals: Actuals) -> Truth:
    values = [evaluate_predicate(predicate, actuals) for predicate in sorted(guard, key=lambda p: canonical_text(encode_predicate(p)))]
    if False in values:
        return False
    return True if all(value is True for value in values) else UNKNOWN


@dataclass(frozen=True)
class Role:
    path: Path
    resolution: Resolution
    callee_resolved: bool = True


def reads(item: SubstitutedEvent) -> list[Role]:
    event = item.event
    paths: list[Path] = [loaded for path in event_paths(event) for loaded in path.loaded()]
    match event:
        case Use(path=path, write=False):
            paths.append(path)
        case Free(provider=provider) | Alloc(provider=provider):
            paths.append(provider.path)
        case Call(callee=callee):
            paths.append(callee)
    if isinstance(event, Alloc) and isinstance(event.length, LenOf):
        paths.append(event.length.path)
    return [Role(path, item.resolution(path)) for path in paths]


def writes(item: SubstitutedEvent) -> list[Role]:
    match item.event:
        case Use(path=path, write=True) | Store(dst=path):
            return [Role(path, item.resolution(path))]
        case Call(args=args):
            return [Role(family(path), item.resolution(family(path)), callee_resolved=False)
                    for arg in args for path in sorted(value_paths(arg), key=path_key)]
    return []


def invalidations(item: SubstitutedEvent) -> list[Role]:
    match item.event:
        case Free(path=path) | Invalidate(path=path):
            return [Role(path, item.resolution(path))]
    return []


def stores(item: SubstitutedEvent) -> list[Role]:
    return [role for role in writes(item) if not isinstance(item.event, Use)]


def overlaps(left: Resolution, right: Resolution, actuals: Actuals) -> bool:
    if left is UNKNOWN or right is UNKNOWN:
        return True
    return any(actuals.overlap(a, b) != '' for a in left for b in right)


def aliased(store: Role, load: Role, actuals: Actuals) -> bool:
    if store.callee_resolved and load.callee_resolved and store.path.base() == load.path.base():
        return False
    return overlaps(store.resolution, load.resolution, actuals)


@dataclass(frozen=True)
class Applicable:
    exits: tuple[tuple[Exit, Truth, tuple[SubstitutedEvent, ...]], ...]


@dataclass(frozen=True)
class Fallback:
    reason: Literal['sensitivity', 'alias', 'strict', 'footprint']


def ordered_pairs(events: tuple[SubstitutedEvent, ...], ordered: bool) -> Iterable[tuple[SubstitutedEvent, SubstitutedEvent]]:
    for i, first in enumerate(events):
        for j, second in enumerate(events):
            if (j > i) if ordered else (j != i):
                yield first, second


def exit_fallback(effects: Effects, events: tuple[SubstitutedEvent, ...], actuals: Actuals, strict: bool) -> Fallback | None:
    ordered = isinstance(effects, Ordered)
    for first, second in ordered_pairs(events, ordered):
        if any(aliased(store, load, actuals) for store in stores(first) for load in reads(second)):
            return Fallback('alias')
    if strict:
        for first, second in ordered_pairs(events, ordered):
            for write in writes(first):
                for read in reads(second):
                    if (isinstance(write.path.root, Param) and isinstance(read.path.root, Param)
                            and write.path.root != read.path.root and overlaps(write.resolution, read.resolution, actuals)):
                        return Fallback('strict')
    if not ordered:
        for first in events:
            for second in events:
                used = reads(second) + writes(second)
                if any(overlaps(dead.resolution, live.resolution, actuals) for dead in invalidations(first) for live in used):
                    return Fallback('footprint')
    return None


def decided(item: Sensitivity, summary: Summary) -> bool:
    return any(not isinstance(predicate, CalleeError) and predicate.subject == item.path
               for exit in summary.exits for predicate in exit.guard)


def applicability(summary: Summary, actuals: Actuals, *, strict: bool) -> Applicable | Fallback:
    for item in sorted(summary.sensitivity, key=lambda s: canonical_text({'kind': s.kind, 'path': encode_path(s.path)})):
        if actuals.concrete(item) and not decided(item, summary):
            return Fallback('sensitivity')
    applied = []
    for kind in EXIT_KINDS:
        exit = summary.exit(kind)
        if exit is None:
            continue
        truth = evaluate_guard(exit.guard, actuals)
        if truth is False:
            continue
        events = substitute_effects(exit.effects, actuals)
        fallback = exit_fallback(exit.effects, events, actuals, strict)
        if fallback is not None:
            return fallback
        applied.append((exit, truth, events))
    return Applicable(tuple(applied))
