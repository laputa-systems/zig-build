import dataclasses
from collections import Counter
from dataclasses import dataclass, field

if __package__:
    from . import checker as C
    from . import summary as S
    from . import summary_consult as K
    from . import summary_infer as I
else:
    import checker as C
    import summary as S
    import summary_consult as K
    import summary_infer as I

DEBUG_ALLOCATOR_DECLARATION = 'std:heap/debug_allocator.zig::@14227'
CONTEXT_DEPTH = 2
INFERENCE_DEPTH = 8
SHAPE_VARIANTS = 8


class InProgress:
    pass


IN_PROGRESS = InProgress()

type Entry = I.Inferred | I.Opaque | InProgress


@dataclass
class Memo:
    entries: dict[str, Entry] = field(default_factory=dict)
    variants: dict[str, set[str]] = field(default_factory=dict)


def shaped(value: C.Value, shape: str) -> bool:
    if shape in I.POISON_SHAPES:
        return (K.peek(value, 'poison') and K.peek(value, 'initialization') == I.POISON_SHAPES[shape]
                and not K.peek(value, 'tokens') and not K.peek(value, 'fields') and K.peek(value, 'exit_kind') == 'normal'
                and K.peek(value, 'array') is None and K.peek(value, 'constant') is None and K.peek(value, 'length') == 'unknown'
                and K.peek(value, 'origin') is None)
    if (K.peek(value, 'poison') or K.peek(value, 'initialization') != 'definite' or K.peek(value, 'exit_kind') != 'normal'
            or K.peek(value, 'array') is not None or isinstance(K.peek(value, 'constant'), K.DISPATCHED)):
        return False
    tokens, fields = K.peek(value, 'tokens'), K.peek(value, 'fields')
    if shape == 'scalar':
        return not tokens and not fields
    if len(tokens) != 1:
        return False
    token, = tokens
    if token.region.endswith(C.SUMMARY) or any(index == '?' for _, index in token.path):
        return False
    return not fields or [K.raw(field) for field in fields] == [K.raw(field) for field in C.parameter_handle(token).fields]


def table(state: C.State, name: str, region: str):
    facts = object.__getattribute__(state, name)
    if isinstance(facts, (K.FactDict, K.FactSet)):
        facts.consults.read_key(name, region)
        return facts.items if isinstance(facts, K.FactSet) else dict(dict.items(facts))
    return facts


def table_concrete(state: C.State, name: str, region: str, seen_kind: str, byte_regions: frozenset[str]) -> bool:
    facts = table(state, name, region)
    match name:
        case 'kind':
            kind = facts.get(region)
            return kind not in (None, 'global', 'const') if seen_kind is None else kind != seen_kind
        case 'owner' | 'allocation_providers' | 'extent' | 'allocation_lengths' | 'status' | 'word_contents' | 'reviewed_backings' | 'uncertain':
            return region in facts
        case 'byte_regions':
            return region in facts and region not in byte_regions
        case 'ambiguous_arenas':
            return region in facts
        case 'suspended':
            return any(token.region == region for token in facts)
        case 'byte_contents':
            return any(key[0] == region for key in facts)
        case 'maps':
            return any(cell[0] == region for key in facts for cell in key) or any(region in summary.tables for summary in facts.values())
        case 'lists':
            return any(cell[0] == region for key in facts for cell in key)
        case 'list_storage':
            return any(cell[0] == region for key in facts for cell in key) or region in facts.values()
        case 'arena_slots':
            return region in facts or any(slot is not None and slot[0] == region for slot in facts.values())
    raise S.SummaryError(f'not a fact table: {name}')


class Actuals:
    def __init__(self, state: C.State, args: list[C.Value], entry: I.Inferred, recorder: I.Recorder | None):
        self.state = state
        self.args = args
        self.cache: dict[S.Path, S.Resolution] = {}
        self.byte_regions = frozenset(token.region for index in entry.byte_params if index < len(args)
                                      for token in K.peek(args[index], 'tokens'))
        self.values = dict(entry.values)
        self.tables = dict(entry.tables)
        self.pointees = dict(entry.pointees)
        self.context = entry.context
        self.seen_kinds = {self.pointees[index]: kind for index, kind in entry.context.kinds}
        self.seen_constants = {S.Path(S.Param(index)): constant for index, constant in entry.context.constants}
        self.lazy: dict[tuple[str, C.Path], C.Value] = {}
        if recorder is not None:
            for item in sorted(entry.inputs, key=lambda item: (item.path.depth(), S.path_key(item.path))):
                if not item.path.steps:
                    continue
                places = self.resolve(item.path)
                if places is S.UNKNOWN:
                    continue
                for place in places:
                    cell = self.cell(place)
                    if cell is None or cell in self.lazy:
                        continue
                    token = C.Token(cell[0], cell[1], I.INPUT_BORROW)
                    if recorder.external(token) and token.region not in recorder.handles and recorder.missing(state, token):
                        self.lazy[cell] = recorder.lazy_value(state, token, item.text)

    def root(self, root: S.Root) -> frozenset | S.Unknown:
        match root:
            case S.Param(index):
                return frozenset({('arg', index)}) if index < len(self.args) else S.UNKNOWN
            case S.Global(id):
                return frozenset({'global:' + id})
        return S.UNKNOWN

    def held(self, place: S.Place) -> C.Value | None:
        token = place.token
        if isinstance(token, tuple):
            if place.steps in ((), (S.Slice('ptr'),)):
                return self.args[token[1]]
            return None
        region, base = (token, ()) if isinstance(token, str) else (token.region, token.path)
        path = base + I.checker_steps(place.steps)
        if (region, path) in self.lazy:
            return self.lazy[region, path]
        return C.load_cell(self.state.memory, region, path)

    def deref(self, place: S.Place) -> frozenset | S.Unknown:
        value = self.held(place)
        return S.UNKNOWN if value is None else frozenset(value.tokens)

    def cell(self, place: S.Place) -> tuple[str, C.Path] | None:
        if isinstance(place.token, tuple):
            return None
        if isinstance(place.token, str):
            return place.token, I.checker_steps(place.steps)
        return place.token.region, place.token.path + I.checker_steps(place.steps)

    def overlap(self, left: S.Place, right: S.Place) -> S.Overlap:
        a, b = self.cell(left), self.cell(right)
        if a is None or b is None:
            return 'definite' if left == right else ''
        if a[0] != b[0]:
            return ''
        if left.family or right.family:
            return 'possible'
        return C.overlap(a[1], b[1])

    def resolve(self, path: S.Path) -> S.Resolution:
        return S.resolve(path, self, self.cache)

    def value_at(self, path: S.Path) -> C.Value | None:
        places = self.resolve(path)
        if places is S.UNKNOWN or len(places) != 1:
            return None
        return self.held(next(iter(places)))

    def fact(self, subject: S.Path) -> S.Fact | S.Unknown:
        value = self.value_at(subject)
        if value is None or value.poison or value.initialization != 'definite' or value.tokens or value.fields:
            return S.UNKNOWN
        if type(value.constant) is bool:
            return S.Bool(value.constant)
        if type(value.constant) is int:
            return S.Int(value.constant)
        return S.UNKNOWN

    def callee_error(self, site: str) -> str | None | S.Unknown:
        return S.UNKNOWN

    def regions(self, path: S.Path) -> frozenset[str] | None:
        places = self.resolve(path)
        if places is S.UNKNOWN:
            return None
        out = set()
        for place in places:
            token = place.token
            if isinstance(token, tuple):
                if place.steps:
                    return None
                out |= {token.region for token in K.peek(self.args[token[1]], 'tokens')}
            else:
                out.add(token if isinstance(token, str) else token.region)
        return frozenset(out)

    def concrete(self, item: S.Sensitivity) -> bool:
        attributes = self.values.get(item.path, K.VALUE_KINDS)
        if item.kind in ('constant', 'length'):
            value = self.value_at(item.path)
            if item.kind == 'constant':
                return value is None or ('constant' in attributes and value.constant != self.seen_constants.get(item.path)) or (
                    'origin' in attributes and value.origin is not None)
            if value is not None and 'length' in attributes and value.length != 'unknown':
                return True
        regions = self.regions(item.path)
        if regions is None:
            return True
        if item.kind == 'constant':
            return False
        names = [name for name in self.tables.get(item.path, K.TABLE_KINDS) if K.TABLE_KINDS[name] == item.kind]
        seen = self.seen_kinds.get(item.path, None if isinstance(item.path.root, S.Global) else 'param')
        return any(table_concrete(self.state, name, region, seen, self.byte_regions) for name in names for region in regions)

    def mismatch(self, inputs: tuple[I.Input, ...]) -> tuple[S.Path, str | None] | None:
        for item in inputs:
            value = self.value_at(item.path)
            if value is None:
                return item.path, None
            if not shaped(value, item.shape):
                return item.path, poison_shape(value)
        return None

    def specialization(self) -> 'I.Context':
        kinds, constants = dict(self.context.kinds), dict(self.context.constants)
        for index, path in self.pointees.items():
            if 'kind' in self.tables.get(path, ()):
                regions = self.regions(path)
                if regions is not None and len(regions) == 1:
                    region, = regions
                    kind = table(self.state, 'kind', region).get(region)
                    if kind in ('stack', 'heap'):
                        kinds[index] = kind
            if 'constant' in self.values.get(S.Path(S.Param(index)), ()) and index < len(self.args):
                constant = self.args[index].constant
                if isinstance(constant, C.AddressAlignment):
                    constants[index] = constant
        return I.Context(tuple(sorted(kinds.items())), tuple(sorted(constants.items())), self.context.shapes)


def poison_shape(value: C.Value) -> str | None:
    return next((shape for shape in I.POISON_SHAPES if shaped(value, shape)), None)


def interface_memory(args: list[C.Value]) -> C.Value:
    return args[1] if len(args) == 4 else C.Value()


def step_paths(step: I.Step) -> list[S.Path]:
    match step:
        case I.UseStep(event=event) | I.FreeStep(event=event) | I.StoreStep(event=event):
            paths = list(S.event_paths(event))
        case I.AllocStep(handle=handle):
            paths = [handle]
        case _:
            paths = []
    if isinstance(step, (I.FreeStep, I.StoreStep)) and isinstance(step.value.origin, S.Path):
        paths.append(step.value.origin)
    if isinstance(step, (I.FreeStep, I.StoreStep)) and step.value.source is not None:
        paths.append(step.value.source)
    return paths


class Engine:
    def __init__(self, checker: C.Checker, memo: Memo | None = None, depth: int = 0):
        self.checker = checker
        self.memo = memo if memo is not None else Memo()
        self.depth = depth
        self.counts: Counter[str] = Counter()
        self.applied: Counter[str] = Counter()
        self.anchor: C.Location | None = None

    def entry(self, name: str, context: 'I.Context | None' = None) -> Entry:
        context = context or I.Context()
        key = name + context.key()
        if key not in self.memo.entries:
            self.memo.entries[key] = IN_PROGRESS
            self.memo.entries[key] = self.infer(name, context)
        return self.memo.entries[key]

    def infer(self, name: str, context_facts: I.Context) -> I.Inferred | I.Opaque:
        base = self.checker
        context = C.Checker(base.functions, list(base.root_prefixes), base.source_for, base.strict, base.visit_budget,
                            base.alternatives, sqlite=base.sqlite, corpus=base.corpus, summaries='general')
        context.engine = Engine(context, self.memo, self.depth + 1)
        fn = base.functions[name][0]
        if fn.unsupported_identity:
            return I.Opaque('instance-identity')
        recorder = I.Recorder(context, fn, context_facts)
        context.inference = recorder
        context.active = [name]
        context.reached_instances = {name}
        consults = recorder.consults
        external = recorder.external
        unknown = context.unknown

        def note_unknown(reason: str):
            if consults.replaying():
                return
            if not recorder.pure:
                recorder.havoc.add(reason)
            unknown(reason)
        context.unknown = note_unknown
        if name in context.anchors:
            context.anchored_location = lambda node: I.ANCHOR
        interface_effect = context.interface_effect
        context.interface_effect = lambda *args: recorder.observe_call(lambda: interface_effect(*args))
        select = context.select
        exits = ('return:' + name, 'error-return:' + name)

        def select_exits(states: list[C.State], site: str) -> list[C.State]:
            if site in exits and context.active == [name] and len(states) > 1:
                return list(context.distinct(states).values())
            return select(states, site)
        context.select = select_exits
        use = K.Primitive(consults, context.use, external, 'use', lambda args: args[1], lambda args: [])

        def pure_use(state: C.State, value: C.Value, write: bool = False):
            if write:
                return use(state, value, write)
            recorder.pure += 1
            try:
                return use(state, value, write)
            finally:
                recorder.pure -= 1
        context.use = pure_use
        memory_load = context.memory_load

        def pure_load(*args, **kwargs):
            recorder.pure += 1
            try:
                return memory_load(*args, **kwargs)
            finally:
                recorder.pure -= 1
        context.memory_load = pure_load
        normalize = context.normalize

        def mark_loop(state: C.State):
            if state.trace is not None:
                state.trace = dataclasses.replace(state.trace, looped=True)
            normalize(state)
        context.normalize = mark_loop
        context.free = K.Primitive(consults, context.free, external, 'free', lambda args: args[1], lambda args: [args[1], args[2]])
        context.memory_store = K.Primitive(consults, context.memory_store, external, 'store', lambda args: args[1], lambda args: [args[2]])
        union, replace, forget = C.union, dataclasses.replace, C.forget_written_bytes
        interface_free = C.INTERFACE_EFFECTS['allocator-free']
        C.union, dataclasses.replace = K.recording_union(union), K.recording_replace(replace)
        C.forget_written_bytes = K.Primitive(consults, forget, external, 'forget', lambda args: args[1], lambda args: [])
        C.INTERFACE_EFFECTS['allocator-free'] = K.Primitive(consults, interface_free, external, 'interface-free',
                                                            lambda args: interface_memory(args[5]) if args[0] is context else C.Value(),
                                                            lambda args: [interface_memory(args[5]), args[3]])
        try:
            state, args = recorder.entry()
            entry_state = C.clone_state(state)
            normal, errors = context.function(fn, state, args, name)
        finally:
            C.union, dataclasses.replace, C.forget_written_bytes = union, replace, forget
            C.INTERFACE_EFFECTS['allocator-free'] = interface_free
            consults.recording = False
        return I.read_off(recorder, entry_state, normal, errors)

    def anchored(self, node: C.Instruction, name: str) -> C.Location | None:
        checker = self.checker
        if checker.inference is not None and checker.inference.name in checker.anchors:
            return I.ANCHOR
        stack = checker.active + [name]
        for depth in range(1, len(stack)):
            if stack[depth] in checker.anchors:
                return C.instruction_location(checker.call_sites[depth - 1] if depth - 1 < len(checker.call_sites) else node)
        return None

    def at(self, loc):
        return self.anchor if self.anchor is not None and loc is not None and loc != I.INPUT_BORROW else loc

    def entry_for(self, name: str, context: I.Context) -> I.Inferred | str:
        key = name + context.key()
        if key not in self.memo.entries:
            if self.depth >= INFERENCE_DEPTH:
                return 'inference-depth'
            if context.shapes:
                variants = self.memo.variants.setdefault(name, set())
                if len(variants) >= SHAPE_VARIANTS:
                    return 'shape-variants'
                variants.add(key)
        entry = self.entry(name, context)
        if isinstance(entry, InProgress):
            return 'recursive'
        if isinstance(entry, I.Opaque):
            return 'opaque:' + entry.reason
        return entry

    def normalize_sites(self, state: C.State, sites: set[str]):
        local = {site: count for site, count in state.generation.items() if site not in sites}
        state.generation = {site: count for site, count in state.generation.items() if site in sites}
        self.checker.normalize(state)
        state.generation.update(local)

    def fall(self, state: C.State, reason: str) -> list[tuple[C.State, C.Value]] | None:
        self.counts['fallback:' + reason] += 1
        checker = self.checker
        if checker.inference is not None and len(checker.active) > CONTEXT_DEPTH:
            checker.unknown('summary-context:' + reason.split(':', 1)[0])
            return [(state, C.Value(poison=True))]
        return None

    def apply(self, state: C.State, node: C.Instruction, args: list[C.Value], name: str, frame: str) -> list[tuple[C.State, C.Value]] | None:
        checker = self.checker
        callee = checker.functions[name][0]
        if node.operands is not None and node.result_type == 'mem.Allocator' and callee.declaration == DEBUG_ALLOCATOR_DECLARATION:
            return self.fall(state, 'allocator-handle')
        context = I.Context()
        for index, (parameter, argument) in enumerate(zip((node for node in callee.body if node.tag == 'arg'), args)):
            text = parameter.text if parameter.operands is None else parameter.result_type or ''
            if shaped(argument, 'token' if C.pointer_type(text) or 'mem.Allocator' in text else 'scalar'):
                continue
            poison = poison_shape(argument)
            if poison is None:
                return self.fall(state, 'shape')
            context = context.with_shape(S.Path(S.Param(index)), poison)
        while True:
            entry = self.entry_for(name, context)
            if isinstance(entry, str):
                return self.fall(state, entry)
            if len(args) != entry.summary.parameters:
                return self.fall(state, 'shape')
            actuals = Actuals(state, args, entry, checker.inference)
            found = actuals.mismatch(entry.inputs)
            if found is None:
                break
            path, poison = found
            if poison is None or context.shape(path) is not None:
                return self.fall(state, 'shape')
            context = context.with_shape(path, poison)
        specialized = actuals.specialization()
        if specialized != entry.context:
            entry = self.entry_for(name, specialized)
            if isinstance(entry, str):
                return self.fall(state, entry)
            actuals = Actuals(state, args, entry, checker.inference)
            if actuals.mismatch(entry.inputs) is not None:
                return self.fall(state, 'shape')
        if entry.growth is not None:
            facts = object.__getattribute__(state, 'kind')
            if isinstance(facts, K.FactDict):
                facts.consults.read_size(dict.__len__(facts) + entry.growth)
            if dict.__len__(facts) + entry.growth > C.REGION_LIMIT:
                return self.fall(state, 'region-budget')
        if any(actuals.concrete(item) for item in entry.residual):
            return self.fall(state, 'sensitivity')
        outcome = S.applicability(entry.summary, actuals, strict=checker.strict)
        if isinstance(outcome, S.Fallback):
            return self.fall(state, outcome.reason)
        reason = self.exactness(entry, actuals)
        if reason is not None:
            return self.fall(state, reason)
        if entry.unproven and any(S.evaluate_guard(replay.exit.guard, actuals) is False for replay in entry.exits + entry.dead_ends):
            return self.fall(state, 'guard')
        if any(getattr(state, table) for table in entry.cleared):
            return self.fall(state, 'cleared')
        self.counts['applied'] += 1
        self.applied[name] += 1
        if checker.inference is not None:
            checker.inference.dependencies.add(S.Dependency(name, entry.digest))
        return self.replay(state, node, args, name, frame, entry, actuals)

    def alternatives(self, entry: I.Inferred, actuals: Actuals) -> list[I.ExitReplay] | str:
        kept = []
        for replay in entry.exits + entry.dead_ends:
            truth = S.evaluate_guard(replay.exit.guard, actuals)
            if truth is False:
                continue
            if truth is S.UNKNOWN:
                return 'guard'
            kept.append(replay)
        return kept

    def exactness(self, entry: I.Inferred, actuals: Actuals) -> str | None:
        for region, kind in entry.kinds:
            if actuals.state.kind.get(region, kind) != kind:
                return 'sensitivity'
        replays = self.alternatives(entry, actuals)
        if isinstance(replays, str):
            return replays
        for replay in replays:
            for step in replay.steps:
                for path in step_paths(step):
                    if actuals.resolve(path) is S.UNKNOWN:
                        return 'resolution'
            for atom in replay.result.atoms:
                if atom.path is not None and actuals.resolve(atom.path) is S.UNKNOWN:
                    return 'resolution'
            for rebuild in [replay.result] + [step.value for step in replay.steps if isinstance(step, (I.FreeStep, I.StoreStep))]:
                if isinstance(rebuild.origin, S.Path):
                    places = actuals.resolve(rebuild.origin)
                    if places is S.UNKNOWN or len(places) != 1:
                        return 'resolution'
                if rebuild.source is not None and actuals.value_at(rebuild.source) is None:
                    return 'resolution'
        for place in entry.byte_places:
            if actuals.resolve(place) is S.UNKNOWN:
                return 'resolution'
        return None

    def tokens(self, path: S.Path, meta: I.Meta, frame_id: str, actuals: Actuals) -> frozenset[C.Token]:
        places = actuals.resolve(path)
        assert places is not S.UNKNOWN
        out = set()
        for place in places:
            token = place.token
            if isinstance(token, tuple):
                raise S.SummaryError(f'{path!r} names an argument value, not storage')
            if isinstance(token, str):
                region, base, borrow, identity = token, (), self.at(meta.borrow), meta.identity or ''
            else:
                region, base, borrow, identity = token.region, token.path, token.borrow, token.identity
            if meta.borrow is not None:
                borrow = self.at(meta.borrow)
            if meta.identity is not None:
                identity = frame_id + meta.identity if meta.relative else meta.identity
            out.add(C.Token(region, base + I.checker_steps(place.steps), borrow, identity))
        return frozenset(out)

    def build(self, rebuild: I.Rebuild, frame_id: str, regions: dict[str, str], actuals: Actuals) -> C.Value:
        tokens: set[C.Token] = set()
        for atom in rebuild.atoms:
            if atom.fresh is not None:
                tokens.add(C.Token(regions[atom.fresh], (), self.at(atom.meta.borrow) or (0, 0), atom.meta.identity or ''))
            else:
                tokens |= self.tokens(atom.path, atom.meta, frame_id, actuals)
        origin = None
        if isinstance(rebuild.origin, I.LocalOrigin):
            origin = regions[rebuild.origin.region], rebuild.origin.path
        elif rebuild.origin is not None:
            places = actuals.resolve(rebuild.origin)
            if places is S.UNKNOWN or len(places) != 1:
                raise S.SummaryError(f'origin {rebuild.origin!r} does not resolve to one place')
            origin = actuals.cell(next(iter(places)))
        built = C.Value(frozenset(tokens), origin=origin, length=rebuild.length, constant=rebuild.constant, poison=rebuild.poison,
                        array=rebuild.array)
        if rebuild.source is None:
            return built
        actual = actuals.value_at(rebuild.source)
        assert actual is not None
        built = dataclasses.replace(built, **{name: K.peek(actual, name) for name in rebuild.copied})
        return K.retaint(built, actual, rebuild.copied)

    def handle(self, path: S.Path, actuals: Actuals) -> C.Value:
        value = actuals.value_at(path)
        assert value is not None
        return value

    def run(self, state: C.State, replay: I.ExitReplay, entry: I.Inferred, node: C.Instruction, args: list[C.Value],
            name: str, frame_id: str, actuals: Actuals) -> C.Value | None:
        checker = self.checker
        parameters = [arg for arg in checker.functions[name][0].body if arg.tag == 'arg']
        state.callers.append(C.Frame(state.env, state.assumptions))
        state.env = {}
        state.assumptions = {}
        for parameter, argument in zip(parameters, args):
            state.env[parameter.number] = argument
            if C.byte_type(parameter.text if parameter.operands is None else parameter.result_type or ''):
                state.byte_regions.update(token.region for token in argument.tokens)
        for region, kind in entry.kinds:
            state.kind.setdefault(region, kind)
        state.byte_regions.update(entry.byte_regions)
        for place in entry.byte_places:
            state.byte_regions.update(token.region for token in self.tokens(place, I.Meta(None, None), frame_id, actuals))
        checker.active.append(name)
        checker.call_sites.append(node)
        regions: dict[str, str] = {}
        try:
            for step in replay.steps:
                if not checker.visit():
                    return None
                self.step(state, step, frame_id, regions, actuals)
            for relative, status, uncertain in replay.internal:
                region = regions[relative]
                if status is not None:
                    state.status[region] = self.at(status)
                if uncertain:
                    state.uncertain.add(region)
            result = self.build(replay.result, frame_id, regions, actuals)
        finally:
            checker.call_sites.pop()
            checker.active.pop()
        return result

    def step(self, state: C.State, step: I.Step, frame_id: str, regions: dict[str, str], actuals: Actuals):
        checker = self.checker
        match step:
            case I.SlotStep(relative):
                region = C.fresh(state, I.local_site(relative, frame_id))
                regions[relative] = region
                state.kind[region] = 'stack'
            case I.LoopSlotStep(relatives):
                for relative in relatives:
                    region = C.fresh(state, I.local_site(relative, frame_id))
                    regions[relative] = region
                    state.kind[region] = 'stack'
            case I.AllocStep(event, relative, handle, byte, length, provided):
                provider = self.handle(handle, actuals)
                state.loc = self.at(event.at)
                region = C.fresh(state, I.local_site(relative, frame_id))
                regions[relative] = region
                state.kind[region] = 'heap'
                if byte:
                    state.byte_regions.add(region)
                if provided:
                    state.allocation_providers[region] = C.interface_provider(provider)
                state.owner[region] = C.handle_regions(provider)
                state.extent[region] = event.extent
                if length is not None:
                    state.allocation_lengths[region] = length
                state.status.pop(region, None)
                state.uncertain.discard(region)
            case I.UseStep(event, meta):
                state.loc = self.at(event.at)
                checker.use(state, C.Value(self.tokens(event.path, meta, frame_id, actuals)), event.write)
            case I.FreeStep(event, meta, value, interface):
                state.loc = self.at(event.at)
                freed = dataclasses.replace(self.build(value, frame_id, regions, actuals),
                                            tokens=self.tokens(event.path, meta, frame_id, actuals))
                handle = self.handle(event.provider.path, actuals)
                if not interface:
                    checker.free(state, freed, handle, event.extent, self.at(event.at))
                    return
                C.INTERFACE_EFFECTS['allocator-free'](checker, state, None, handle, None, [C.Value(), freed, C.Value(), C.Value()], frame_id)
            case I.StoreStep(event, meta, value, store_type, definite):
                state.loc = self.at(event.at)
                pointer = C.Value(self.tokens(event.dst, meta, frame_id, actuals))
                checker.memory_store(state, pointer, self.build(value, frame_id, regions, actuals), definite=definite, store_type=store_type)
            case I.EventStep(S.Diag(rule, borrow, invalidated, use)):
                borrow, invalidated, use = self.at(borrow), self.at(invalidated), self.at(use)
                if rule in ('R1', 'R2'):
                    checker.reject(state, (rule, borrow, invalidated, use))
                else:
                    checker.violation(state, rule, borrow, invalidated, use)
            case I.EventStep(S.Unproven(reason)):
                checker.unknown(reason)
            case I.TrustStep(S.Trust(ids), instances):
                checker.contracts.update(ids)
                checker.contract_instances.update(instances)

    def replay(self, state: C.State, node: C.Instruction, args: list[C.Value], name: str, frame: str, entry: I.Inferred,
               actuals: Actuals) -> list[tuple[C.State, C.Value]]:
        checker = self.checker
        frame_id = frame + '/' + node.number
        before = state.loc
        self.anchor = self.anchored(node, name)
        replays = self.alternatives(entry, actuals)
        assert not isinstance(replays, str)
        observed = entry.observations
        checker.reached_instances |= observed.reached
        checker.discharged |= observed.discharged | {name}
        checker.interpreted_instances |= observed.interpreted
        if checker.inference is not None:
            checker.inference.pure += 1
        try:
            for reason in entry.unproven:
                checker.unknown(reason)
        finally:
            if checker.inference is not None:
                checker.inference.pure -= 1
        for requirement in entry.requirements:
            provider = C.interface_provider(self.handle(requirement.place, actuals))
            if provider is not None and provider.constructor == C.ALLOCATOR_INTERFACE:
                checker.requirements.add((requirement.kind, provider.region, (), ()))
        exits: list[C.State] = []
        sites = set(state.generation)
        for replay in replays:
            target = C.clone_state(state)
            result = self.run(target, replay, entry, node, args, name, frame_id, actuals)
            if result is None or replay.exit.kind == 'noreturn':
                if result is not None and checker.inference is not None and target.trace is not None:
                    checker.inference.dead_end(target)
                continue
            target.env.clear()
            target.assumptions.clear()
            target.flow = 'return'
            if replay.exit.kind == 'error':
                errors = replay.exit.errors
                constant = next(iter(errors)) if errors != S.ANY_ERROR and len(errors) == 1 else None
                target.result = C.Value(exit_kind='error', constant=None if constant is None else C.ErrorName(constant))
            else:
                target.result = dataclasses.replace(result, exit_kind=replay.exit.kind)
            if replay.looped:
                self.normalize_sites(target, sites)
            exits.append(target)
        errors = checker.select([C.clone_state(exit) if exit.result.exit_kind == 'unknown' else exit
                                 for exit in exits if exit.result.exit_kind in ('error', 'unknown')], 'error-return:' + name)
        normal = checker.select([exit for exit in exits if exit.result.exit_kind != 'error'], 'return:' + name)
        fallible = C.error_union_call(node)
        outcomes = []
        for exit in normal:
            result = exit.result
            outcomes.append((checker.resume(exit, before), dataclasses.replace(result, exit_kind='success') if fallible else result))
        for exit in errors:
            result = exit.result if exit.result.exit_kind == 'error' else C.Value(exit_kind='error')
            outcomes.append((checker.resume(exit, before), result))
        return outcomes
