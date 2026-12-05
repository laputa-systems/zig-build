import dataclasses
from collections import Counter
from dataclasses import dataclass, field

if __package__:
    from . import checker as C
    from . import summary as S
    from . import summary_infer as I
else:
    import checker as C
    import summary as S
    import summary_infer as I

DEBUG_ALLOCATOR_DECLARATION = 'std:heap/debug_allocator.zig::@14227'
CONTEXT_DEPTH = 2
INFERENCE_DEPTH = 8


class InProgress:
    pass


IN_PROGRESS = InProgress()

type Entry = I.Inferred | I.Opaque | InProgress
type ArgCell = tuple[str, int]


@dataclass
class Memo:
    entries: dict[str, Entry] = field(default_factory=dict)


def bare(state: C.State, region: str, text: str) -> bool:
    if (region in state.allocation_lengths or region in state.reviewed_backings or region in state.word_contents
            or (region in state.byte_regions and not C.byte_type(text))):
        return False
    if any(key[0] == region for key in state.byte_contents) or any(token.region == region for token in state.suspended):
        return False
    for key in (*state.maps, *state.lists, *state.list_storage):
        if any(cell[0] == region for cell in key):
            return False
    if region in state.list_storage.values() or any(region in summary.tables for summary in state.maps.values()):
        return False
    return not any(slot is not None and slot[0] == region for slot in state.arena_slots.values())


def equivalent(state: C.State, value: C.Value, shape: str, kind: str, text: str) -> bool:
    if (value.fields or value.constant is not None or value.poison or value.initialization != 'definite'
            or value.length != 'unknown' or value.array is not None or value.exit_kind != 'normal'):
        return False
    if shape == 'scalar':
        return not value.tokens
    if len(value.tokens) != 1:
        return False
    token, = value.tokens
    if token.region.endswith(C.SUMMARY) or any(index == '?' for _, index in token.path) or not bare(state, token.region, text):
        return False
    return kind != 'provider' or token.region.startswith('param:')


class Actuals:
    def __init__(self, state: C.State, args: list[C.Value], entry: I.Inferred, recorder: I.Recorder | None):
        self.state = state
        self.args = args
        self.inputs = {item.path: item for item in entry.inputs}
        self.cache: dict[S.Path, S.Resolution] = {}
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

    def concrete(self, item: S.Sensitivity) -> bool:
        known = self.inputs.get(item.path)
        value = self.value_at(item.path)
        return known is None or value is None or not equivalent(self.state, value, known.shape, known.kind, known.text)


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
    return paths


class Engine:
    def __init__(self, checker: C.Checker, memo: Memo | None = None, depth: int = 0):
        self.checker = checker
        self.memo = memo if memo is not None else Memo()
        self.depth = depth
        self.counts: Counter[str] = Counter()

    def entry(self, name: str) -> Entry:
        if name not in self.memo.entries:
            self.memo.entries[name] = IN_PROGRESS
            self.memo.entries[name] = self.infer(name)
        return self.memo.entries[name]

    def infer(self, name: str) -> I.Inferred | I.Opaque:
        base = self.checker
        context = C.Checker(base.functions, list(base.root_prefixes), base.source_for, base.strict, base.visit_budget,
                            base.alternatives, sqlite=base.sqlite, corpus=base.corpus, summaries='general')
        context.engine = Engine(context, self.memo, self.depth + 1)
        fn = base.functions[name][0]
        if fn.unsupported_identity:
            return I.Opaque('instance-identity')
        recorder = I.Recorder(context, fn)
        context.inference = recorder
        context.active = [name]
        context.reached_instances = {name}
        state, args = recorder.entry()
        entry_state = C.clone_state(state)
        normal, errors = context.function(fn, state, args, name)
        return I.read_off(recorder, entry_state, normal, errors)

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
        for parameter, argument in zip((node for node in callee.body if node.tag == 'arg'), args):
            text = parameter.text if parameter.operands is None else parameter.result_type or ''
            shape = 'token' if C.pointer_type(text) or 'mem.Allocator' in text else 'scalar'
            if text != 'bool' and not equivalent(state, argument, shape, I.input_kind(text), text):
                return self.fall(state, 'sensitivity')
        if name not in self.memo.entries and self.depth >= INFERENCE_DEPTH:
            return self.fall(state, 'inference-depth')
        entry = self.entry(name)
        if isinstance(entry, InProgress):
            return self.fall(state, 'recursive')
        if isinstance(entry, I.Opaque):
            return self.fall(state, 'opaque:' + entry.reason)
        if len(args) != entry.summary.parameters:
            return self.fall(state, 'sensitivity')
        actuals = Actuals(state, args, entry, checker.inference)
        outcome = S.applicability(entry.summary, actuals, strict=checker.strict)
        if isinstance(outcome, S.Fallback):
            return self.fall(state, outcome.reason)
        reason = self.exactness(entry, actuals)
        if reason is not None:
            return self.fall(state, reason)
        self.counts['applied'] += 1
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
                return 'sensitivity'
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
                        return 'sensitivity'
            for atom in replay.result.atoms:
                if atom.path is not None and actuals.resolve(atom.path) is S.UNKNOWN:
                    return 'sensitivity'
            for rebuild in [replay.result] + [step.value for step in replay.steps if isinstance(step, (I.FreeStep, I.StoreStep))]:
                if isinstance(rebuild.origin, S.Path):
                    places = actuals.resolve(rebuild.origin)
                    if places is S.UNKNOWN or len(places) != 1:
                        return 'sensitivity'
        for place in entry.byte_places:
            if actuals.resolve(place) is S.UNKNOWN:
                return 'sensitivity'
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
                region, base, borrow, identity = token, (), meta.borrow, meta.identity or ''
            else:
                region, base, borrow, identity = token.region, token.path, token.borrow, token.identity
            if meta.borrow is not None:
                borrow = meta.borrow
            if meta.identity is not None:
                identity = frame_id + meta.identity if meta.relative else meta.identity
            out.add(C.Token(region, base + I.checker_steps(place.steps), borrow, identity))
        return frozenset(out)

    def build(self, rebuild: I.Rebuild, frame_id: str, regions: dict[str, str], actuals: Actuals) -> C.Value:
        tokens: set[C.Token] = set()
        for atom in rebuild.atoms:
            if atom.fresh is not None:
                tokens.add(C.Token(regions[atom.fresh], (), atom.meta.borrow or (0, 0), atom.meta.identity or ''))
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
        return C.Value(frozenset(tokens), origin=origin, length=rebuild.length, constant=rebuild.constant, poison=rebuild.poison)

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
                    state.status[region] = status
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
            case I.AllocStep(event, relative, handle, byte, length, provided):
                provider = self.handle(handle, actuals)
                state.loc = event.at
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
                state.loc = event.at
                checker.use(state, C.Value(self.tokens(event.path, meta, frame_id, actuals)), event.write)
            case I.FreeStep(event, meta, value):
                state.loc = event.at
                freed = dataclasses.replace(self.build(value, frame_id, regions, actuals),
                                            tokens=self.tokens(event.path, meta, frame_id, actuals))
                checker.free(state, freed, self.handle(event.provider.path, actuals), event.extent, event.at)
            case I.StoreStep(event, meta, value, store_type, definite):
                state.loc = event.at
                pointer = C.Value(self.tokens(event.dst, meta, frame_id, actuals))
                checker.memory_store(state, pointer, self.build(value, frame_id, regions, actuals), definite=definite, store_type=store_type)
            case I.EventStep(S.Diag(rule, borrow, invalidated, use)):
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
        replays = self.alternatives(entry, actuals)
        assert not isinstance(replays, str)
        observed = entry.observations
        checker.reached_instances |= observed.reached
        checker.discharged |= observed.discharged | {name}
        checker.interpreted_instances |= observed.interpreted
        for requirement in entry.requirements:
            provider = C.interface_provider(self.handle(requirement.place, actuals))
            if provider is not None and provider.constructor == C.ALLOCATOR_INTERFACE:
                checker.requirements.add((requirement.kind, provider.region, (), ()))
        exits: list[C.State] = []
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
