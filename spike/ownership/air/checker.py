import dataclasses
import re
from collections.abc import Callable, Iterable
from typing import Literal, TypedDict

if __package__:
    from .contracts import match as contract_match
    from .parser import Function, Instruction
else:
    from contracts import match as contract_match
    from parser import Function, Instruction


type Count = int | Literal['many']


class CheckResult(TypedDict):
    function: str
    verdict: str
    violations: list[tuple[str, tuple[int, int], tuple[int, int], tuple[int, int]]]
    unproven: list[str]
    contracts: list[str]
    contract_instances: list[str]
    missing: list[str]
    unresolved: list[tuple[str, tuple[int, int], str]]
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
    borrow: tuple[int, int]
    identity: str = ''


type SliceLength = int | Literal['zero', 'unknown']
type Initialization = Literal['definite', 'partial']
type Constant = bool | int | str | None


@dataclasses.dataclass
class Value:
    tokens: frozenset[Token] = frozenset()
    fields: tuple[Value, ...] = ()
    origin: tuple[str, tuple[tuple[str, int | str], ...]] | None = None
    poison: bool = False
    exit_kind: str = 'normal'
    length: SliceLength = 'unknown'
    constant: Constant = None
    initialization: Initialization = 'definite'


def aggregate(fields: tuple[Value, ...]) -> Value:
    return Value(frozenset(token for field in fields for token in field.tokens), fields,
                 poison=any(field.poison for field in fields))


def empty(value: Value) -> bool:
    return (not value.tokens and not value.fields and not value.poison and value.origin is None
            and value.exit_kind == 'normal' and value.length == 'unknown' and value.constant is None
            and value.initialization == 'definite')


type Path = tuple[tuple[str, int | str], ...]
type TokenKey = tuple[str, tuple[tuple[str, str], ...], tuple[int, int], str]
type PlaceKey = tuple[str, tuple[tuple[str, str], ...]]
type Canonical = tuple[tuple[TokenKey, ...], tuple[Canonical, ...], tuple[str, Path] | None, bool, str, SliceLength, Constant, Initialization]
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
    constants = {v.constant for v in values}
    initializations = {v.initialization for v in values}
    return Value(frozenset(t for v in values for t in v.tokens), fields, origins.pop() if len(origins) == 1 else None,
                 any(v.poison for v in values) or len(lengths) > 1 or absent, kinds.pop() if len(kinds) == 1 else 'normal',
                 slice_lengths.pop() if len(slice_lengths) == 1 else 'unknown', constants.pop() if len(constants) == 1 else None,
                 'partial' if absent or 'partial' in initializations else 'definite')


@dataclasses.dataclass
class MapSummary:
    keys: frozenset[Token] = frozenset()
    tables: frozenset[str] = frozenset()
    empty: bool = True


@dataclasses.dataclass
class State:
    env: dict[str, Value] = dataclasses.field(default_factory=dict)
    memory: dict[tuple[str, tuple[tuple[str, int | str], ...]], Value] = dataclasses.field(default_factory=dict)
    status: dict[str, tuple[int, int]] = dataclasses.field(default_factory=dict)
    uncertain: set[str] = dataclasses.field(default_factory=set)
    kind: dict[str, str] = dataclasses.field(default_factory=dict)
    owner: dict[str, frozenset[str]] = dataclasses.field(default_factory=dict)
    extent: dict[str, str] = dataclasses.field(default_factory=dict)
    generation: dict[str, int] = dataclasses.field(default_factory=dict)
    suspended: dict[Token, tuple[str, tuple[int, int]]] = dataclasses.field(default_factory=dict)
    errors: dict[str, list[State]] = dataclasses.field(default_factory=dict)
    checks: dict[str, tuple[str, bool]] = dataclasses.field(default_factory=dict)
    success: dict[str, bool] = dataclasses.field(default_factory=dict)
    assumptions: dict[str, bool] = dataclasses.field(default_factory=dict)
    initialized: set[tuple[str, tuple[tuple[str, int | str], ...]]] = dataclasses.field(default_factory=set)
    byte_regions: set[str] = dataclasses.field(default_factory=set)
    maps: dict[frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], MapSummary] = dataclasses.field(default_factory=dict)
    lists: dict[frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], tuple[Count, Count]] = dataclasses.field(default_factory=dict)
    callers: list['Frame'] = dataclasses.field(default_factory=list)
    merges: frozenset[str] = frozenset()
    loc: tuple[int, int] = (0, 0)
    flow: str = ''
    result: Value = dataclasses.field(default_factory=Value)


@dataclasses.dataclass
class Frame:
    env: dict[str, Value]
    checks: dict[str, tuple[str, bool]] = dataclasses.field(default_factory=dict)
    success: dict[str, bool] = dataclasses.field(default_factory=dict)
    assumptions: dict[str, bool] = dataclasses.field(default_factory=dict)
    errors: dict[str, list[State]] = dataclasses.field(default_factory=dict)


def clone_errors(errors: dict[str, list[State]]) -> dict[str, list[State]]:
    return {key: [clone_state(state) for state in states] for key, states in errors.items()}


def clone_map(map_key: frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], summary: MapSummary) -> tuple[frozenset[tuple[str, tuple[tuple[str, int | str], ...]]], MapSummary]:
    return map_key, MapSummary(frozenset(summary.keys), frozenset(summary.tables), summary.empty)


def clone_frame(frame: Frame) -> Frame:
    return Frame(dict(frame.env), dict(frame.checks), dict(frame.success), dict(frame.assumptions), clone_errors(frame.errors))


def clone_state(state: State) -> State:
    return State(env=dict(state.env), memory=dict(state.memory), status=dict(state.status), uncertain=set(state.uncertain),
                 kind=dict(state.kind), owner=dict(state.owner), extent=dict(state.extent), generation=dict(state.generation), suspended=dict(state.suspended),
                 errors=clone_errors(state.errors), checks=dict(state.checks), success=dict(state.success), assumptions=dict(state.assumptions), initialized=set(state.initialized),
                 byte_regions=set(state.byte_regions), maps=dict(clone_map(key, summary) for key, summary in state.maps.items()),
                 lists=dict(state.lists), callers=[clone_frame(frame) for frame in state.callers], merges=state.merges,
                 loc=state.loc, flow=state.flow, result=state.result)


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


def pointer_type(text: str) -> bool:
    return bool(re.search(r'(^|[,( <])(?:\*|\[\*|\[\]|\?\*|\?\[)', text))


def byte_type(text: str) -> bool:
    return bool(re.search(r'\[\]\s*(?:const\s+)?u8|\[\*\]\s*(?:const\s+)?u8|\[\d+\]\s*(?:const\s+)?u8', text))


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


class Checker:
    def __init__(self, functions: dict[str, list[Function]], root_prefixes: list[str], source_for: Callable[[str], str], strict: bool = False, visit_budget: int = 2000000, alternatives: int = 4, *, sqlite: bool = False):
        self.functions = functions
        self.sqlite = sqlite
        self.root_prefixes = tuple(root_prefixes)
        self.source_for = source_for
        self.strict = strict
        self.visit_budget = visit_budget
        self.alternatives = alternatives
        self.unproven: set[str] = set()
        self.violations: set[tuple[str, tuple[int, int], tuple[int, int], tuple[int, int]]] = set()
        self.contracts: set[str] = set()
        self.contract_instances: set[str] = set()
        self.missing: set[str] = set()
        self.unresolved: set[tuple[str, tuple[int, int], str]] = set()
        self.requirements: set[Requirement] = set()
        self.discharged: set[str] = set()
        self.visits = 0
        self.active: list[str] = []
        self.exit_stack: list[list[tuple[State, Value]]] = []
        self.peak_alternatives = 0
        self.merges: set[str] = set()
        self.iterations = 0
        self.canonical_cache: CanonicalCache = {}
        self.teardown_depth = 0

    def unknown(self, reason: str):
        self.unproven.add(reason)

    def violation(self, state: State, rule: str, borrow: tuple[int, int], invalidated: tuple[int, int], use: tuple[int, int]):
        if state.merges:
            self.unknown('merged-alternatives:' + ','.join(sorted(state.merges)))
        else:
            self.violations.add((rule, borrow, invalidated, use))

    def use(self, state: State, value: Value, write: bool = False):
        if value.poison:
            self.unknown('unknown-provenance')
        for token in value.tokens:
            if state.kind.get(token.region) == 'param':
                self.requirements.add(('live', token.region, token.path, ()))
            dead = state.status.get(token.region)
            if dead and token.region in state.uncertain:
                self.unknown('maybe-dead')
            elif dead:
                self.violations.add(('R1', token.borrow, dead, state.loc))
            if self.strict and token in state.suspended:
                certainty, at = state.suspended[token]
                if certainty == 'definite':
                    self.violation(state, 'R4', token.borrow, at, state.loc)
                else:
                    self.unknown('possible-overlap')
            if write and self.strict:
                for candidate in set(t for val in list(state.env.values()) + list(state.memory.values()) for t in val.tokens):
                    if candidate == token or candidate.region != token.region:
                        continue
                    if len(candidate.path) < len(token.path) and candidate.path == token.path[:len(candidate.path)]:
                        continue
                    certainty = overlap(candidate.path, token.path)
                    if certainty:
                        state.suspended[candidate] = (certainty, state.loc)

    def scalar(self, state: State, tag: str, operands: list[str]) -> Value:
        values = [self.value(state, operand) for operand in operands]
        constants = [value.constant for value in values]
        if tag in ('bool_not', 'not') and len(constants) == 1 and isinstance(constants[0], bool):
            return Value(constant=not constants[0])
        if tag in ('is_non_null', 'is_null') and values:
            value = values[-1]
            if value.constant is False:
                known = False
            elif value.tokens or value.constant is True:
                known = True
            else:
                return Value()
            return Value(constant=known if tag == 'is_non_null' else not known)
        if tag == 'int_from_bool' and constants and isinstance(constants[0], bool):
            return Value(constant=int(constants[0]))
        binary = {
            'add': lambda a, b: a + b, 'sub': lambda a, b: a - b, 'mul': lambda a, b: a * b,
            'div_trunc': lambda a, b: a // b if b else None, 'rem': lambda a, b: a % b if b else None,
            'bit_and': lambda a, b: a & b, 'bit_or': lambda a, b: a | b, 'xor': lambda a, b: a ^ b,
            'shl': lambda a, b: a << b, 'shr': lambda a, b: a >> b, 'min': min, 'max': max,
        }
        if tag in binary and len(constants) >= 2 and all(isinstance(constant, int) for constant in constants[:2]):
            result = binary[tag](constants[0], constants[1])
            return Value() if result is None else Value(constant=result)
        comparisons = {
            'cmp_eq': lambda a, b: a == b, 'cmp_neq': lambda a, b: a != b,
            'cmp_lt': lambda a, b: a < b, 'cmp_lte': lambda a, b: a <= b,
            'cmp_gt': lambda a, b: a > b, 'cmp_gte': lambda a, b: a >= b,
        }
        if tag in comparisons and len(constants) >= 2 and all(isinstance(constant, int) for constant in constants[:2]):
            return Value(constant=comparisons[tag](constants[0], constants[1]))
        return Value()

    def assume(self, state: State, ref: str, value: bool) -> bool:
        current = state.assumptions.get(ref)
        if current is not None and current != value:
            return False
        state.assumptions[ref] = value
        return True

    def value(self, state: State, operand: str) -> Value:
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
            numeric = re.fullmatch(r'[\w.\[\]()*? ]+,\s*(-?\d+)', typed[1])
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
            self.free(state, old, handle, 'many', state.loc, trusted=True)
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
            self.free(state, items, handle, 'many', state.loc, trusted=True)
            state.lists.pop(list_key, None)
        return Value()

    def normalize(self, state: State):
        for site, count in sorted(state.generation.items()):
            if count == CURRENT:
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

    def memory_load(self, state: State, pointer: Value) -> Value:
        if not pointer.tokens:
            self.unknown('unknown-provenance')
        self.use(state, pointer)
        value = union(load_cell(state.memory, token.region, token.path) for token in pointer.tokens)
        if len(pointer.tokens) == 1:
            t = next(iter(pointer.tokens))
            value.origin = (t.region, t.path)
        return value

    def memory_store(self, state: State, pointer: Value, value: Value, *, definite: bool = False):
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
            if unknown_index and not definite:
                stored = Value(value.tokens, value.fields, value.origin, value.poison, value.exit_kind, value.length, value.constant, 'partial')
            if strong:
                write_cell(state.memory, token.region, token.path, stored)
            else:
                write_cell(state.memory, token.region, token.path, union([read_cell(state.memory, token.region, token.path), stored]))
            state.initialized.add((token.region, token.path))
        if pointer.poison or not pointer.tokens:
            self.unknown('unknown-provenance')

    def free(self, state: State, value: Value, handle: Value, extent: str, loc: tuple[int, int], *, trusted: bool = False):
        if value.length == 'zero':
            return
        if value.poison or not value.tokens:
            if not trusted:
                self.unknown('unknown-provenance')
            return
        elementwise = value.origin is not None and any(step[0] == 'elem' for step in value.origin[1])
        ambiguous = len({token.region for token in value.tokens}) > 1 and not elementwise and not self.teardown_depth and not trusted

        def invalid(borrow: tuple[int, int], invalidated: tuple[int, int]):
            if trusted:
                return
            if ambiguous:
                self.unknown('ambiguous-free')
            else:
                self.violations.add(('R2', borrow, invalidated, loc))

        for token in value.tokens:
            kind = state.kind.get(token.region, 'unknown')
            if token.region in state.status and trusted:
                state.status[token.region] = loc
                state.uncertain.discard(token.region)
                continue
            if any(step[0] == 'field' for step in token.path):
                invalid(token.borrow, loc)
                continue
            if token.path:
                self.unknown('free-base')
                continue
            if token.region in state.status and token.region in state.uncertain:
                self.unknown('maybe-dead')
            elif token.region in state.status:
                invalid(token.borrow, state.status[token.region])
            elif kind in ('stack', 'global', 'const'):
                invalid(token.borrow, loc)
            elif kind == 'param':
                handles = tuple(sorted(handle_regions(handle)))
                if not handles:
                    self.unknown('allocator-handle')
                self.requirements.add(('free-capable', token.region, token.path, handles))
            elif kind != 'heap':
                self.unknown('unknown-provenance')
            elif not handle_regions(handle) or token.region not in state.owner:
                self.unknown('allocator-handle')
            elif not (state.owner[token.region] & handle_regions(handle)):
                invalid(token.borrow, loc)
            elif len(state.owner[token.region]) != 1 or len(handle_regions(handle)) != 1:
                self.unknown('possible-allocator-mismatch')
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

    def swiss_effect(self, state: State, node: Instruction, frame: str, effect: str, args: list[Value]) -> Value:
        if not args or not args[0].tokens or args[0].poison:
            self.unknown('unknown-provenance')
            for arg in args:
                self.use(state, arg)
            return Value(poison=True)
        map_key = frozenset((token.region, token.path) for token in args[0].tokens)
        summary = state.maps.get(map_key, MapSummary())
        handle = args[1] if len(args) > 1 else Value(poison=True)
        if effect == 'swiss-get':
            key = args[1] if len(args) > 1 else Value(poison=True)
            self.use(state, args[0])
            self.use(state, key)
            if summary.empty:
                return Value(constant=False)
            for token in summary.keys:
                self.use(state, Value(frozenset([token])))
            return Value()
        if effect == 'swiss-put':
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
            self.free(state, Value(frozenset([Token(table, (), state.loc)])), handle, 'many', state.loc, trusted=True)
        state.maps.pop(map_key, None)
        return Value()

    def btree_effect(self, state: State, node: Instruction, frame: str, effect: str, args: list[Value]) -> Value:
        def unsupported(reason: str) -> Value:
            self.unknown('btree-' + reason)
            return Value(poison=True)

        if not args or args[0].poison or len(args[0].tokens) != 1 or state.merges:
            return unsupported('receiver')
        receiver = args[0]
        tree = self.memory_load(state, receiver)
        if tree.poison or len(tree.fields) != 7:
            return unsupported('shape')
        used, root, stability, *_ = tree.fields
        token = next(iter(receiver.tokens))

        if token.region.endswith(SUMMARY) or any(index == '?' for _, index in token.path):
            return unsupported('receiver')

        def store_tree_fields(used: Value, root: Value, locks: int, prefix: Value, lowest: Value, highest: Value):
            guard = aggregate((Value(constant=locks),))
            self.memory_store(state, receiver, aggregate((used, root, guard, prefix, lowest, highest, tree.fields[6])))

        if len(stability.fields) != 1:
            return unsupported('lock-depth')
        lock_state = stability.fields[0].constant
        locks = 0 if lock_state == '.unlocked' else lock_state
        if type(locks) is not int or locks < 0:
            return unsupported('lock-depth')
        if effect in ('btree-lock', 'btree-unlock'):
            if effect == 'btree-unlock' and locks == 0:
                return unsupported('unbalanced-unlock')
            next_depth = locks + (1 if effect == 'btree-lock' else -1)
            store_tree_fields(used, root, next_depth, tree.fields[3], tree.fields[4], tree.fields[5])
            return Value()
        if effect != 'btree-get' and locks:
            return unsupported('locked-mutation')

        if used.constant == 0 and root.constant is False:
            if effect in ('btree-get', 'btree-clear'):
                return Value(constant=False) if effect == 'btree-get' else Value()
            key = args[2].constant
            owners = handle_regions(args[1])
            if type(key) is not int or not owners or args[1].poison:
                return unsupported('insertion')
            region = fresh(state, 'btree-leaf:' + frame + ':' + node.number)
            state.kind[region] = 'heap'
            state.owner[region] = owners
            state.extent[region] = 'one'
            write_cell(state.memory, region, (('field', 0),), Value(constant=key))
            write_cell(state.memory, region, (('field', 1),), args[3])
            leaf = Value(frozenset({Token(region, (), state.loc)}))
            store_tree_fields(Value(constant=1), leaf, 0, Value(), Value(constant=key), Value(constant=key))
            return Value()

        if used.constant != 1 or root.poison or len(root.tokens) != 1:
            return unsupported('shape')
        leaf = next(iter(root.tokens))
        if not leaf.region.startswith('btree-leaf:') or leaf.region.endswith(SUMMARY) or leaf.path:
            return unsupported('leaf')
        self.use(state, root)
        if leaf.region in state.status:
            return Value(poison=True)
        if effect == 'btree-get':
            key = args[1].constant
            stored_key = read_cell(state.memory, leaf.region, (('field', 0),)).constant
            if type(key) is not int or type(stored_key) is not int:
                return unsupported('key')
            if key != stored_key:
                return Value(constant=False)
            return Value(frozenset({Token(leaf.region, (('field', 1),), state.loc, frame + ':' + node.number)}))
        if effect != 'btree-clear':
            return unsupported('multi-entry-mutation')
        self.free(state, root, args[1], 'one', state.loc)
        store_tree_fields(Value(constant=0), Value(constant=False), 0, Value(constant=0),
                          Value(constant=False), Value(constant=False))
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
            if args[0].poison or args[0].tokens:
                return unsupported('open-options')
            return [(state, aggregate((fresh_value('sqlite-connection'), Value(constant=False))))]

        receiver = args[0]
        if effect not in ('sqlite-column', 'sqlite-dupe'):
            if len(receiver.tokens) != 1 or receiver.poison:
                return unsupported('receiver')
            address = next(iter(receiver.tokens))
            if address.region.endswith(SUMMARY) or any(index == '?' for _, index in address.path):
                return unsupported('receiver')
            if state.merges and (address.region, address.path) not in state.initialized:
                return unsupported('receiver')
            receiver = self.memory_load(state, receiver)
        if effect == 'sqlite-owned-deinit':
            if len(receiver.fields) != 1 or len(receiver.fields[0].fields) != 5:
                return unsupported('owned-value')
            self.free(state, receiver.fields[0].fields[3], args[1], 'many', state.loc)
            self.memory_store(state, args[0], Value(poison=True))
            return [(state, Value())]

        if effect in ('sqlite-prepare', 'sqlite-close'):
            kind, field = 'sqlite-connection', 0
        elif effect in ('sqlite-column', 'sqlite-dupe'):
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
            if any(child_kind == 'sqlite-statement'
                   and (state.merges or region in state.owner[child])
                   and (child not in state.status or child in state.uncertain)
                   for child, child_kind in state.kind.items()):
                return unsupported('outstanding-statements')
            invalidate(region)
            return [(state, Value())]
        if effect == 'sqlite-parameter-name':
            borrow = Value(frozenset({Token(region, (), state.loc)}))
            return [(clone_state(state), Value(constant=False)), (state, borrow)]
        if effect in ('sqlite-column', 'sqlite-dupe'):
            if effect == 'sqlite-dupe':
                owners = handle_regions(args[1])
                if not owners or args[1].poison:
                    return unsupported('allocator')
                payload = fresh_value('heap', owners)
                allocation = next(iter(payload.tokens)).region
                state.extent[allocation] = 'many'
                state.byte_regions.add(allocation)
            else:
                payload = Value(frozenset({Token(region, (), state.loc)}))
            value = aggregate((Value(), Value(), Value(), payload, payload))
            return [(state, aggregate((value,)) if effect == 'sqlite-dupe' else value)]

        self.use(state, receiver.fields[0])
        for child, child_kind in state.kind.items():
            if child_kind == 'sqlite-row' and region in state.owner[child] and child not in state.status:
                invalidate(child)
        if effect == 'sqlite-finalize':
            invalidate(region)
        if effect != 'sqlite-step':
            return [(state, Value())]
        error = clone_state(state)
        error.errors = {}
        state.errors[node.number] = [error]
        done = clone_state(state)
        row = fresh_value('sqlite-row', frozenset({region}))
        return [(done, Value(constant=False)), (state, aggregate((row,)))]

    def call(self, state: State, node: Instruction, args: list[Value], name: str | None, frame: str) -> list[tuple[State, Value]]:
        def done(value: Value) -> list[tuple[State, Value]]:
            return [(state, value)]
        if not name or len(self.functions.get(name, [])) != 1:
            self.unresolved.add((self.active[-1], state.loc, name or '<indirect>'))
            self.unknown('unresolved-callee')
            return done(Value(poison=True))
        contract = contract_match(name, sqlite=self.sqlite)
        if contract:
            identity, effect, _reason = contract
            self.contracts.add(identity)
            self.contract_instances.add(name)
            if effect != 'sqlite-step':
                state.success[node.number] = True
            if effect in ('allocate-one', 'allocate-many'):
                region = fresh(state, 'heap:' + frame + ':' + node.number)
                state.kind[region] = 'heap'
                if byte_type(node.text):
                    state.byte_regions.add(region)
                state.owner[region] = handle_regions(args[0]) if args else frozenset()
                if not state.owner[region]:
                    self.unknown('allocator-handle')
                state.extent[region] = effect.removeprefix('allocate-')
                state.status.pop(region, None)
                state.uncertain.discard(region)
                return done(Value(frozenset([Token(region, (), state.loc)])))
            if effect in ('free-one', 'free-many'):
                if len(args) > 1:
                    self.free(state, args[1], args[0], effect.removeprefix('free-'), state.loc)
                else:
                    self.unknown('missing-effect')
                return done(Value())
            if effect == 'allocator-handle':
                return done(args[0] if args else Value(poison=True))
            if effect == 'arena-init':
                return done(Value())
            if effect == 'allocator-deinit':
                handles = handle_regions(args[0]) if args else frozenset()
                if not handles:
                    self.unknown('allocator-handle')
                for region, owner in state.owner.items():
                    if owner & handles:
                        state.status[region] = state.loc
                        state.uncertain.discard(region)
                return done(Value())
            if effect in ('arena-reset', 'arena-deinit'):
                handles = handle_regions(args[0]) if args and effect == 'arena-reset' else frozenset([args[0].origin[0]]) if args and args[0].origin else frozenset()
                if not handles or effect == 'arena-deinit':
                    self.unknown('arena-origin')
                for region, owner in state.owner.items():
                    if owner & handles:
                        state.status[region] = state.loc
                        state.uncertain.discard(region)
                return done(Value())
            if effect == 'print' and not print_scope(node.text):
                self.unknown('contract-scope')
            if effect in ('print', 'panic'):
                for arg in args:
                    self.use(state, arg)
                return done(Value())
            if effect == 'observe':
                return done(Value())
            if effect == 'reads':
                for arg in args:
                    self.use(state, arg)
                return done(Value())
            if effect in ('swiss-get', 'swiss-put', 'swiss-deinit'):
                return done(self.swiss_effect(state, node, frame, effect, args))
            if effect.startswith('btree-'):
                return done(self.btree_effect(state, node, frame, effect, args))
            if effect.startswith('sqlite-'):
                return self.sqlite_effect(state, node, frame, effect, args)
            if effect.startswith('list-'):
                return done(self.list_effect(state, node, frame, effect, args))
        if not name.startswith(self.root_prefixes):
            self.missing.add(name)
            self.unknown('missing-effect')
            return done(Value(poison=True))
        if name in self.active:
            self.unknown('recursive-summary')
            return done(Value(poison=True))
        fallback = clone_state(state)
        fallback.errors = {}
        before = Frame(state.env, state.checks, state.success, state.assumptions, state.errors)
        before_loc = state.loc
        frame_id = frame + '/' + node.number
        state.env = {}
        state.checks = {}
        state.success = {}
        state.assumptions = {}
        state.errors = {}
        state.callers.append(before)
        self.active.append(name)
        self.discharged.add(name)
        normal, errors = self.function(self.functions[name][0], state, args, frame_id)
        self.active.pop()
        resumed_errors = [self.resume(error, frame_id, before_loc) for error in errors]
        if not resumed_errors:
            resumed_errors = [fallback]
        outcomes = []
        for exit_state, result in normal:
            outcome = self.resume(exit_state, frame_id, before_loc)
            outcome.env[node.number] = result
            outcome.errors[node.number] = [clone_state(error) for error in resumed_errors]
            outcome.success[node.number] = True
            outcomes.append((outcome, result))
        if not outcomes:
            fallback.env[node.number] = Value(poison=True)
            fallback.errors[node.number] = [clone_state(error) for error in resumed_errors]
            fallback.success[node.number] = False
            outcomes.append((fallback, Value(poison=True)))
        return outcomes

    def resume(self, state: State, frame_id: str, loc: tuple[int, int]) -> State:
        discard_frame(state.memory, frame_id)
        frame = state.callers.pop() if state.callers else Frame({})
        state.env = frame.env
        state.checks = frame.checks
        state.success = frame.success
        state.assumptions = frame.assumptions
        state.errors = frame.errors
        state.loc = loc
        state.flow = ''
        state.result = Value()
        return state

    def function(self, fn: Function, state: State, args: list[Value], frame: str) -> tuple[list[tuple[State, Value]], list[State]]:
        source = self.source_for(fn.name)
        baseline = source_line(source, fn.name)
        arg_index = 0
        for node in fn.body:
            if node.tag != 'arg':
                continue
            bound = args[arg_index] if arg_index < len(args) else Value(poison=pointer_type(node.text))
            state.env[node.number] = bound
            if byte_type(node.text):
                for token in bound.tokens:
                    state.byte_regions.add(token.region)
            arg_index += 1
        self.exit_stack.append([])
        leftover = self.walk([state], fn.body, frame, baseline)
        exits = self.exit_stack.pop()
        for remaining in leftover:
            self.unknown('unresolved-branch' if remaining.flow.startswith('br:') else 'missing-return')
        normal = self.select([exit_state for exit_state, value in exits if value.exit_kind != 'error'], 'return:' + fn.name)
        errors = self.select([exit_state for exit_state, value in exits if value.exit_kind == 'error'], 'error-return:' + fn.name)
        return [(exit_state, exit_state.result) for exit_state in normal], errors

    def walk(self, states: list[State], body: list[Instruction], frame: str, baseline: int) -> list[State]:
        current = states
        for node in body:
            if node.tag in ('block', 'dbg_inline_block'):
                current = self.enter_block(current, node, frame, baseline)
            else:
                produced = []
                for state in current:
                    if state.flow:
                        produced.append(state)
                        continue
                    self.visits += 1
                    if self.visits > self.visit_budget:
                        self.unknown('budget:visits')
                        return []
                    outputs = self.instruction(state, node, frame, baseline)
                    for output in outputs:
                        for ref in re.findall(r'%([0-9]+)!', node.text):
                            output.env.pop(ref, None)
                        if node.last_use:
                            output.env.pop(node.number, None)
                            output.errors.pop(node.number, None)
                    produced.extend(outputs)
                current = produced
            if not current:
                break
        return current

    def enter_block(self, states: list[State], node: Instruction, frame: str, baseline: int) -> list[State]:
        outputs = []
        entering = []
        for state in states:
            if not state.flow or state.flow == 'br:' + node.number:
                state.flow = ''
                entering.append(state)
            else:
                outputs.append(state)
        for state in entering:
            if not node.arms:
                state.env[node.number] = Value()
                outputs.append(state)
                continue
            for output in self.walk([state], node.arms[0], frame, baseline):
                if output.flow == 'br:' + node.number:
                    output.flow = ''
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

    def teardown(self, state: State, body: list[Instruction]) -> tuple[str, str] | None:
        nodes: list[Instruction] = []

        def clean(operand: str) -> str:
            return operand.strip().rstrip('!')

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
            refs = re.findall(r'%([0-9]+)', node.text)
            tag = node.tag
            if tag in ('slice_elem_val', 'ptr_elem_val', 'array_elem_val'):
                operands = parts(node.text)
                if len(operands) >= 2:
                    tainted[node.number] = (clean(operands[1]), clean(operands[0]))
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
                functions = re.findall(r"\(function '([^']+)'\)", node.text)
                contract = contract_match(functions[-1]) if functions else None
                if contract and contract[1] in ('free-one', 'free-many'):
                    sources = [ref for ref in refs if ref in tainted]
                    if sources:
                        if destructor is not None:
                            return None
                        destructor = (node.number, *tainted[sources[-1]])
        if destructor is None:
            return None
        destructor_ref, index, sequence = destructor
        if not re.fullmatch(r'%[0-9]+', index):
            return None
        index_ref = index[1:]
        index_node = definitions.get(index_ref)
        if index_node is None or index_node.tag != 'load':
            return None
        load_operands = parts(index_node.text)
        if len(load_operands) < 2 or not re.fullmatch(r'%[0-9]+', clean(load_operands[1])):
            return None
        slot = clean(load_operands[1])[1:]
        slot_value = state.env.get(slot)
        if slot_value is None or not slot_value.tokens:
            return None
        for token in slot_value.tokens:
            if load_cell(state.memory, token.region, token.path).constant != 0:
                return None
        updates = []
        for node in nodes:
            refs = re.findall(r'%([0-9]+)', node.text)
            if node.tag in ('store', 'store_safe') and refs and refs[0] == slot:
                updates.append(node)
        if len(updates) != 1:
            return None
        update_refs = re.findall(r'%([0-9]+)', updates[0].text)
        update = definitions.get(update_refs[1]) if len(update_refs) > 1 else None
        if update is None or update.tag not in ('add', 'add_safe', 'add_wrap'):
            return None
        add_operands = [clean(operand) for operand in parts(update.text)]
        if index not in add_operands or not any(operand in ('@.one_usize', '@.one_u64', '1') for operand in add_operands):
            return None

        def resolve(ref: str) -> str:
            ref = clean(ref)
            seen = set()
            while re.fullmatch(r'%[0-9]+', ref) and ref not in seen:
                seen.add(ref)
                node = definitions.get(ref[1:])
                if node is None or node.tag not in ('bit_cast', 'ptr_cast', 'addrspace_cast', 'intcast', 'trunc'):
                    break
                operands = parts(node.text)
                if not operands or not re.fullmatch(r'%[0-9]+', clean(operands[-1])):
                    break
                ref = clean(operands[-1])
            return ref

        guard = None
        for node in nodes:
            if node.tag not in ('cond_br', 'switch_br') or len(node.arms) != 2:
                continue
            condition = re.search(r'%([0-9]+)', node.text)
            comparison = definitions.get(condition[1]) if condition else None
            if comparison is None or comparison.tag not in ('cmp_lt', 'cmp_lte', 'cmp_neq', 'cmp_gt', 'cmp_gte'):
                continue
            operands = [resolve(operand) for operand in parts(comparison.text)]
            if index not in operands:
                continue
            others = [operand for operand in operands if operand != index]
            if len(others) != 1 or not re.fullmatch(r'%[0-9]+', others[0]):
                continue
            bound = definitions.get(others[0][1:])
            if bound is None or bound.tag not in ('slice_len', 'ptr_slice_len_ptr'):
                continue
            bound_operands = parts(bound.text)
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
            refs = re.findall(r'%([0-9]+)', node.text)
            if node.tag in ('store', 'store_safe', 'memcpy', 'memmove') and refs and refs[0] == sequence[1:]:
                return None
        return index_ref, sequence

    def instruction(self, state: State, node: Instruction, frame: str, baseline: int) -> list[State]:
        tag, text = node.tag, node.text
        state.assumptions.pop(node.number, None)
        state.checks.pop(node.number, None)
        state.success.pop(node.number, None)
        if tag == 'arg':
            return [state]
        operands = parts(text)
        get = lambda i: self.value(state, operands[i]) if i < len(operands) else Value(poison=True)
        out = Value()
        if tag == 'dbg_stmt':
            m = re.search(r'(\d+):(\d+)', text)
            if m:
                state.loc = (baseline + int(m[1]) - 1, int(m[2]))
        elif tag in ('dbg_var_ptr', 'dbg_var_val', 'dbg_arg_inline', 'save_err_return_trace_index', 'set_err_return_trace', 'dbg_empty_stmt', 'dbg_block_begin', 'dbg_block_end'):
            pass
        elif tag == 'err_return_trace':
            state.kind['internal:trace'] = 'internal'
            out = Value(frozenset([Token('internal:trace', (), state.loc)]))
        elif tag in ('alloc', 'ret_ptr'):
            region = fresh(state, 'stack:' + frame + ':' + node.number)
            state.kind[region] = 'stack'
            out = Value(frozenset([Token(region, (), state.loc)]))
        elif tag in ('store', 'store_safe'):
            self.memory_store(state, get(0), get(1))
        elif tag == 'load':
            out = self.memory_load(state, get(1))
            if pointer_type(operands[0]) and not out.tokens and out.length != 'zero':
                out.poison = True
        elif tag == 'wrap_errunion_err':
            out = Value(exit_kind='error')
        elif tag == 'unwrap_errunion_err':
            out = Value()
        elif tag in ('is_err', 'is_non_err'):
            match = re.search(r'%([0-9]+)', text)
            if match:
                state.checks[node.number] = (match[1], tag == 'is_non_err')
                if match[1] in state.success:
                    out = Value(constant=tag == 'is_non_err' if state.success[match[1]] else tag == 'is_err')
            else:
                out = Value()
        elif tag in ('ptr_cast', 'bit_cast', 'addrspace_cast', 'wrap_optional', 'optional_payload', 'optional_payload_ptr', 'unwrap_errunion_payload', 'unwrap_errunion_payload_ptr', 'wrap_errunion_payload', 'error_cast', 'intcast', 'trunc', 'array_to_slice', 'slice_ptr', 'errunion_payload_ptr_set', 'optional_payload_ptr_set', 'union_init', 'splat'):
            out = get(len(operands) - 1)
        elif tag.startswith('struct_field_ptr_index_'):
            if self.strict and node.number in state.env:
                self.unknown('loop-borrow-reuse')
            base = get(1)
            field = int(tag.rsplit('_', 1)[1])
            out = Value(frozenset(Token(t.region, t.path + (('field', field),), state.loc, frame + ':' + node.number) for t in base.tokens), poison=base.poison)
        elif tag in ('struct_field_ptr', 'ptr_elem_ptr', 'slice_elem_ptr'):
            if self.strict and node.number in state.env:
                self.unknown('loop-borrow-reuse')
            base = get(1)
            index = operands[2] if len(operands) > 2 else '?'
            if index == '@.zero_usize':
                index = 0
            elif index == '@.one_usize':
                index = 1
            elif index.isdecimal():
                index = int(index)
            else:
                constant = re.fullmatch(r'<\w+, (\d+)>', index)
                index = int(constant[1]) if constant else '?'
            field = 'field' if tag == 'struct_field_ptr' else 'elem'
            out = Value(frozenset(Token(t.region, t.path + ((field, index),), state.loc, frame + ':' + node.number) for t in base.tokens), poison=base.poison)
        elif tag == 'aggregate_init':
            if len(operands) != 2 or not operands[1].startswith('[') or not operands[1].endswith(']'):
                self.unknown('aggregate-operands')
                out.poison = True
            else:
                raw = operands[1][1:-1]
                values = tuple(self.value(state, item) for item in parts(raw)) if raw else ()
                out = union(values)
                out.fields = values
        elif tag in ('agg_field_val', 'struct_field_val'):
            base = get(0)
            digits = re.findall(r'\d+', operands[-1])
            index = int(digits[-1]) if digits else -1
            out = base.fields[index] if 0 <= index < len(base.fields) else Value(poison=base.poison)
            if not base.fields:
                self.unknown('aggregate-field')
        elif tag in ('call', 'call_never_tail', 'call_always_tail', 'call_never_inline'):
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
            if len(operands) != 2 or not operands[1].startswith('[') or not operands[1].endswith(']'):
                self.unknown('call-operands')
                args = [Value(poison=True)]
            else:
                raw = operands[1][1:-1]
                args = [self.value(state, part) for part in parts(raw)] if raw else []
            fallback = clone_state(state)
            fallback.errors = {}
            outcomes = self.call(state, node, args, name, frame)
            if ' noreturn,' in text:
                return []
            for outcome, result in outcomes:
                outcome.env[node.number] = result
                outcome.errors.setdefault(node.number, [clone_state(fallback)])
            return [outcome for outcome, result in outcomes]
        elif tag in ('try', 'try_cold', 'try_ptr'):
            ref = re.search(r'%([0-9]+)', text)
            if not ref:
                return [state]
            out = state.env.get(ref[1], Value(poison=True))
            produced = []
            if node.arms:
                alternatives = state.errors.pop(ref[1], [])
                if not alternatives:
                    self.unknown('error-refinement')
                for error_state in alternatives:
                    branch = clone_state(error_state)
                    branch.env.update(state.env)
                    branch.checks.update(state.checks)
                    branch.loc = state.loc
                    for output in self.walk([branch], node.arms[0], frame, baseline):
                        if not output.flow:
                            self.unknown('error-refinement')
                        produced.append(output)
            state.env[node.number] = out
            return self.join([state] + produced, 'try:' + frame + ':' + node.number)
        elif tag in ('block', 'dbg_inline_block'):
            return [state]
        elif tag in ('cond_br', 'switch_br', 'switch_dispatch'):
            if not node.arms:
                self.unknown('unsupported:' + tag)
                return [state]
            condition = re.search(r'%([0-9]+)', text)
            ref = condition[1] if condition else None
            refinement = state.checks.get(ref) if ref else None
            if ref:
                state.checks.pop(ref, None)
            known = self.value(state, parts(text)[0]) if text else Value()
            if isinstance(known.constant, bool):
                truth = known.constant
            elif ref:
                truth = state.assumptions.get(ref)
            else:
                truth = None
            branches = []
            for index, arm in enumerate(node.arms):
                if tag == 'cond_br' and len(node.arms) == 2 and truth is not None and (index == 0) != truth:
                    continue
                seeds = []
                if refinement and len(node.arms) == 2:
                    check_ref, first_normal = refinement
                    if (index == 0) != first_normal:
                        for error_state in state.errors.get(check_ref, []):
                            seed = clone_state(error_state)
                            seed.env.update(state.env)
                            seed.checks.update(state.checks)
                            seed.loc = state.loc
                            seeds.append(seed)
                if not seeds:
                    seed = clone_state(state)
                    seed.flow = ''
                    seed.result = Value()
                    seeds.append(seed)
                for seed in seeds:
                    if tag == 'cond_br' and len(node.arms) == 2 and ref and truth is None:
                        self.assume(seed, ref, index == 0)
                    for output in self.walk([seed], arm, frame, baseline):
                        if not output.flow:
                            output.env[node.number] = Value()
                        branches.append(output)
            return self.join(branches, 'branch:' + frame + ':' + node.number)
        elif tag in ('loop', 'loop_switch_br'):
            if not node.arms:
                return [state]
            shape = self.teardown(state, node.arms[0])
            if shape:
                sequence = self.value(state, shape[1])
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
                widen_loop(head + backedges, self.canonical_cache)
                return self.join(head + exits + backedges, 'loop:' + frame + ':' + node.number)
            head = [clone_state(state)]
            previous = None
            exits = []
            for iteration in range(32):
                produced = []
                self.iterations += 1
                for head_state in head:
                    body_state = clone_state(head_state)
                    body_state.flow = ''
                    produced.extend(self.walk([body_state], node.arms[0], frame, baseline))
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
                widen_loop(head + backedges, self.canonical_cache)
                candidates = head + backedges if iteration == 0 else backedges
                self.normalize_alternatives(candidates)
                head = self.select(candidates, 'loop:' + frame + ':' + node.number)
                signature = (tuple(sorted((state_signature(candidate, cache=self.canonical_cache) for candidate in head), key=hash)),
                             tuple(sorted((state_signature(candidate, cache=self.canonical_cache) for candidate in exits), key=hash)))
                if signature == previous:
                    break
                previous = signature
            else:
                self.unknown('budget:loop')
            return exits
        elif tag == 'br':
            m = re.search(r'%([0-9]+)', text)
            state.flow = 'br:' + m[1] if m else 'br:?'
            state.result = get(1)
            return [state]
        elif tag == 'repeat':
            state.flow = 'repeat'
            return [state]
        elif tag in ('ret', 'ret_safe', 'ret_load'):
            state.result = self.memory_load(state, get(0)) if tag == 'ret_load' else get(0)
            if state.result.poison:
                self.unknown('unknown-provenance')
            for token in state.result.tokens:
                if token.region.startswith('stack:' + frame + ':'):
                    self.violation(state, 'R3', token.borrow, state.loc, state.loc)
            for (region, _), value in state.memory.items():
                if region.startswith(('global:', 'param:')):
                    for token in value.tokens:
                        if token.region.startswith('stack:' + frame + ':'):
                            self.violation(state, 'R3', token.borrow, state.loc, state.loc)
            state.flow = 'return'
            snapshot_errors = state.errors
            state.errors = {}
            self.exit_stack[-1].append((clone_state(state), state.result))
            state.errors = snapshot_errors
            return []
        elif tag in ('unreach', 'trap'):
            return []
        elif tag in ('memset', 'memset_safe', 'memcpy', 'memmove'):
            zero_length = len(operands) >= 3 and operands[2] in ('@.zero_usize', '0')
            destination = get(0)
            if not zero_length and not destination.tokens:
                self.unknown('unknown-provenance')
            if not zero_length:
                self.use(state, destination, write=True)
            if tag in ('memset', 'memset_safe') and not zero_length:
                for token in destination.tokens:
                    if token.region in state.byte_regions:
                        write_cell(state.memory, token.region, token.path, Value())
                        write_cell(state.memory, token.region, token.path + (('elem', '?'),), Value())
                        state.initialized.add((token.region, token.path))
            if tag not in ('memset', 'memset_safe') and not zero_length:
                source = get(1)
                if not source.tokens:
                    self.unknown('unknown-provenance')
                self.use(state, source)
                content = copied_content(state, source)
                if content.poison and not all(token.region in state.byte_regions for token in destination.tokens):
                    self.unknown('memory-copy')
                covered = (destination.length + POINTER_BYTES - 1) // POINTER_BYTES if isinstance(destination.length, int) else None
                for token in destination.tokens:
                    copy_into(state.memory, token, content, covered)
                    state.initialized.add((token.region, token.path))
        elif tag == 'slice':
            out = get(1)
            length = self.value(state, operands[2]).constant if len(operands) > 2 else None
            if isinstance(length, int):
                length = 'zero' if length == 0 else length
            else:
                length = out.length
            out = Value(out.tokens, poison=out.poison, length=length)
            if byte_type(operands[0]):
                for token in out.tokens:
                    state.byte_regions.add(token.region)
        elif tag in ('ptr_add', 'ptr_sub'):
            base = get(1)
            out = Value(frozenset(element(t) for t in base.tokens), poison=base.poison)
        elif tag in ('ptr_slice_ptr_ptr', 'ptr_slice_len_ptr'):
            base = get(1)
            step = ('slice', 'ptr' if tag == 'ptr_slice_ptr_ptr' else 'len')
            out = Value(frozenset(Token(t.region, t.path + (step,), t.borrow, t.identity) for t in base.tokens), poison=base.poison)
        elif tag in ('ptr_elem_val', 'slice_elem_val', 'atomic_load'):
            base = get(0)
            if tag != 'atomic_load' and base.length == 'zero':
                out = Value()
            else:
                pointer = base if tag == 'atomic_load' else Value(frozenset(element(t) for t in base.tokens), poison=base.poison)
                out = self.memory_load(state, pointer)
        elif tag in ('array_elem_val', 'legalize_vec_elem_val'):
            base = get(0)
            out = union(base.fields) if base.fields else Value(base.tokens, poison=base.poison)
        elif tag in ('legalize_vec_store_elem', 'atomic_store_unordered', 'atomic_store_monotonic', 'atomic_store_release', 'atomic_store_seq_cst'):
            pointer = get(0)
            if tag == 'legalize_vec_store_elem':
                pointer = Value(frozenset(element(t) for t in pointer.tokens), poison=pointer.poison)
            self.memory_store(state, pointer, get(2 if tag == 'legalize_vec_store_elem' else 1))
        elif tag in ('is_non_err_ptr', 'is_err_ptr', 'is_non_null_ptr', 'is_null_ptr', 'unwrap_errunion_err_ptr', 'set_union_tag'):
            self.use(state, get(0), write=tag == 'set_union_tag')
        elif tag == 'int_from_ptr':
            out = Value()
        elif tag in ('ptr_from_int', 'assembly', 'field_parent_ptr', 'atomic_rmw', 'cmpxchg_strong', 'cmpxchg_weak'):
            self.unknown('unsupported:' + tag)
            out.poison = True
        elif tag in ('add_with_overflow', 'sub_with_overflow', 'mul_with_overflow', 'shl_with_overflow'):
            out.fields = (Value(), Value())
        elif tag == 'slice_len':
            value = get(len(operands) - 1)
            if value.poison:
                self.unknown('unknown-provenance')
            out = Value()
        elif tag in SCALAR_TAGS:
            out = self.scalar(state, tag, operands)
        else:
            self.unknown('unsupported:' + tag)
            out.poison = True
        if len(state.kind) > 4096:
            self.unknown('budget:regions')
        if len(out.tokens) > 64 or any(len(token.path) > 64 for token in out.tokens):
            self.unknown('budget:tokens')
            out = Value(poison=True)
        state.env[node.number] = out
        return [state]

    def select(self, states: list[State], site: str) -> list[State]:
        for state in states:
            self.cap_errors(state)
        unique = {}
        for state in states:
            key = state_signature(state, soft=False, cache=self.canonical_cache)
            if key in unique:
                kept = unique[key]
                for ref, value in list(kept.assumptions.items()):
                    if state.assumptions.get(ref) != value:
                        del kept.assumptions[ref]
                kept.initialized &= state.initialized
            else:
                unique[key] = state
        ordered = list(unique.values())
        self.peak_alternatives = max(self.peak_alternatives, len(ordered))
        if len(ordered) <= self.alternatives:
            return ordered
        self.merges.add(site)
        return [merge_states(ordered, site)]

    def cap_errors(self, state: State):
        live = set(state.env) | {ref for ref, first_normal in state.checks.values()}
        state.errors = {key: alternatives for key, alternatives in state.errors.items() if key in live}
        state.success = {key: value for key, value in state.success.items() if key in live}
        for key, alternatives in list(state.errors.items()):
            unique = {}
            for alternative in alternatives:
                unique.setdefault(state_signature(alternative, cache=self.canonical_cache), alternative)
            ordered = list(unique.values())
            if len(ordered) > self.alternatives:
                site = 'errors:' + key
                self.merges.add(site)
                ordered = [merge_states(ordered, site)]
            state.errors[key] = ordered

    def check(self, name: str) -> CheckResult:
        self.canonical_cache.clear()
        self.unproven.clear()
        self.violations.clear()
        self.contracts.clear()
        self.contract_instances.clear()
        self.missing.clear()
        self.unresolved.clear()
        self.requirements.clear()
        self.discharged.clear()
        self.visits = 0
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
                args.append(Value(frozenset([Token(region, (), (source_line(self.source_for(name), name), 1))])) if pointer_type(node.text) or 'mem.Allocator' in node.text else Value())
        self.function(fn, state, args, name)
        verdict = 'rejected' if self.violations else 'unproven' if self.unproven else 'accepted'
        return {'function': name, 'verdict': verdict, 'violations': sorted(self.violations), 'unproven': sorted(self.unproven), 'contracts': sorted(self.contracts), 'contract_instances': sorted(self.contract_instances), 'missing': sorted(self.missing), 'unresolved': sorted(self.unresolved), 'requirements': sorted(self.requirements, key=repr), 'discharged': sorted(self.discharged), 'alternatives': self.peak_alternatives, 'merges': sorted(self.merges), 'visits': self.visits, 'iterations': self.iterations}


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


def widen_loop(states: list[State], cache: CanonicalCache | None = None):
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
        if len(present) < 2 or any(value.tokens or value.fields or value.poison or value.length != 'unknown' for value in present):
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
    return f'{site}#{count}'


def generations(state: State, site: str) -> list[int]:
    prefix = site + '#'
    return sorted({int(region[len(prefix):]) for region in state.kind if region.startswith(prefix) and region[len(prefix):].isdecimal()})


def rename_token(token: Token, old: str, new: str) -> Token:
    return Token(new, token.path, token.borrow, token.identity) if token.region == old else token


def rename_value(value: Value, old: str, new: str) -> Value:
    if not any(t.region == old for t in value.tokens) and not value.fields:
        return value
    tokens = frozenset(Token(new, t.path, t.borrow, t.identity) if t.region == old else t for t in value.tokens)
    fields = tuple(rename_value(field, old, new) for field in value.fields)
    origin = (new, value.origin[1]) if value.origin and value.origin[0] == old else value.origin
    return Value(tokens, fields, origin, value.poison, value.exit_kind, value.length, value.constant, value.initialization)


def rename_region(state: State, old: str, new: str):
    memory: Memory = {}
    for (region, path), value in state.memory.items():
        key = (new if region == old else region, path)
        renamed = rename_value(value, old, new)
        memory[key] = union([memory[key], renamed]) if key in memory else renamed
    state.memory = memory
    def renamed(alternative: State) -> State:
        rename_state(alternative, old, new)
        return alternative

    state.env = {key: rename_value(value, old, new) for key, value in state.env.items()}
    state.callers = [Frame({key: rename_value(value, old, new) for key, value in frame.env.items()},
                           dict(frame.checks), dict(frame.success), dict(frame.assumptions),
                           {key: [renamed(alternative) for alternative in alternatives]
                            for key, alternatives in frame.errors.items()})
                      for frame in state.callers]
    state.result = rename_value(state.result, old, new)
    state.maps = {(frozenset((new if region == old else region, path) for region, path in key)):
                  MapSummary(frozenset(rename_token(token, old, new) for token in summary.keys),
                             frozenset(new if table == old else table for table in summary.tables), summary.empty)
                  for key, summary in state.maps.items()}
    state.lists = {(frozenset((new if region == old else region, path) for region, path in key)): value
                   for key, value in state.lists.items()}
    for error_states in state.errors.values():
        for error_state in error_states:
            rename_state(error_state, old, new)
    existed = new in state.kind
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
    if old in state.kind:
        state.kind[new] = state.kind.pop(old)
    state.owner = {(new if region == old else region): frozenset(new if handle == old else handle for handle in handles)
                   for region, handles in state.owner.items()}
    if old in state.extent:
        extent = state.extent.pop(old)
        state.extent[new] = extent if state.extent.get(new, extent) == extent else 'mixed'
    state.suspended = {Token(new, t.path, t.borrow, t.identity) if t.region == old else t: v for t, v in state.suspended.items()}
    state.initialized = {(new if region == old else region, path) for region, path in state.initialized}
    state.byte_regions = {new if region == old else region for region in state.byte_regions}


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
    return Value(content.tokens, tuple(with_content(field, content) for field in value.fields),
                 value.origin, value.poison or content.poison, value.exit_kind, content.length, None, value.initialization)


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
    if path and path[-1] == ('slice', 'ptr'):
        parent = read_cell(memory, region, path[:-1])
        return Value(parent.tokens, poison=parent.poison)
    if path and path[-1][0] == 'elem':
        index = path[-1][1]
        cells = [value for (cell_region, cell_path), value in memory.items()
                 if cell_region == region and len(cell_path) == len(path) and cell_path[:-1] == path[:-1]
                 and cell_path[-1][0] == 'elem' and (index == '?' or cell_path[-1][1] in (index, '?'))
                 and (cell_path[-1][1] != '?' or index == '?' or value.initialization == 'definite')]
        if cells:
            found = union(cells)
            if index == '?' and any(value.initialization == 'partial' for value in cells):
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
        return Value()
    fields = tuple(read_cell(memory, region, path + (('field', i),)) if i in indices else Value(poison=True)
                   for i in range(max(indices) + 1))
    value = union(fields)
    value.fields = fields
    return value


def write_cell(memory: Memory, region: str, path: Path, value: Value):
    for key in [key for key in memory if key[0] == region and len(key[1]) > len(path) and key[1][:len(path)] == path]:
        del memory[key]
    store_tree(memory, region, path, value)
    for depth in range(len(path) - 1, -1, -1):
        ancestor = path[:depth]
        old = memory.get((region, ancestor))
        if old is None:
            continue
        step = path[depth]
        if step[0] == 'field' and isinstance(step[1], int) and step[1] < len(old.fields):
            fields = tuple(read_cell(memory, region, ancestor + (('field', i),)) for i in range(len(old.fields)))
            rebuilt = union(fields)
            rebuilt.fields = fields
            memory[(region, ancestor)] = rebuilt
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


def handle_regions(handle: Value) -> frozenset[str]:
    identity = handle.fields[0] if handle.fields else handle
    return frozenset(t.region for t in identity.tokens)


def frame_stack(frame: str) -> tuple[str, str]:
    return ('stack:' + frame + ':', 'stack:' + frame + '/')


def discard_frame(memory: Memory, frame: str):
    exited = frame_stack(frame)
    for key in [key for key in memory if key[0].startswith(exited)]:
        del memory[key]


def join_status(paths: list[tuple[State, Value]], frame: str | None) -> tuple[dict[str, tuple[int, int]], set[str]]:
    status = {}
    uncertain = set()
    for region in sorted({region for path_state, _ in paths for region in path_state.status}):
        dead = [(path_state, result) for path_state, result in paths if region in path_state.status]
        if len(dead) == len(paths):
            reach = 'token'
        else:
            routes = {reaches(path_state, result, region, frame) for path_state, result in dead}
            reach = 'token' if 'token' in routes else 'poison' if 'poison' in routes else ''
        if not reach:
            continue
        status[region] = dead[0][0].status[region]
        if len(dead) != len(paths) or reach == 'poison' or any(region in path_state.uncertain for path_state, _ in dead):
            uncertain.add(region)
    return status, uncertain


def reaches(state: State, result: Value, region: str, frame: str | None) -> str:
    if frame is None:
        values = list(state.memory.values()) + list(state.env.values())
    else:
        exited = frame_stack(frame)
        values = [value for (cell_region, _), value in state.memory.items() if not cell_region.startswith(exited)]
    values += [value for frame in state.callers for value in frame.env.values()]
    for summary in state.maps.values():
        values.append(Value(frozenset(summary.keys) | frozenset(Token(table, (), (0, 0)) for table in summary.tables)))
    values.append(result)
    if any(token.region == region for value in values for token in value.tokens):
        return 'token'
    return 'poison' if any(value.poison for value in values) else ''


def intersect_facts(target: dict, other: dict):
    for key in set(target) | set(other):
        if target.get(key) != other.get(key):
            target.pop(key, None)


def merge_frames(target: Frame, other: Frame):
    for key, value in other.env.items():
        target.env[key] = union([target.env[key], value]) if key in target.env else value
    intersect_facts(target.checks, other.checks)
    intersect_facts(target.success, other.success)
    intersect_facts(target.assumptions, other.assumptions)
    for key, alternatives in other.errors.items():
        target.errors.setdefault(key, []).extend(clone_state(alternative) for alternative in alternatives)


def merge_into(target: State, other: State):
    for key, value in other.memory.items():
        target.memory[key] = union([target.memory[key], value]) if key in target.memory else value
    target.kind.update(other.kind)
    target.owner.update(other.owner)
    target.extent.update(other.extent)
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
    target.initialized &= other.initialized
    target.byte_regions |= other.byte_regions
    intersect_facts(target.checks, other.checks)
    intersect_facts(target.success, other.success)
    intersect_facts(target.assumptions, other.assumptions)
    for key, summary in other.maps.items():
        if key in target.maps:
            current = target.maps[key]
            target.maps[key] = MapSummary(current.keys | summary.keys, current.tables | summary.tables,
                                          current.empty and summary.empty)
        else:
            target.maps[key] = summary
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
    status, uncertain = join_status([(state, state.result) for state in states], None)
    merged = clone_state(states[0])
    for other in states[1:]:
        merge_into(merged, other)
    merged.status = status
    merged.uncertain = uncertain
    merged.flow = ''
    merged.result = union(state.result for state in states)
    merged.merges = frozenset(set().union(*(state.merges for state in states)) | {site})
    errors: dict[str, list[State]] = {}
    for state in states:
        for key, alternatives in state.errors.items():
            errors.setdefault(key, []).extend(alternatives)
    merged.errors = {key: alternatives for key, alternatives in errors.items() if key in merged.env}
    return merged



def canonical(value: Value, cache: CanonicalCache | None = None) -> Canonical:
    if cache is None:
        cache = {}
    cached = cache.get(id(value))
    if cached is not None and cached[0] is value:
        return cached[1]
    key = (tuple(sorted(token_key(token) for token in value.tokens)),
           tuple(canonical(field, cache) for field in value.fields),
           value.origin, value.poison, value.exit_kind, value.length, value.constant, value.initialization)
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
                    tuple(sorted(frame.checks.items())), tuple(sorted(frame.success.items())), tuple(sorted(frame.assumptions.items())),
                    tuple(sorted((key, tuple(state_signature(alternative, True, cache) for alternative in alternatives))
                                 for key, alternatives in frame.errors.items())))
                   for frame in state.callers)
    maps = tuple(sorted((tuple(sorted(place_key(item) for item in key)), tuple(sorted(token_key(token) for token in summary.keys)),
                         tuple(sorted(summary.tables)), summary.empty) for key, summary in state.maps.items()))
    return (tuple(sorted(state.status.items())), tuple(sorted(state.uncertain)), tuple(sorted(state.kind.items())),
            tuple(sorted((region, tuple(sorted(owner))) for region, owner in state.owner.items())), tuple(sorted(state.extent.items())),
            tuple(sorted(state.generation.items())), tuple(sorted(state.checks.items())), tuple(sorted(state.success.items())),
            tuple(sorted(state.assumptions.items())) if soft else (),
            tuple(sorted((region, path) for region, path in state.initialized)) if soft else (), tuple(sorted(state.byte_regions)), state.flow, canonical(state.result, cache),
            tuple(sorted((key, tuple(state_signature(alternative, True, cache) for alternative in alternatives)) for key, alternatives in state.errors.items())),
            tuple(sorted((place_key(k), canonical(v, cache)) for k, v in state.memory.items())), tuple(sorted((k, canonical(v, cache)) for k, v in state.env.items())),
            tuple(sorted((token_key(k), v) for k, v in state.suspended.items())), frames, maps,
            tuple(sorted((tuple(sorted(place_key(item) for item in key)), repr(count), repr(capacity)) for key, (count, capacity) in state.lists.items())))


SCALAR_TAGS = frozenset('add add_safe sub sub_safe mul mul_safe div div_floor div_trunc div_exact rem mod cmp_eq cmp_neq cmp_lt cmp_lte cmp_gt cmp_gte cmp_lte_errors_len bool_not not and or xor bit_and bit_or shl shl_exact shr min max add_wrap sub_wrap mul_wrap add_sat sub_sat shl_sat abs clz ctz popcount byte_swap bit_reverse int_cast fpext reduce get_union_tag is_named_enum_value tag_name error_name int_from_error error_from_int error_set_has_value ret_addr is_null is_non_null is_err is_non_err unwrap_errunion_err wrap_errunion_err err_name int_from_bool slice_len breakpoint fence'.split())
