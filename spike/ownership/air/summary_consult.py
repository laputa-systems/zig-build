import dataclasses
import os
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator

if __package__:
    from . import checker as C
    from . import summary as S
else:
    import checker as C
    import summary as S

VALUE_KINDS = {'constant': 'constant', 'origin': 'origin', 'length': 'length'}
RECORD_KINDS = {'constant': 'constant', 'origin': 'constant', 'length': 'length'}
TABLE_KINDS = {
    'kind': 'provider', 'owner': 'provider', 'allocation_providers': 'provider', 'reviewed_backings': 'provider',
    'extent': 'length', 'allocation_lengths': 'length',
    'maps': 'container', 'lists': 'container', 'list_storage': 'container', 'arena_slots': 'container',
    'byte_contents': 'container', 'word_contents': 'container', 'byte_regions': 'container', 'ambiguous_arenas': 'container',
    'status': 'liveness', 'uncertain': 'liveness', 'suspended': 'liveness',
}
REGION_KINDS = ('length', 'provider', 'container', 'liveness')
HERE = __file__
INFER = os.path.join(os.path.dirname(HERE), 'summary_infer.py')
DATACLASSES = dataclasses.__file__
BOOKKEEPING = frozenset(function.__code__ for function in (
    C.clone_state, C.clone_frame, C.clone_map, C.state_signature, C.canonical, C.place_key, C.token_key,
    C.merge_into, C.merge_frames, C.merge_states, C.join_status, C.intersect_facts))
TYPE_DISPATCH = {
    C.Checker.value.__code__: (C.EmptySlicePointer, C.NamedUnionTag),
    C.cast_array.__code__: (C.WordRange,),
    C.Checker.typed_load.__code__: (C.ObservedByteCount, C.ActiveUnionField, C.NamedCallbackSlot, C.WordRange, C.FunctionTable,
                                    C.NullPointer),
}
DISPATCHED = tuple(kind for kinds in TYPE_DISPATCH.values() for kind in kinds)
BRANCH = C.Checker.branch_states.__code__


def peek(value: C.Value, name: str):
    return object.__getattribute__(value, name)


def key_regions(key) -> tuple[str, ...] | None:
    if type(key) is str:
        return (key,)
    if isinstance(key, C.Token):
        return (key.region,)
    if type(key) is tuple and len(key) == 2 and type(key[0]) is str:
        return (key[0],)
    if isinstance(key, frozenset) and all(type(cell) is tuple and cell and type(cell[0]) is str for cell in key):
        return tuple(cell[0] for cell in key)
    if key is None or type(key) in (int, bool):
        return ()
    return None


class Consults:
    def __init__(self, inputs: Callable[[str], bool]):
        self.input_region = inputs
        self.recording = True
        self.values: Counter[tuple[str, S.Path]] = Counter()
        self.regions: set[tuple[str, str]] = set()
        self.every: set[str] = set()
        self.region_peak: int | None = None
        self.scopes: list[tuple[bool, frozenset[str], frozenset[int], str]] = []
        self.branch: tuple[object, Counter[S.Path], set[S.Path]] | None = None
        self.sites: dict[tuple[str, object], str] = {}
        self.cleared: set[str] = set()

    def replaying(self) -> bool:
        return any(scope[0] for scope in self.scopes)

    def reader(self):
        frame = sys._getframe(2)
        while frame is not None and frame.f_code.co_filename == HERE:
            frame = frame.f_back
        while frame is not None and frame.f_code.co_name.startswith('<') and frame.f_code.co_name != '<module>':
            frame = frame.f_back
        if frame is None:
            return None
        code = frame.f_code
        if code.co_filename in (INFER, DATACLASSES) or code in BOOKKEEPING:
            return None
        return frame

    def site(self, key: tuple[str, object], frame):
        if key not in self.sites:
            self.sites[key] = f'{frame.f_code.co_name}:{frame.f_lineno}'

    def read_value(self, value: C.Value, path: S.Path, kind: str):
        if not self.recording or (self.scopes and id(value) in self.scopes[-1][2]):
            return
        frame = self.reader()
        if frame is None or (kind == 'constant' and frame.f_code in TYPE_DISPATCH):
            return
        if kind == 'constant' and frame.f_code is BRANCH:
            if self.branch is None or self.branch[0] is not frame:
                self.branch = (frame, Counter(), set())
            if path in self.branch[2]:
                return
            self.branch[1][path] += 1
        self.values[kind, path] += 1
        self.site((kind, path), frame)

    def absolve(self, frame, path: S.Path):
        if self.branch is None or self.branch[0] is not frame:
            self.branch = (frame, Counter(), set())
        self.branch[2].add(path)
        self.values['constant', path] -= self.branch[1].pop(path, 0)

    def read_key(self, name: str, key):
        if not self.recording or self.replaying():
            return
        frame = self.reader()
        if frame is None:
            return
        regions = key_regions(key)
        if regions is None:
            self.every.add(name)
            self.site((name, '*'), frame)
            return
        for region in regions:
            if self.input_region(region):
                self.regions.add((name, region))
                self.site((name, region), frame)

    def read_size(self, size: int):
        if not self.recording or self.replaying() or self.reader() is None:
            return
        self.region_peak = size if self.region_peak is None else max(self.region_peak, size)

    def read_all(self, name: str):
        if not self.recording or self.replaying():
            return
        frame = self.reader()
        if frame is None:
            return
        if self.scopes:
            for region in self.scopes[-1][1]:
                self.regions.add((name, region))
                self.site((name, region), frame)
        else:
            self.every.add(name)
            self.site((name, '*'), frame)


COPIED = frozenset({'constant', 'length', 'origin'})


class TaintedValue(C.Value):
    consults: Consults
    path: S.Path
    pristine: frozenset[str] = frozenset()

    def __getattribute__(self, name: str):
        kind = VALUE_KINDS.get(name)
        if kind is not None:
            cls = type(self)
            cls.consults.read_value(self, cls.path, kind)
        return object.__getattribute__(self, name)

    def __setattr__(self, name: str, value):
        if name in COPIED:
            object.__setattr__(self, 'pristine', peek(self, 'pristine') - {name})
        object.__setattr__(self, name, value)

    def __eq__(self, other):
        if not isinstance(other, C.Value):
            return NotImplemented
        for value in (self, other):
            if isinstance(value, TaintedValue):
                cls = type(value)
                cls.consults.read_value(value, cls.path, 'constant')
                cls.consults.read_value(value, cls.path, 'length')
        return raw(self) == raw(other)

    __hash__ = None

    def __repr__(self) -> str:
        return f'Tainted[{S.path_key(type(self).path)}]{raw(self)!r}'


def raw(value: C.Value) -> tuple:
    return tuple(object.__getattribute__(value, field.name) for field in dataclasses.fields(C.Value))


def tainted(value: C.Value, path: S.Path, consults: Consults) -> C.Value:
    cls = type('Tainted', (TaintedValue,), {'consults': consults, 'path': path})
    fields = tuple(tainted(field, path, consults) for field in peek(value, 'fields'))
    out = cls(*raw(dataclasses.replace(value, fields=fields)))
    object.__setattr__(out, 'pristine', COPIED)
    return out


def copied(value: C.Value) -> tuple[S.Path | None, frozenset[str]]:
    if isinstance(value, TaintedValue) and peek(value, 'pristine'):
        return type(value).path, peek(value, 'pristine')
    return None, frozenset()


def retaint(value: C.Value, like: C.Value, kept: frozenset[str] = COPIED) -> C.Value:
    if not isinstance(like, TaintedValue):
        return value
    out = type(like)(*raw(value))
    object.__setattr__(out, 'pristine', peek(like, 'pristine') & kept)
    return out


def recording_replace(original):
    def replace(obj, /, **changes):
        out = original(obj, **changes)
        if isinstance(obj, TaintedValue):
            object.__setattr__(out, 'pristine', peek(obj, 'pristine') - frozenset(changes))
        return out
    return replace


class FactDict(dict):
    __slots__ = ('consults', 'name')

    def __init__(self, source, consults: Consults, name: str):
        dict.__init__(self, source)
        self.consults = consults
        self.name = name

    def __getitem__(self, key):
        self.consults.read_key(self.name, key)
        return dict.__getitem__(self, key)

    def get(self, key, default=None):
        self.consults.read_key(self.name, key)
        return dict.get(self, key, default)

    def __contains__(self, key) -> bool:
        self.consults.read_key(self.name, key)
        return dict.__contains__(self, key)

    def setdefault(self, key, default=None):
        self.consults.read_key(self.name, key)
        return dict.setdefault(self, key, default)

    def pop(self, key, *default):
        self.consults.read_key(self.name, key)
        return dict.pop(self, key, *default)

    def __iter__(self) -> Iterator:
        self.consults.read_all(self.name)
        return dict.__iter__(self)

    def keys(self):
        self.consults.read_all(self.name)
        return dict.keys(self)

    def values(self):
        self.consults.read_all(self.name)
        return dict.values(self)

    def items(self):
        self.consults.read_all(self.name)
        return dict.items(self)

    def __len__(self) -> int:
        size = dict.__len__(self)
        if self.name == 'kind':
            self.consults.read_size(size)
        else:
            self.consults.read_all(self.name)
        return size

    def copy(self) -> dict:
        self.consults.read_all(self.name)
        return dict(dict.items(self))

    def clear(self):
        if not self.consults.replaying():
            self.consults.cleared.add(self.name)
        dict.clear(self)

    def popitem(self):
        self.consults.read_all(self.name)
        return dict.popitem(self)

    def __eq__(self, other) -> bool:
        self.consults.read_all(self.name)
        return dict.__eq__(self, other)

    def __ne__(self, other) -> bool:
        self.consults.read_all(self.name)
        return dict.__ne__(self, other)

    def __or__(self, other) -> dict:
        self.consults.read_all(self.name)
        return dict(dict.items(self)) | dict(other)

    def __ror__(self, other) -> dict:
        self.consults.read_all(self.name)
        return dict(other) | dict(dict.items(self))

    def __reversed__(self) -> Iterator:
        self.consults.read_all(self.name)
        return dict.__reversed__(self)

    __hash__ = None


class FactSet:
    __slots__ = ('items', 'consults', 'name')

    def __init__(self, source: Iterable, consults: Consults, name: str):
        self.items = set(source)
        self.consults = consults
        self.name = name

    def whole(self) -> set:
        self.consults.read_all(self.name)
        return self.items

    def __contains__(self, key) -> bool:
        self.consults.read_key(self.name, key)
        return key in self.items

    def __iter__(self) -> Iterator:
        return iter(self.whole())

    def __len__(self) -> int:
        return len(self.whole())

    def __bool__(self) -> bool:
        return bool(self.whole())

    def __eq__(self, other) -> bool:
        return self.whole() == (other.whole() if isinstance(other, FactSet) else other)

    def __ne__(self, other) -> bool:
        return not self == other

    __hash__ = None

    def __repr__(self) -> str:
        return f'FactSet({self.items!r})'

    def add(self, item):
        self.items.add(item)

    def discard(self, item):
        self.items.discard(item)

    def remove(self, item):
        self.consults.read_key(self.name, item)
        self.items.remove(item)

    def pop(self):
        return self.whole().pop()

    def clear(self):
        if not self.consults.replaying():
            self.consults.cleared.add(self.name)
        self.items.clear()

    def update(self, *others: Iterable):
        for other in others:
            self.items.update(other)

    def difference_update(self, *others: Iterable):
        for other in others:
            self.items.difference_update(other)

    def intersection_update(self, *others: Iterable):
        self.whole().intersection_update(*others)

    def copy(self) -> set:
        return set(self.whole())

    def union(self, *others: Iterable) -> set:
        return self.whole().union(*others)

    def intersection(self, *others: Iterable) -> set:
        return self.whole().intersection(*others)

    def difference(self, *others: Iterable) -> set:
        return self.whole().difference(*others)

    def issubset(self, other: Iterable) -> bool:
        return self.whole().issubset(other)

    def issuperset(self, other: Iterable) -> bool:
        return self.whole().issuperset(other)

    def isdisjoint(self, other: Iterable) -> bool:
        return self.whole().isdisjoint(other)

    def __ior__(self, other: Iterable) -> 'FactSet':
        self.items |= set(other)
        return self

    def __isub__(self, other: Iterable) -> 'FactSet':
        self.items -= set(other)
        return self

    def __iand__(self, other: Iterable) -> 'FactSet':
        self.whole().intersection_update(other)
        return self

    def __or__(self, other: Iterable) -> set:
        return self.whole() | set(other)

    def __ror__(self, other: Iterable) -> set:
        return set(other) | self.whole()

    def __and__(self, other: Iterable) -> set:
        return self.whole() & set(other)

    def __rand__(self, other: Iterable) -> set:
        return set(other) & self.whole()

    def __sub__(self, other: Iterable) -> set:
        return self.whole() - set(other)

    def __rsub__(self, other: Iterable) -> set:
        return set(other) - self.whole()

    def __xor__(self, other: Iterable) -> set:
        return self.whole() ^ set(other)

    def __rxor__(self, other: Iterable) -> set:
        return set(other) ^ self.whole()

    def __le__(self, other: Iterable) -> bool:
        return self.whole() <= set(other)

    def __ge__(self, other: Iterable) -> bool:
        return self.whole() >= set(other)

    def __lt__(self, other: Iterable) -> bool:
        return self.whole() < set(other)

    def __gt__(self, other: Iterable) -> bool:
        return self.whole() > set(other)


class RecordingState(C.State):
    consults: Consults

    def __setattr__(self, name: str, value):
        if name in TABLE_KINDS and not (isinstance(value, (FactDict, FactSet)) and value.consults is type(self).consults):
            consults = type(self).consults
            value = FactSet(value, consults, name) if isinstance(value, (set, frozenset, FactSet)) else FactDict(value, consults, name)
        object.__setattr__(self, name, value)


def recording_state(consults: Consults) -> type[C.State]:
    return type('RecordingState', (RecordingState,), {'consults': consults})


class Primitive:
    def __init__(self, consults: Consults, method, external: Callable[[C.Token], bool], tag: str,
                 target: Callable[[tuple], C.Value], rebuilt: Callable[[tuple], list[C.Value]]):
        self.consults = consults
        self.method = method
        self.external = external
        self.tag = tag
        self.target = target
        self.rebuilt = rebuilt

    def __call__(self, *args, **kwargs):
        values = [arg for arg in args if isinstance(arg, C.Value)]
        values += [arg for arg in kwargs.values() if isinstance(arg, C.Value)]
        values += [arg for group in args if isinstance(group, list) for arg in group if isinstance(arg, C.Value)]
        regions = frozenset(token.region for value in values for field in flatten(value)
                            for token in peek(field, 'tokens') if self.consults.input_region(token.region))
        replayed = any(self.external(token) for token in peek(self.target(args), 'tokens'))
        exact = frozenset(id(field) for value in self.rebuilt(args) for field in flatten(value)) if replayed else frozenset()
        self.consults.scopes.append((replayed, regions, exact, self.tag))
        try:
            return self.method(*args, **kwargs)
        finally:
            self.consults.scopes.pop()


def flatten(value: C.Value) -> list[C.Value]:
    out = [value]
    for field in peek(value, 'fields'):
        out.extend(flatten(field))
    return out


def recording_union(original):
    def union(values: Iterable[C.Value]) -> C.Value:
        values = list(values)
        if len(values) == 1 and isinstance(values[0], TaintedValue):
            owner = type(values[0]).consults
            recording, owner.recording = owner.recording, False
            try:
                return retaint(original(values), values[0])
            finally:
                owner.recording = recording
        return original(values)
    return union
