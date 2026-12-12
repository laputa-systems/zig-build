import dataclasses
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass

if __package__:
    from . import checker as C
    from . import summary as S
    from . import summary_consult as K
else:
    import checker as C
    import summary as S
    import summary_consult as K

INPUT_BORROW: C.Location = (0, 0, '<input>')
ANCHOR: C.Location = (0, 0, '<anchor>')
OPAQUE_KINDS = frozenset({'stack', 'heap', 'param', 'global', 'const', 'internal'})


@dataclass(frozen=True)
class Use:
    token: C.Token
    write: bool
    at: C.Location


@dataclass(frozen=True)
class Free:
    tokens: frozenset[C.Token]
    handle: frozenset[C.Token]
    handle_plain: bool
    extent: str
    at: C.Location
    shape: 'Shape'
    interface: bool


@dataclass(frozen=True)
class Store:
    pointer: frozenset[C.Token]
    value: 'Shape'
    at: C.Location
    store_type: str | None
    definite: bool


@dataclass(frozen=True)
class Diag:
    rule: str
    borrow: C.Location
    invalidated: C.Location
    use: C.Location


@dataclass(frozen=True)
class Fresh:
    site: str
    at: C.Location


@dataclass(frozen=True)
class Trusted:
    ids: frozenset[str]
    instances: frozenset[str]


type Item = Use | Free | Store | Diag | Fresh | Trusted


@dataclass(frozen=True)
class Shape:
    tokens: frozenset[C.Token]
    constant: int | bool | None
    length: object
    origin: tuple[str, C.Path] | None
    plain: bool
    array: tuple[int, str, str] | None = None
    source: S.Path | None = None
    copied: frozenset[str] = frozenset()
    poison: bool = False


def shape(value: C.Value) -> Shape:
    constant = value.constant
    plain = (not value.fields and value.initialization == 'definite'
             and (value.array is None or type(value.array) is tuple)
             and value.exit_kind in ('normal', 'success') and (constant is None or type(constant) in (int, bool, C.AddressAlignment))
             and (value.length in ('unknown', 'zero') or type(value.length) is int))
    source, copied = K.copied(value)
    return Shape(frozenset(value.tokens), constant if plain else None, value.length, value.origin, plain, value.array, source, copied,
                 value.poison)


def barrier(item: Item) -> bool:
    return isinstance(item, (Free, Store)) or (isinstance(item, Use) and item.write)


@dataclass(frozen=True)
class Trace:
    items: tuple[Item, ...] | frozenset[Item] = ()
    guard: frozenset[S.Predicate] = frozenset()
    merged: bool = False
    looped: bool = False

    @property
    def collapsed(self) -> bool:
        return isinstance(self.items, frozenset)

    def add(self, item: Item) -> 'Trace':
        if self.collapsed:
            return dataclasses.replace(self, items=self.items | {item})
        if isinstance(item, Use) and not item.write:
            for earlier in reversed(self.items):
                if earlier == item:
                    return self
                if barrier(earlier):
                    break
        return dataclasses.replace(self, items=self.items + (item,))

    def assume(self, predicate: S.Predicate) -> 'Trace':
        return dataclasses.replace(self, guard=self.guard | {predicate})

    def fresh(self, site: str, at: C.Location) -> 'Trace':
        return self.add(Fresh(site, at))

    def collapse(self) -> 'Trace':
        return self if self.collapsed else dataclasses.replace(self, items=frozenset(self.items))

    def join(self, other: 'Trace | None') -> 'Trace':
        items = frozenset(self.items) | (frozenset(other.items) if other is not None else frozenset())
        guard = self.guard & other.guard if other is not None else frozenset()
        return Trace(items, guard, True, self.looped or (other is not None and other.looped))


def type_text(result_type: C.InputOperand | None) -> str:
    return '' if result_type is None else C.operand_type(result_type)


def handle_type(text: str) -> bool:
    return 'mem.Allocator' in text and not C.pointer_type(text)


def slice_type(text: str) -> bool:
    return re.match(r'^\??(?:\[\]|\[:)', text) is not None


def local_site(key: str, frame: str) -> str:
    kind = 'stack' if key.startswith('stack') else 'heap'
    return kind + ':' + frame + key[len(kind):].rsplit('#', 1)[0]


def checker_steps(steps: Iterable[S.Step]) -> C.Path:
    out = []
    for step in steps:
        match step:
            case S.Field(index):
                out.append(('field', index))
            case S.Elem(index):
                out.append(('elem', '?' if index is None else index))
            case S.Slice(part):
                out.append(('slice', part))
            case _:
                raise S.SummaryError(f'{step!r} is not a projection step')
    return tuple(out)


def record_steps(path: C.Path) -> tuple[S.Step, ...] | None:
    out: list[S.Step] = []
    for kind, index in path:
        if kind == 'field' and type(index) is int and index >= 0:
            out.append(S.Field(index))
        elif kind == 'elem' and (index == '?' or (type(index) is int and index >= 0)):
            out.append(S.Elem(None if index == '?' else index))
        elif kind == 'slice' and index in ('ptr', 'len'):
            out.append(S.Slice(index))
        else:
            return None
    return tuple(out)


@dataclass(frozen=True)
class Input:
    path: S.Path
    shape: str
    text: str


POISON_SHAPES = {'poison': 'definite', 'poison-partial': 'partial'}


@dataclass(frozen=True)
class Context:
    kinds: tuple[tuple[int, str], ...] = ()
    constants: tuple[tuple[int, C.AddressAlignment], ...] = ()
    shapes: tuple[tuple[str, str], ...] = ()

    def key(self) -> str:
        return (''.join(f'|{index}={kind}' for index, kind in self.kinds)
                + ''.join(f'|{index}@{constant.bytes}' for index, constant in self.constants)
                + ''.join(f'|{path}~{shape}' for path, shape in self.shapes))

    def with_shape(self, path: S.Path, shape: str) -> 'Context':
        shapes = dict(self.shapes)
        shapes[S.path_key(path)] = shape
        return dataclasses.replace(self, shapes=tuple(sorted(shapes.items())))

    def shape(self, path: S.Path) -> str | None:
        key = S.path_key(path)
        return next((shape for candidate, shape in self.shapes if candidate == key), None)


def poison_value(shape: str) -> C.Value:
    return C.Value(poison=True, initialization=POISON_SHAPES[shape])


class Recorder:
    def __init__(self, checker: C.Checker, fn: C.Function, context: Context):
        self.checker = checker
        self.context = context
        self.fn = fn
        self.name = fn.name
        self.regions: dict[str, S.Path] = {}
        self.handles: set[str] = set()
        self.inputs: dict[S.Path, Input] = {}
        self.parameters: list[C.Instruction] = [node for node in fn.body if node.tag == 'arg']
        self.parameter_refs: dict[str, int] = {}
        self.dead_ends: list[C.State] = []
        self.opaque: str | None = None
        self.pure = 0
        self.havoc: set[str] = set()
        self.muted = False
        self.dependencies: set[S.Dependency] = set()
        self.consults = K.Consults(self.input_region_name)
        self.byte_params: list[int] = []
        self.pointees: dict[int, S.Path] = {}

    def input_region_name(self, region: str) -> bool:
        return region in self.regions or (region.startswith('global:') and not region.endswith(C.SUMMARY))

    def fail(self, reason: str):
        if self.opaque is None:
            self.opaque = reason

    def entry(self) -> tuple[C.State, list[C.Value]]:
        state = K.recording_state(self.consults)(trace=Trace())
        args = []
        for index, node in enumerate(self.parameters):
            text = node.text if node.operands is None else node.result_type or ''
            self.parameter_refs[node.number] = index
            root = S.Path(S.Param(index))
            if C.byte_type(text):
                self.byte_params.append(index)
            poison = self.context.shape(root)
            if poison is not None:
                args.append(K.tainted(poison_value(poison), root, self.consults))
                self.inputs[root] = Input(root, poison, text)
            elif C.pointer_type(text) or 'mem.Allocator' in text:
                region = 'param:' + self.name + ':' + node.number
                state.kind[region] = dict(self.context.kinds).get(index, 'param')
                if handle_type(text):
                    self.regions[region] = root
                    self.handles.add(region)
                elif slice_type(text):
                    self.regions[region] = S.Path(S.Param(index), (S.Slice('ptr'), S.Deref()))
                else:
                    self.regions[region] = S.Path(S.Param(index), (S.Deref(),))
                if not handle_type(text):
                    self.pointees[index] = self.regions[region]
                token = C.Token(region, (), INPUT_BORROW)
                value = C.parameter_handle(token) if text in self.checker.interface_handles else C.Value(frozenset([token]))
                constant = dict(self.context.constants).get(index)
                if constant is not None:
                    value = dataclasses.replace(value, constant=constant)
                args.append(K.tainted(value, root, self.consults))
                self.inputs[root] = Input(root, 'token', text)
            else:
                args.append(K.tainted(C.Value(), root, self.consults))
                self.inputs[root] = Input(root, 'scalar', text)
        return state, args

    def place(self, token: C.Token) -> S.Path | None:
        if token.region in self.regions:
            base = self.regions[token.region]
            if base.family:
                return base
            if token.region in self.handles:
                return base if not token.path else None
        elif token.region.startswith('global:') and not token.region.endswith(C.SUMMARY):
            base = S.Path(S.Global(token.region.removeprefix('global:')))
        else:
            return None
        steps = record_steps(token.path)
        if steps is None:
            self.fail('path-step')
            return None
        return dataclasses.replace(base, steps=base.steps + steps)

    def external(self, token: C.Token) -> bool:
        return token.region in self.regions or token.region.startswith('global:')

    def internal(self, region: str) -> bool:
        return region.startswith(('stack:' + self.name + ':', 'stack:' + self.name + '/',
                                  'heap:' + self.name + ':', 'heap:' + self.name + '/'))

    def on_use(self, state: C.State, value: C.Value, write: bool):
        if self.muted:
            self.muted = False
            return
        for token in value.tokens:
            if token.region in self.handles:
                self.fail('allocator-use')
            elif self.external(token):
                state.trace = state.trace.add(Use(token, write, state.loc))

    def on_store(self, state: C.State, pointer: C.Value, value: C.Value, store_type: str | None, definite: bool):
        self.muted = True
        targets = frozenset(token for token in pointer.tokens if self.external(token))
        if not targets:
            return
        if len(pointer.tokens) != 1 or pointer.poison:
            self.fail('ambiguous-store')
        state.trace = state.trace.add(Store(targets, shape(value), state.loc, store_type, definite))

    def on_free(self, state: C.State, value: C.Value, handle: C.Value, extent: str, loc: C.Location):
        targets = frozenset(token for token in value.tokens if self.external(token))
        if not targets:
            return
        if len(value.tokens) != 1:
            self.fail('ambiguous-free')
        identity = handle.fields[0] if handle.fields else handle
        fields = K.peek(handle, 'fields')
        plain = (K.peek(handle, 'constant') is None and not K.peek(handle, 'poison') and K.peek(handle, 'initialization') == 'definite'
                 and (not fields or (len(identity.tokens) == 1
                                     and list(map(K.raw, fields)) == list(map(K.raw, C.parameter_handle(next(iter(identity.tokens))).fields)))))
        interface = any(scope[3] == 'interface-free' for scope in self.consults.scopes)
        state.trace = state.trace.add(Free(targets, frozenset(identity.tokens), plain, extent, loc, shape(value), interface))

    def on_diag(self, state: C.State, rule: str, borrow: C.Location, invalidated: C.Location, use: C.Location):
        state.trace = state.trace.add(Diag(rule, borrow, invalidated, use))

    def on_fresh(self, state: C.State, site: str):
        state.trace = state.trace.add(Fresh(site, state.loc))

    def on_branch(self, state: C.State, ref: str | None, truth: bool):
        subject = self.subject(state, ref) if ref is not None and len(self.checker.active) == 1 else None
        if subject is not None:
            self.consults.absolve(sys._getframe(1), subject)
            state.trace = state.trace.assume(S.Eq(subject, S.Bool(truth)))

    def subject(self, state: C.State, ref: str) -> S.Path | None:
        subject = None
        if ref in self.parameter_refs:
            subject = S.Path(S.Param(self.parameter_refs[ref]))
        else:
            value = state.env.get(ref)
            if value is not None and value.origin is not None and not value.tokens:
                region, path = value.origin
                origin = self.place(C.Token(region, path, INPUT_BORROW))
                if origin is not None and isinstance(origin.root, S.Param) and not origin.family and origin in self.inputs:
                    subject = origin
        if subject is not None and subject in self.inputs and self.inputs[subject].shape == 'scalar':
            return subject
        return None

    def missing(self, state: C.State, token: C.Token) -> bool:
        return not any(region == token.region and C.overlap(path, token.path) for region, path in state.memory)

    def lazy_load(self, state: C.State, pointer: C.Value, loaded: C.Value, result_type: C.InputOperand | None) -> C.Value:
        lazy = [token for token in pointer.tokens if self.external(token) and token.region not in self.handles
                and self.missing(state, token)]
        if not lazy:
            return loaded
        text = type_text(result_type)
        if not text:
            self.fail('untyped-input-load')
            return loaded
        parts = [C.load_cell(state.memory, token.region, token.path) for token in pointer.tokens if token not in lazy]
        parts.extend(self.lazy_value(state, token, text) for token in lazy)
        return C.union(parts)

    def lazy_value(self, state: C.State, token: C.Token, text: str) -> C.Value:
        place = self.place(token)
        if place is None:
            return C.Value(poison=True)
        poison = self.context.shape(place)
        if poison is not None:
            self.note_input(place, poison, text)
            return K.tainted(poison_value(poison), place, self.consults)
        if C.pointer_type(text) or 'mem.Allocator' in text:
            self.note_input(place, 'token', text)
            token = C.Token(self.input_region(state, place, text), (), INPUT_BORROW)
            value = C.parameter_handle(token) if text in self.checker.interface_handles else C.Value(frozenset([token]))
            return K.tainted(value, place, self.consults)
        self.note_input(place, 'scalar', text)
        return K.tainted(C.Value(), place, self.consults)

    def note_input(self, place: S.Path, shape_name: str, text: str):
        if place.family or not isinstance(place.root, (S.Param, S.Global)):
            self.fail('family-input')
            return
        known = self.inputs.get(place)
        if known is not None and (known.shape, known.text) != (shape_name, text):
            self.fail('input-shape')
        self.inputs[place] = Input(place, shape_name, text)

    def input_region(self, state: C.State, place: S.Path, text: str) -> str:
        if place.family:
            region = 'param:' + self.name + ':' + S.path_key(place) + C.SUMMARY
            self.regions.setdefault(region, place)
            state.kind[region] = 'param'
            return region
        if handle_type(text):
            steps = place.steps
        elif slice_type(text):
            steps = place.steps + (S.Slice('ptr'), S.Deref())
        else:
            steps = place.steps + (S.Deref(),)
        derefs = [index for index, step in enumerate(steps) if isinstance(step, S.Deref)]
        if len(derefs) > S.DEPTH_LIMIT:
            target = S.Path(place.root, steps[:derefs[S.DEPTH_LIMIT - 1] + 1], True)
            region = 'param:' + self.name + ':' + S.path_key(target) + C.SUMMARY
        else:
            target = S.Path(place.root, steps)
            region = 'param:' + self.name + ':' + S.path_key(target)
        self.regions[region] = target
        if handle_type(text):
            self.handles.add(region)
        state.kind[region] = 'param'
        return region

    def dead_end(self, state: C.State):
        self.dead_ends.append(state)

    def observe_call(self, run: Callable[[], list[tuple[C.State, C.Value]]]) -> list[tuple[C.State, C.Value]]:
        checker = self.checker
        contracts, instances = checker.contracts, checker.contract_instances
        checker.contracts, checker.contract_instances = set(), set()
        try:
            outcomes = run()
        finally:
            added, added_instances = checker.contracts, checker.contract_instances
            checker.contracts, checker.contract_instances = contracts | added, instances | added_instances
        if added or added_instances:
            item = Trusted(frozenset(added), frozenset(added_instances))
            for state, _ in outcomes:
                if state.trace is not None:
                    state.trace = state.trace.add(item)
        return outcomes


@dataclass(frozen=True)
class Meta:
    borrow: C.Location | None
    identity: str | None
    relative: bool = False


@dataclass(frozen=True)
class Atom:
    path: S.Path | None
    fresh: str | None
    meta: Meta


@dataclass(frozen=True)
class LocalOrigin:
    region: str
    path: C.Path


@dataclass(frozen=True)
class Rebuild:
    atoms: tuple[Atom, ...]
    constant: int | bool | C.AddressAlignment | None
    length: object
    origin: S.Path | LocalOrigin | None
    poison: bool = False
    array: tuple[int, str, str] | None = None
    source: S.Path | None = None
    copied: frozenset[str] = frozenset()


@dataclass(frozen=True)
class SlotStep:
    region: str


@dataclass(frozen=True)
class LoopSlotStep:
    regions: tuple[str, ...]


@dataclass(frozen=True)
class AllocStep:
    event: S.Alloc
    region: str
    handle: S.Path
    byte: bool
    length: int | None
    provided: bool


@dataclass(frozen=True)
class UseStep:
    event: S.Use
    meta: Meta


@dataclass(frozen=True)
class FreeStep:
    event: S.Free
    meta: Meta
    value: Rebuild
    interface: bool


@dataclass(frozen=True)
class StoreStep:
    event: S.Store
    meta: Meta
    value: Rebuild
    store_type: str | None
    definite: bool


@dataclass(frozen=True)
class EventStep:
    event: S.Diag | S.Unproven


@dataclass(frozen=True)
class TrustStep:
    event: S.Trust
    instances: frozenset[str]


type Step = SlotStep | LoopSlotStep | AllocStep | UseStep | FreeStep | StoreStep | EventStep | TrustStep


@dataclass(frozen=True)
class Requirement:
    kind: str
    place: S.Path
    handles: tuple[S.Path, ...]


@dataclass(frozen=True)
class ExitReplay:
    exit: S.Exit
    steps: tuple[Step, ...]
    result: Rebuild
    internal: tuple[tuple[str, C.Location | None, bool], ...]
    looped: bool = False


@dataclass(frozen=True)
class Observations:
    reached: frozenset[str]
    discharged: frozenset[str]
    interpreted: frozenset[str]


@dataclass(frozen=True)
class Inferred:
    summary: S.Summary
    digest: str
    exits: tuple[ExitReplay, ...]
    dead_ends: tuple[ExitReplay, ...]
    inputs: tuple[Input, ...]
    residual: tuple[S.Sensitivity, ...]
    values: tuple[tuple[S.Path, frozenset[str]], ...]
    tables: tuple[tuple[S.Path, frozenset[str]], ...]
    growth: int | None
    byte_params: tuple[int, ...]
    pointees: tuple[tuple[int, S.Path], ...]
    context: 'Context'
    kinds: tuple[tuple[str, str], ...]
    byte_places: tuple[S.Path, ...]
    byte_regions: tuple[str, ...]
    requirements: tuple[Requirement, ...]
    observations: Observations
    unproven: tuple[str, ...] = ()
    cleared: tuple[str, ...] = ()


OPAQUE_UNKNOWNS = ('summary-context:', 'recursive-summary')


def with_unproven(effects: S.Effects, reasons: tuple[str, ...]) -> S.Effects:
    events = tuple(S.Unproven(reason, None) for reason in reasons)
    if isinstance(effects, S.Footprint):
        return S.Footprint(effects.events | frozenset(events))
    return S.Ordered(events + effects.events)


@dataclass(frozen=True)
class Opaque:
    reason: str


class Inexpressible(Exception):
    pass


def top(parameters: int, inputs: tuple[Input, ...], regions: Iterable[S.Path]) -> Inferred:
    budget = S.Ordered((S.Unproven('budget:visits', None),))
    poison = S.ValueExpr(frozenset({S.Poison()}))
    exits = (S.Exit('normal', frozenset(), poison, budget), S.Exit('error', frozenset(), poison, budget, S.ANY_ERROR))
    sensitivity = {S.Sensitivity(kind, item.path) for item in inputs for kind in ('constant', 'length')}
    sensitivity |= {S.Sensitivity(kind, path) for path in regions for kind in K.REGION_KINDS}
    summary = S.Summary(parameters, frozenset(exits), frozenset(sensitivity))
    replays = tuple(ExitReplay(exit, (EventStep(budget.events[0]),), Rebuild((), None, 'unknown', None, True), ()) for exit in exits)
    nothing = Observations(frozenset(), frozenset(), frozenset())
    every = frozenset(K.TABLE_KINDS)
    tables = tuple((path, every) for path in regions)
    values = tuple((item.path, frozenset(K.VALUE_KINDS)) for item in inputs)
    return Inferred(summary, S.digest(summary), replays, (), inputs, (), values, tables, None, (), (), Context(), (), (), (), (), nothing)


class Reader:
    def __init__(self, recorder: Recorder, entry: C.State):
        self.recorder = recorder
        self.checker = recorder.checker
        self.name = recorder.name
        self.entry = entry

    def meta(self, token: C.Token) -> Meta:
        if token.borrow == INPUT_BORROW:
            return Meta(None, None)
        if token.identity.startswith(self.name + ':') or token.identity.startswith(self.name + '/'):
            return Meta(token.borrow, token.identity[len(self.name):], True)
        return Meta(token.borrow, token.identity)

    def path(self, token: C.Token) -> S.Path:
        place = self.recorder.place(token)
        if place is None:
            raise Inexpressible('path:' + token.region.split(':', 1)[0])
        if place.family:
            raise Inexpressible('family')
        return place

    def local(self, region: str) -> str | None:
        for kind in ('stack', 'heap'):
            prefix = kind + ':' + self.name
            if region.startswith((prefix + ':', prefix + '/')):
                return kind + region[len(prefix):]
        return None

    def rebuild(self, value: Shape) -> Rebuild:
        if not value.plain:
            raise Inexpressible('value-shape')
        atoms = []
        for token in sorted(value.tokens, key=C.token_key):
            key = self.local(token.region)
            if key is not None:
                if token.path or not key.startswith('heap'):
                    raise Inexpressible('escaping-local')
                atoms.append(Atom(None, key, Meta(token.borrow, token.identity)))
            else:
                atoms.append(Atom(self.path(token), None, self.meta(token)))
        origin: S.Path | LocalOrigin | None = None
        if value.origin is not None:
            region, path = value.origin
            key = self.local(region)
            if key is not None:
                origin = LocalOrigin(key, path)
            else:
                origin = self.recorder.place(C.Token(region, path, INPUT_BORROW))
                if origin is None:
                    raise Inexpressible('origin')
        return Rebuild(tuple(atoms), value.constant, value.length, origin, value.poison, value.array, value.source, value.copied)

    def expression(self, rebuild: Rebuild) -> S.ValueExpr:
        atoms: set[S.Atom] = {S.Address(atom.path) if atom.path is not None else S.Fresh(atom.fresh) for atom in rebuild.atoms}
        if rebuild.poison:
            atoms.add(S.Poison())
        if type(rebuild.constant) is bool:
            atoms.add(S.Bool(rebuild.constant))
        elif type(rebuild.constant) is int:
            atoms.add(S.Int(rebuild.constant))
        return S.ValueExpr(frozenset(atoms))

    def single(self, tokens: frozenset[C.Token], what: str) -> C.Token:
        if len(tokens) != 1:
            raise Inexpressible('ambiguous-' + what)
        return next(iter(tokens))

    def handle(self, tokens: frozenset[C.Token]) -> S.Path:
        token = self.single(tokens, 'provider')
        if token.region not in self.recorder.handles:
            raise Inexpressible('provider')
        return self.recorder.regions[token.region]

    def steps(self, state: C.State, items: Iterable[Item], collapsed: bool = False) -> tuple[Step, ...]:
        out: list[Step] = []
        fresh: dict[str, int] = {}
        looped: set[str] = set()
        items = tuple(items)
        slots: dict[str, int] = {}
        for item in items:
            if isinstance(item, Fresh) and item.site.startswith('stack:') and self.local(item.site + '#') is not None:
                slots[item.site] = slots.get(item.site, 0) + 1
        renamed = {site for site, count in slots.items()
                   if collapsed or C.generations(state, site) != list(range(1, count + 1)) or state.generation.get(site) != count}
        for item in items:
            if isinstance(item, Fresh) and item.site in renamed:
                if item.site not in looped:
                    looped.add(item.site)
                    out.append(LoopSlotStep(tuple(self.local(f'{item.site}#{number}') for number in C.generations(state, item.site))))
                continue
            match item:
                case Use(token, write, at):
                    if write:
                        raise Inexpressible('raw-write')
                    out.append(UseStep(S.Use(self.path(token), False, 'must', at), self.meta(token)))
                case Store(pointer, value, at, store_type, definite):
                    token = self.single(pointer, 'store')
                    rebuild = self.rebuild(value)
                    out.append(StoreStep(S.Store(self.path(token), self.expression(rebuild), 'must', at), self.meta(token), rebuild,
                                         store_type, definite))
                case Free(tokens, handle, plain, extent, at, value, interface):
                    token = self.single(tokens, 'free')
                    if not plain:
                        raise Inexpressible('free-handle')
                    rebuild = self.rebuild(dataclasses.replace(value, tokens=frozenset()))
                    provider = S.Provider(self.handle(handle))
                    out.append(FreeStep(S.Free(self.path(token), provider, extent, 'must', at), self.meta(token), rebuild, interface))
                case Diag(rule, borrow, invalidated, use):
                    if borrow != INPUT_BORROW:
                        out.append(EventStep(S.Diag(rule, borrow, invalidated, use, 'must')))
                case Fresh(site, at):
                    out.append(self.fresh(state, site, at, fresh))
                case Trusted(ids, instances):
                    out.append(TrustStep(S.Trust(ids), instances))
        return tuple(out)

    def fresh(self, state: C.State, site: str, at: C.Location, counts: dict[str, int]) -> Step:
        counts[site] = counts.get(site, 0) + 1
        region = f'{site}#{counts[site]}'
        key = self.local(region)
        if key is None or state.kind.get(region) != key.split(':', 1)[0].split('/', 1)[0]:
            raise Inexpressible('fresh:' + site.split(':', 1)[0])
        if key.startswith('stack'):
            return SlotStep(key)
        owners = state.owner.get(region, frozenset())
        handle = self.handle(frozenset(C.Token(owner, (), INPUT_BORROW) for owner in owners))
        length = state.allocation_lengths.get(region)
        if length is not None and type(length) is not int:
            raise Inexpressible('allocation-length')
        extent = state.extent.get(region)
        if extent not in S.EXTENTS:
            raise Inexpressible('allocation-extent')
        event = S.Alloc(key, S.Provider(handle), extent,
                        S.LenConst(length) if type(length) is int and length >= 0 else S.LenUnknown(), 'must', at)
        return AllocStep(event, key, handle, region in state.byte_regions, length, region in state.allocation_providers)

    def check_generations(self, state: C.State, steps: tuple[Step, ...], collapsed: bool):
        internal = {region for region in state.kind if self.recorder.internal(region)}
        if collapsed and any(not region.startswith('stack:') for region in internal - set(self.entry.kind)):
            raise Inexpressible('loop-allocation')
        made: dict[str, int] = {}
        looped: set[str] = set()
        for step in steps:
            if isinstance(step, (SlotStep, AllocStep)):
                site = local_site(step.region, self.name)
                made[site] = made.get(site, 0) + 1
            elif isinstance(step, LoopSlotStep):
                looped.update(step.regions)
        for region in internal:
            site, _, number = region.rpartition('#')
            if self.local(region) in looped:
                continue
            if not number.isdecimal() or not 1 <= int(number) <= made.get(site, 0):
                raise Inexpressible('generations')
        for site, count in made.items():
            if state.generation.get(site) != count:
                raise Inexpressible('generations')

    def check_state(self, state: C.State, steps: tuple[Step, ...]):
        if state.merges:
            raise Inexpressible('merged-alternatives')
        for field in ('maps', 'lists', 'list_storage', 'arena_slots', 'ambiguous_arenas', 'byte_contents', 'word_contents',
                      'reviewed_backings', 'suspended'):
            if getattr(state, field) != getattr(self.entry, field):
                raise Inexpressible('state:' + field)
        for field in ('owner', 'extent', 'allocation_providers', 'allocation_lengths'):
            for region, value in getattr(state, field).items():
                if not self.recorder.internal(region) and getattr(self.entry, field).get(region) != value:
                    raise Inexpressible('state:' + field)
        freed = {self.region_of(step.event.path) for step in steps if isinstance(step, FreeStep)}
        for region in set(state.status) | state.uncertain:
            if self.recorder.internal(region):
                continue
            if region not in freed:
                raise Inexpressible('state:status')
        for region, kind in state.kind.items():
            if region in self.entry.kind or self.recorder.internal(region) or region in self.recorder.regions:
                continue
            if not (region.startswith('global:') or region == 'internal:trace') or kind not in OPAQUE_KINDS:
                raise Inexpressible('state:kind')
        for (region, path) in state.memory:
            if self.recorder.internal(region):
                if region.startswith('heap:'):
                    raise Inexpressible('heap-contents')
                continue
            if not self.recorder.external(C.Token(region, path, INPUT_BORROW)):
                raise Inexpressible('state:memory')
            if (region, path) in self.entry.memory and self.entry.memory[region, path] is state.memory[region, path]:
                continue
            if not any(isinstance(item, Store) and any(token.region == region and C.overlap(token.path, path) for token in item.pointer)
                       for item in state.trace.items):
                raise Inexpressible('state:memory')

    def region_of(self, path: S.Path) -> str | None:
        for region, base in self.recorder.regions.items():
            if base == dataclasses.replace(path, steps=path.steps[:len(base.steps)]) and not path.steps[len(base.steps):]:
                return region
        return None

    def internal_status(self, state: C.State) -> tuple[tuple[str, C.Location | None, bool], ...]:
        out = []
        for region in sorted(state.kind):
            key = self.local(region)
            if key is not None and (region in state.status or region in state.uncertain):
                out.append((key, state.status.get(region), region in state.uncertain))
        return tuple(out)

    def exit(self, kind: S.ExitKind, state: C.State, result: C.Value) -> ExitReplay:
        trace = state.trace
        if trace.merged:
            raise Inexpressible('merged-alternatives')
        items = sorted(trace.items, key=repr) if trace.collapsed else trace.items
        steps = self.steps(state, items, trace.collapsed)
        self.check_state(state, steps)
        self.check_generations(state, steps, trace.collapsed)
        errors: frozenset[str] | str = frozenset()
        if kind == 'error':
            if (result.tokens or result.fields or result.poison or result.initialization != 'definite' or result.length != 'unknown'
                    or result.origin is not None):
                raise Inexpressible('error-result')
            errors = frozenset({result.constant.name}) if isinstance(result.constant, C.ErrorName) else S.ANY_ERROR
            if result.constant is not None and not isinstance(result.constant, C.ErrorName):
                raise Inexpressible('error-result')
            rebuild = Rebuild((), None, 'unknown', None)
        elif kind == 'noreturn':
            rebuild = Rebuild((), None, 'unknown', None)
        else:
            rebuild = self.rebuild(shape(K.retaint(dataclasses.replace(result, exit_kind='normal'), result)))
        events = [step.event for step in steps if not isinstance(step, (SlotStep, LoopSlotStep))]
        effects = S.normalize_effects(S.Ordered(tuple(events)) if not trace.collapsed else S.Footprint(frozenset(events)))
        exit = S.Exit(kind, trace.guard, self.expression(rebuild), effects, errors)
        return ExitReplay(exit, steps, rebuild, self.internal_status(state), state.trace.looped)


def kind_of(result: C.Value) -> S.ExitKind:
    return {'error': 'error', 'unknown': 'unknown'}.get(result.exit_kind, 'normal')


def read_off(recorder: Recorder, entry: C.State, normal: list[tuple[C.State, C.Value]], errors: list[C.State]) -> Inferred | Opaque:
    checker = recorder.checker
    if 'budget:visits' in checker.unproven:
        regions = [path for path in recorder.regions.values() if not path.family]
        return top(len(recorder.parameters), tuple(sorted(recorder.inputs.values(), key=lambda item: S.path_key(item.path))), regions)
    blocking = sorted(reason for reason in checker.unproven if reason.startswith(OPAQUE_UNKNOWNS) or reason in recorder.havoc)
    if blocking:
        return Opaque('unknown:' + blocking[0])
    unproven = tuple(sorted(checker.unproven))
    if recorder.opaque is not None:
        return Opaque(recorder.opaque)
    reader = Reader(recorder, entry)
    grouped: dict[S.ExitKind, list[tuple[C.State, C.Value]]] = {}
    for state, value in normal:
        grouped.setdefault(kind_of(value), []).append((state, value))
    for state in errors:
        if state.result.exit_kind == 'error':
            grouped.setdefault('error', []).append((state, state.result))
    try:
        exits = [reader.exit(kind, state, value) for kind in S.EXIT_KINDS for state, value in grouped.get(kind, [])]
        dead_ends = []
        seen = set()
        for state in recorder.dead_ends:
            if state.trace in seen:
                continue
            seen.add(state.trace)
            replay = reader.exit('noreturn', state, C.Value())
            if any(not isinstance(step, (SlotStep, LoopSlotStep, AllocStep)) for step in replay.steps):
                dead_ends.append(replay)
        inputs = tuple(sorted(recorder.inputs.values(), key=lambda item: S.path_key(item.path)))
        byte_places, byte_regions, kinds = [], [], []
        states = [state for state, _ in normal] + [state for state in errors] + recorder.dead_ends
        for state in states:
            for region in state.byte_regions - entry.byte_regions:
                if region in recorder.regions:
                    byte_places.append(recorder.regions[region])
                elif region.startswith('global:'):
                    byte_regions.append(region)
                elif not recorder.internal(region):
                    raise Inexpressible('state:byte_regions')
            for region, kind in state.kind.items():
                if region.startswith('global:') or region == 'internal:trace':
                    kinds.append((region, kind))
        if len(dict(kinds)) != len(set(kinds)):
            raise Inexpressible('state:kind')
        requirements = []
        for kind, region, path, handles in checker.requirements:
            if kind != 'allocator-interface':
                continue
            place = recorder.place(C.Token(region, path, INPUT_BORROW))
            if place is None or handles:
                raise Inexpressible('requirement')
            requirements.append(Requirement(kind, place, ()))
        globals_seen = {region for state in [entry] + states for region in dict.keys(state.kind) if recorder.input_region_name(region)
                        and region.startswith('global:')}
        found = consulted(recorder, globals_seen, exits + dead_ends)
    except Inexpressible as error:
        return Opaque(str(error))
    record_exits = []
    for kind in S.EXIT_KINDS:
        alternatives = [replay.exit for replay in exits + dead_ends if replay.exit.kind == kind]
        if alternatives:
            joined = alternatives[0]
            for other in alternatives[1:]:
                joined = S.join_exit(joined, other)
            record_exits.append(dataclasses.replace(joined, effects=with_unproven(joined.effects, unproven)) if unproven else joined)
    summary = S.normalize(S.Summary(len(recorder.parameters), frozenset(record_exits), found.sensitivity,
                                    frozenset(recorder.dependencies)))
    observations = Observations(frozenset(checker.reached_instances), frozenset(checker.discharged),
                                frozenset(checker.interpreted_instances))
    growth = None if recorder.consults.region_peak is None else recorder.consults.region_peak - len(dict.keys(entry.kind))
    return Inferred(summary, S.digest(summary), tuple(exits), tuple(dead_ends), inputs, found.residual, found.values, found.tables, growth,
                    tuple(recorder.byte_params), tuple(sorted(recorder.pointees.items())), recorder.context,
                    tuple(sorted(set(kinds))),
                    tuple(sorted(set(byte_places), key=S.path_key)), tuple(sorted(set(byte_regions))),
                    tuple(sorted(set(requirements), key=repr)), observations, unproven, tuple(sorted(recorder.consults.cleared)))


def region_path(recorder: Recorder, region: str) -> S.Path:
    if region in recorder.regions:
        path = recorder.regions[region]
        if path.family:
            raise Inexpressible('consulted-family')
        return path
    return S.Path(S.Global(region.removeprefix('global:')))


@dataclass(frozen=True)
class Consulted:
    sensitivity: frozenset[S.Sensitivity]
    residual: tuple[S.Sensitivity, ...]
    values: tuple[tuple[S.Path, frozenset[str]], ...]
    tables: tuple[tuple[S.Path, frozenset[str]], ...]


def grouped(pairs: dict[S.Path, set[str]]) -> tuple[tuple[S.Path, frozenset[str]], ...]:
    return tuple(sorted(((path, frozenset(names)) for path, names in pairs.items()), key=lambda item: S.path_key(item[0])))


def consulted(recorder: Recorder, globals_seen: set[str], replays: list[ExitReplay]) -> Consulted:
    consults = recorder.consults
    values: dict[S.Path, set[str]] = {}
    for (attribute, path), count in consults.values.items():
        if count > 0:
            values.setdefault(path, set()).add(attribute)
    out = {S.Sensitivity(K.RECORD_KINDS[attribute], path) for path, attributes in values.items() for attribute in attributes}
    tables: dict[S.Path, set[str]] = {}
    pairs = set(consults.regions)
    if consults.every:
        regions = set(recorder.regions) | globals_seen | {region for _, region in consults.regions}
        pairs |= {(name, region) for name in consults.every for region in regions}
    for name, region in pairs:
        path = region_path(recorder, region)
        tables.setdefault(path, set()).add(name)
        out.add(S.Sensitivity(K.TABLE_KINDS[name], path))
    guarded = {predicate.subject for replay in replays for predicate in replay.exit.guard if not isinstance(predicate, S.CalleeError)}
    residual = tuple(sorted((item for item in out if item.kind == 'constant' and item.path in guarded), key=repr))
    return Consulted(frozenset(out), residual, grouped(values), grouped(tables))
