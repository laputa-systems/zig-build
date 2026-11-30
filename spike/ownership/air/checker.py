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


class CheckResult(TypedDict):
    function: str
    verdict: str
    violations: list[tuple[str, tuple[int, int], tuple[int, int], tuple[int, int]]]
    unproven: list[str]
    contracts: list[str]
    missing: list[str]
    unresolved: list[tuple[str, tuple[int, int], str]]
    requirements: list[Requirement]
    discharged: list[str]


type Requirement = tuple[str, str, tuple[tuple[str, int | str], ...], tuple[str, ...]]


@dataclasses.dataclass(frozen=True, order=True)
class Token:
    region: str
    path: tuple[tuple[str, int | str], ...]
    borrow: tuple[int, int]
    identity: str = ''


type SliceLength = Literal['zero', 'unknown']


@dataclasses.dataclass
class Value:
    tokens: frozenset[Token] = frozenset()
    fields: tuple[Value, ...] = ()
    origin: tuple[str, tuple[tuple[str, int | str], ...]] | None = None
    poison: bool = False
    exit_kind: str = 'normal'
    length: SliceLength = 'unknown'


def union(values: Iterable[Value]) -> Value:
    values = list(values)
    if not values:
        return Value()
    lengths = {len(v.fields) for v in values}
    fields = ()
    if len(lengths) == 1:
        length = next(iter(lengths))
        fields = tuple(union(v.fields[i] for v in values) for i in range(length))
    origins = {v.origin for v in values}
    kinds = {v.exit_kind for v in values}
    slice_lengths = {v.length for v in values}
    return Value(frozenset(t for v in values for t in v.tokens), fields, origins.pop() if len(origins) == 1 else None, any(v.poison for v in values) or len(lengths) > 1, kinds.pop() if len(kinds) == 1 else 'normal', slice_lengths.pop() if len(slice_lengths) == 1 else 'unknown')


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
    errors: dict[str, State] = dataclasses.field(default_factory=dict)
    checks: dict[str, tuple[str, bool]] = dataclasses.field(default_factory=dict)
    loc: tuple[int, int] = (0, 0)
    flow: str = ''
    result: Value = dataclasses.field(default_factory=Value)


def clone_state(state: State) -> State:
    return State(env=dict(state.env), memory=dict(state.memory), status=dict(state.status), uncertain=set(state.uncertain),
                 kind=dict(state.kind), owner=dict(state.owner), extent=dict(state.extent), generation=dict(state.generation), suspended=dict(state.suspended),
                 errors=dict(state.errors), checks=dict(state.checks), loc=state.loc,
                 flow=state.flow, result=state.result)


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
    def __init__(self, functions: dict[str, list[Function]], root_prefixes: list[str], source_for: Callable[[str], str], strict: bool = False, visit_budget: int = 2000000):
        self.functions = functions
        self.root_prefixes = tuple(root_prefixes)
        self.source_for = source_for
        self.strict = strict
        self.visit_budget = visit_budget
        self.unproven: set[str] = set()
        self.violations: set[tuple[str, tuple[int, int], tuple[int, int], tuple[int, int]]] = set()
        self.contracts: set[str] = set()
        self.missing: set[str] = set()
        self.unresolved: set[tuple[str, tuple[int, int], str]] = set()
        self.requirements: set[Requirement] = set()
        self.discharged: set[str] = set()
        self.caller_envs: list[dict[str, Value]] = []
        self.visits = 0
        self.active: list[str] = []
        self.exit_stack: list[list[tuple[State, Value]]] = []

    def unknown(self, reason: str):
        self.unproven.add(reason)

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
                    self.violations.add(('R4', token.borrow, at, state.loc))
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

    def value(self, state: State, operand: str) -> Value:
        operand = operand.strip().rstrip('!)')
        found = re.fullmatch(r'%([0-9]+)', operand)
        if found:
            return state.env.get(found[1], Value(poison=True))
        constant_slice = re.fullmatch(r'<[^,]+, .*\[(\d+)\.\.(\d+)\]>', operand)
        if constant_slice and constant_slice[1] == constant_slice[2]:
            return Value(length='zero')
        typed = re.fullmatch(r'<(.*)>', operand)
        pieces = parts(typed[1]) if typed else []
        if len(pieces) == 2 and pieces[1].startswith('.{') and pieces[1].endswith('}'):
            return self.constant_aggregate(state, pieces[1])
        glob = re.search(r'&([\w.]+)', operand)
        if glob:
            region = 'global:' + glob[1]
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
        return Value(frozenset(t for f in fields for t in f.tokens), tuple(fields), poison=any(f.poison for f in fields))

    def list_effect(self, state: State, node: Instruction, frame: str, effect: str, args: list[Value]) -> Value:
        if not args:
            self.unknown('missing-effect')
            return Value(poison=True)
        if effect == 'list-storage':
            items = args[0].fields[0] if args[0].fields else Value(poison=True)
            return Value(items.tokens, poison=items.poison)
        items_pointer = Value(frozenset(Token(t.region, t.path + (('field', 0),), t.borrow, t.identity) for t in args[0].tokens), poison=args[0].poison)
        if effect in ('list-grow', 'list-append', 'list-add'):
            handle = args[1] if len(args) > 1 else Value(poison=True)
            region = fresh(state, 'heap:' + frame + ':' + node.number)
            old = self.memory_load(state, items_pointer)
            content = union(load_cell(state.memory, t.region, t.path + (('elem', '?'),)) for t in old.tokens)
            state.kind[region] = 'heap'
            state.owner[region] = handle_regions(handle)
            if not state.owner[region]:
                self.unknown('allocator-handle')
            state.extent[region] = 'many'
            state.status.pop(region, None)
            state.uncertain.discard(region)
            storage = Token(region, (), state.loc)
            if content.tokens or content.poison or content.fields:
                write_cell(state.memory, region, (('elem', '?'),), content)
            self.free(state, old, handle, 'many', state.loc)
            self.memory_store(state, items_pointer, Value(frozenset([storage])))
        items = self.memory_load(state, items_pointer)
        slot = Value(frozenset(element(t) for t in items.tokens), poison=items.poison or not items.tokens)
        if effect in ('list-append', 'list-push'):
            self.memory_store(state, slot, args[-1])
            return Value()
        if effect in ('list-add', 'list-slot'):
            return slot
        if effect == 'list-pop':
            return self.memory_load(state, slot)
        if effect == 'list-deinit':
            self.free(state, items, args[1] if len(args) > 1 else Value(poison=True), 'many', state.loc)
        return Value()

    def normalize(self, head: State, other: State, shared: bool = True):
        sites = {site for site in set(head.generation) | set(other.generation) if head.generation.get(site, 0) != other.generation.get(site, 0)}
        for site in sorted(sites):
            for target, share in ((head, False), (other, shared)):
                count = target.generation.get(site, 0)
                if count == CURRENT:
                    continue
                ordered = generations(target, site)
                for generation in (ordered if count > CURRENT else reversed(ordered)):
                    renamed = max(generation - count + CURRENT, 0)
                    if renamed != generation:
                        old, new = f'{site}#{generation}', f'{site}#{renamed}'
                        if share:
                            self.rename(target, old, new)
                        else:
                            rename_state(target, old, new)
                target.generation[site] = CURRENT

    def rename(self, state: State, old: str, new: str):
        rename_state(state, old, new)
        for env in self.caller_envs:
            for key, value in env.items():
                env[key] = rename_value(value, old, new)
        for exits in self.exit_stack:
            for index, (exit_state, result) in enumerate(exits):
                rename_state(exit_state, old, new)
                exits[index] = (exit_state, rename_value(result, old, new))

    def memory_load(self, state: State, pointer: Value) -> Value:
        if not pointer.tokens:
            self.unknown('unknown-provenance')
        self.use(state, pointer)
        value = union(load_cell(state.memory, token.region, token.path) for token in pointer.tokens)
        if len(pointer.tokens) == 1:
            t = next(iter(pointer.tokens))
            value.origin = (t.region, t.path)
        return value

    def memory_store(self, state: State, pointer: Value, value: Value):
        self.use(state, pointer, write=True)
        for token in pointer.tokens:
            if len(pointer.tokens) == 1 and not token.region.endswith(SUMMARY) and not any(step[1] == '?' for step in token.path):
                write_cell(state.memory, token.region, token.path, value)
            else:
                write_cell(state.memory, token.region, token.path, union([read_cell(state.memory, token.region, token.path), value]))
        if pointer.poison or not pointer.tokens:
            self.unknown('unknown-provenance')

    def free(self, state: State, value: Value, handle: Value, extent: str, loc: tuple[int, int]):
        if value.length == 'zero':
            return
        if value.poison or not value.tokens:
            self.unknown('unknown-provenance')
        ambiguous = len({token.region for token in value.tokens}) > 1

        def invalid(borrow: tuple[int, int], invalidated: tuple[int, int]):
            if ambiguous:
                self.unknown('ambiguous-free')
            else:
                self.violations.add(('R2', borrow, invalidated, loc))

        for token in value.tokens:
            kind = state.kind.get(token.region, 'unknown')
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

    def call(self, state: State, node: Instruction, args: list[Value], name: str | None, frame: str) -> Value:
        if not name or len(self.functions.get(name, [])) != 1:
            self.unresolved.add((self.active[-1], state.loc, name or '<indirect>'))
            self.unknown('unresolved-callee')
            return Value(poison=True)
        contract = contract_match(name)
        if contract:
            identity, effect, _reason = contract
            self.contracts.add(identity)
            if effect in ('allocate-one', 'allocate-many'):
                region = fresh(state, 'heap:' + frame + ':' + node.number)
                state.kind[region] = 'heap'
                state.owner[region] = handle_regions(args[0]) if args else frozenset()
                if not state.owner[region]:
                    self.unknown('allocator-handle')
                state.extent[region] = effect.removeprefix('allocate-')
                state.status.pop(region, None)
                state.uncertain.discard(region)
                return Value(frozenset([Token(region, (), state.loc)]))
            if effect in ('free-one', 'free-many'):
                if len(args) > 1:
                    self.free(state, args[1], args[0], effect.removeprefix('free-'), state.loc)
                else:
                    self.unknown('missing-effect')
                return Value()
            if effect == 'allocator-handle':
                return args[0] if args else Value(poison=True)
            if effect == 'arena-init':
                return Value()
            if effect == 'allocator-deinit':
                handles = handle_regions(args[0]) if args else frozenset()
                if not handles:
                    self.unknown('allocator-handle')
                for region, owner in state.owner.items():
                    if owner & handles:
                        state.status[region] = state.loc
                        state.uncertain.discard(region)
                return Value()
            if effect in ('arena-reset', 'arena-deinit'):
                handles = handle_regions(args[0]) if args and effect == 'arena-reset' else frozenset([args[0].origin[0]]) if args and args[0].origin else frozenset()
                if not handles or effect == 'arena-deinit':
                    self.unknown('arena-origin')
                for region, owner in state.owner.items():
                    if owner & handles:
                        state.status[region] = state.loc
                        state.uncertain.discard(region)
                return Value()
            if effect == 'print' and not print_scope(node.text):
                self.unknown('contract-scope')
            if effect in ('print', 'panic'):
                for arg in args:
                    self.use(state, arg)
                return Value()
            if effect == 'observe':
                return Value()
            if effect == 'reads':
                for arg in args:
                    self.use(state, arg)
                return Value()
            if effect.startswith('list-'):
                return self.list_effect(state, node, frame, effect, args)
        if not name.startswith(self.root_prefixes):
            self.missing.add(name)
            self.unknown('missing-effect')
            return Value(poison=True)
        if name in self.active:
            self.unknown('recursive-summary')
            return Value(poison=True)
        self.active.append(name)
        self.discharged.add(name)
        before_env, before_loc = state.env, state.loc
        state.env = {}
        frame_id = frame + '/' + node.number
        self.caller_envs.append(before_env)
        results, error_exit = self.function(self.functions[name][0], state, args, frame_id)
        self.caller_envs.pop()
        self.active.pop()
        discard_frame(state.memory, frame_id)
        if error_exit is not None:
            discard_frame(error_exit.memory, frame_id)
        state.env = before_env
        state.loc = before_loc
        if error_exit is not None:
            error_exit.env = dict(before_env)
            error_exit.loc = before_loc
            error_exit.flow = ''
            error_exit.result = Value()
            state.errors[node.number] = error_exit
        return results

    def function(self, fn: Function, state: State, args: list[Value], frame: str) -> tuple[Value, State | None]:
        source = self.source_for(fn.name)
        baseline = source_line(source, fn.name)
        arg_index = 0
        for node in fn.body:
            if node.tag != 'arg':
                continue
            state.env[node.number] = args[arg_index] if arg_index < len(args) else Value(poison=pointer_type(node.text))
            arg_index += 1
        self.exit_stack.append([])
        self.walk(state, fn.body, frame, baseline)
        exits = self.exit_stack.pop()
        normal = [(s, v) for s, v in exits if v.exit_kind != 'error']
        errors = [(s, v) for s, v in exits if v.exit_kind == 'error']
        if normal:
            status, uncertain = join_status(normal, frame, self.caller_envs)
            merged = normal[0][0]
            for other, _ in normal[1:]:
                merge_into(merged, other)
            merged.status = status
            merged.uncertain = uncertain
            state.memory = merged.memory
            state.kind = merged.kind
            state.owner = merged.owner
            state.extent = merged.extent
            state.status = merged.status
            state.uncertain = merged.uncertain
            state.suspended = merged.suspended
        result = union(v for _, v in normal) if normal else Value(poison=True)
        error_exit = errors[0][0] if errors else None
        for other, _ in errors[1:]:
            merge_into(error_exit, other)
        state.flow = ''
        state.result = Value()
        return result, error_exit

    def walk(self, state: State, body: list[Instruction], frame: str, baseline: int):
        for node in body:
            if state.flow:
                break
            self.visits += 1
            if self.visits > self.visit_budget:
                self.unknown('budget:visits')
                return
            self.instruction(state, node, frame, baseline)
            for ref in re.findall(r'%([0-9]+)!', node.text):
                state.env.pop(ref, None)

    def instruction(self, state: State, node: Instruction, frame: str, baseline: int):
        tag, text = node.tag, node.text
        if tag == 'arg':
            return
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
            if pointer_type(operands[0]) and not out.tokens:
                out.poison = True
        elif tag == 'wrap_errunion_err':
            out = Value(exit_kind='error')
        elif tag == 'unwrap_errunion_err':
            out = Value()
        elif tag in ('is_err', 'is_non_err'):
            match = re.search(r'%([0-9]+)', text)
            if match:
                state.checks[node.number] = (match[1], tag == 'is_non_err')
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
            errors = state.errors
            state.errors = {}
            snapshot = clone_state(state)
            state.errors = dict(errors, **{node.number: snapshot})
            out = self.call(state, node, args, name, frame)
            state.errors[node.number].env[node.number] = Value(exit_kind='error')
            if ' noreturn,' in text:
                state.flow = 'noreturn'
        elif tag in ('try', 'try_cold', 'try_ptr'):
            ref = re.search(r'%([0-9]+)', text)
            if ref:
                out = state.env.get(ref[1], Value(poison=True))
                error_state = state.errors.get(ref[1])
                if error_state is not None and node.arms:
                    error_state = clone_state(error_state)
                    self.walk(error_state, node.arms[0], frame, baseline)
                    if not error_state.flow:
                        self.unknown('error-refinement')
                elif node.arms:
                    self.unknown('error-refinement')
        elif tag in ('block', 'dbg_inline_block'):
            if node.arms:
                self.walk(state, node.arms[0], frame, baseline)
                if state.flow.startswith('br:') and state.flow == 'br:' + node.number:
                    out = state.result
                    state.result, state.flow = Value(), ''
        elif tag in ('cond_br', 'switch_br', 'switch_dispatch'):
            if not node.arms:
                self.unknown('unsupported:' + tag)
            branches = []
            condition = re.search(r'%([0-9]+)', text)
            refinement = state.checks.get(condition[1]) if condition else None
            for index, arm in enumerate(node.arms):
                branch = clone_state(state)
                if refinement and len(node.arms) == 2:
                    ref, first_normal = refinement
                    if (index == 0) != first_normal and ref in state.errors:
                        branch = clone_state(state.errors[ref])
                        branch.env.update(state.env)
                        branch.env[ref] = Value(exit_kind='error')
                        branch.checks.update(state.checks)
                        branch.loc = state.loc
                self.walk(branch, arm, frame, baseline)
                branches.append(branch)
            if branches:
                merge_branches(state, branches, self.caller_envs)
        elif tag in ('loop', 'loop_switch_br'):
            if node.arms:
                entry = clone_state(state)
                previous = None
                for _ in range(32):
                    body_state = clone_state(state)
                    body_state.flow = ''
                    self.walk(body_state, node.arms[0], frame, baseline)
                    self.normalize(state, body_state)
                    join_paths(state, [state, body_state], self.caller_envs)
                    signature = state_signature(state)
                    if signature == previous:
                        break
                    previous = signature
                else:
                    self.unknown('budget:loop')
                self.normalize(state, entry, shared=False)
                join_paths(state, [state, entry], self.caller_envs)
                state.flow = ''
        elif tag == 'br':
            m = re.search(r'%([0-9]+)', text)
            state.flow = 'br:' + m[1] if m else 'br:?'
            state.result = get(1)
        elif tag == 'repeat':
            state.flow = 'repeat'
        elif tag in ('ret', 'ret_safe', 'ret_load'):
            state.result = self.memory_load(state, get(0)) if tag == 'ret_load' else get(0)
            if state.result.poison:
                self.unknown('unknown-provenance')
            for token in state.result.tokens:
                if token.region.startswith('stack:' + frame + ':'):
                    self.violations.add(('R3', token.borrow, state.loc, state.loc))
            for (region, _), value in state.memory.items():
                if region.startswith(('global:', 'param:')):
                    for token in value.tokens:
                        if token.region.startswith('stack:' + frame + ':'):
                            self.violations.add(('R3', token.borrow, state.loc, state.loc))
            state.flow = 'return'
            snapshot_errors = state.errors
            state.errors = {}
            self.exit_stack[-1].append((clone_state(state), state.result))
            state.errors = snapshot_errors
        elif tag in ('unreach', 'trap'):
            state.flow = 'noreturn'
        elif tag in ('memset', 'memset_safe', 'memcpy', 'memmove'):
            destination = get(0)
            if not destination.tokens:
                self.unknown('unknown-provenance')
            self.use(state, destination, write=True)
            if tag not in ('memset', 'memset_safe'):
                source = get(1)
                if not source.tokens:
                    self.unknown('unknown-provenance')
                self.use(state, source)
                content = copied_content(state, source)
                if content.poison:
                    self.unknown('memory-copy')
                for token in destination.tokens:
                    copy_into(state.memory, token, content)
        elif tag == 'slice':
            out = get(1)
            out = Value(out.tokens, poison=out.poison)
        elif tag in ('ptr_add', 'ptr_sub'):
            base = get(1)
            out = Value(frozenset(element(t) for t in base.tokens), poison=base.poison)
        elif tag in ('ptr_slice_ptr_ptr', 'ptr_slice_len_ptr'):
            base = get(1)
            step = ('slice', 'ptr' if tag == 'ptr_slice_ptr_ptr' else 'len')
            out = Value(frozenset(Token(t.region, t.path + (step,), t.borrow, t.identity) for t in base.tokens), poison=base.poison)
        elif tag in ('ptr_elem_val', 'slice_elem_val', 'atomic_load'):
            base = get(0)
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
        elif tag in ('slice_len', 'is_null', 'is_non_null'):
            value = get(len(operands) - 1)
            if value.poison:
                self.unknown('unknown-provenance')
            out = Value()
        elif tag in SCALAR_TAGS:
            out = Value()
        else:
            self.unknown('unsupported:' + tag)
            out.poison = True
        if len(state.kind) > 4096:
            self.unknown('budget:regions')
        if len(out.tokens) > 64 or any(len(token.path) > 64 for token in out.tokens):
            self.unknown('budget:tokens')
            out = Value(poison=True)
        state.env[node.number] = out

    def check(self, name: str) -> CheckResult:
        self.unproven.clear()
        self.violations.clear()
        self.contracts.clear()
        self.missing.clear()
        self.unresolved.clear()
        self.requirements.clear()
        self.discharged.clear()
        self.visits = 0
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
        return {'function': name, 'verdict': verdict, 'violations': sorted(self.violations), 'unproven': sorted(self.unproven), 'contracts': sorted(self.contracts), 'missing': sorted(self.missing), 'unresolved': sorted(self.unresolved), 'requirements': sorted(self.requirements, key=repr), 'discharged': sorted(self.discharged)}


PRINT_ARGUMENT = re.compile(r'(?:[ui]\d+|f\d+|usize|isize|bool|comptime_int|comptime_float|\[(?::0)?\](?:const )?u8|\*const \[\d+(?::0)?\]u8)')


def print_scope(text: str) -> bool:
    if text.startswith('<fn (@TypeOf(.{})) void, '):
        return True
    signature = re.match(r'<fn \(struct \{(.*)\}\) void, ', text)
    if not signature:
        return False
    fields = parts(signature[1]) if signature[1].strip() else []
    return all(PRINT_ARGUMENT.fullmatch(field) for field in fields)


type Path = tuple[tuple[str, int | str], ...]
type Memory = dict[tuple[str, Path], Value]


SUMMARY = '#0'
CURRENT = 2


def fresh(state: State, site: str) -> str:
    count = state.generation.get(site, 0) + 1
    state.generation[site] = count
    return f'{site}#{count}'


def generations(state: State, site: str) -> list[int]:
    prefix = site + '#'
    return sorted({int(region[len(prefix):]) for region in state.kind if region.startswith(prefix) and region[len(prefix):].isdecimal()})


def rename_value(value: Value, old: str, new: str) -> Value:
    if not any(t.region == old for t in value.tokens) and not value.fields:
        return value
    tokens = frozenset(Token(new, t.path, t.borrow, t.identity) if t.region == old else t for t in value.tokens)
    fields = tuple(rename_value(field, old, new) for field in value.fields)
    origin = (new, value.origin[1]) if value.origin and value.origin[0] == old else value.origin
    return Value(tokens, fields, origin, value.poison, value.exit_kind, value.length)


def rename_state(state: State, old: str, new: str):
    memory: Memory = {}
    for (region, path), value in state.memory.items():
        key = (new if region == old else region, path)
        renamed = rename_value(value, old, new)
        memory[key] = union([memory[key], renamed]) if key in memory else renamed
    state.memory = memory
    state.env = {key: rename_value(value, old, new) for key, value in state.env.items()}
    state.result = rename_value(state.result, old, new)
    for error_state in state.errors.values():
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
    if old in state.owner:
        state.owner[new] = state.owner.get(new, frozenset()) | state.owner.pop(old)
    if old in state.extent:
        extent = state.extent.pop(old)
        state.extent[new] = extent if state.extent.get(new, extent) == extent else 'mixed'
    state.suspended = {Token(new, t.path, t.borrow, t.identity) if t.region == old else t: v for t, v in state.suspended.items()}


def copied_content(state: State, source: Value) -> Value:
    if source.poison or not source.tokens:
        return Value(poison=True)
    values = []
    for token in source.tokens:
        content = content_at(state.memory, token.region, token.path)
        if content is not None:
            values.append(content)
        elif state.kind.get(token.region) in ('global', 'const'):
            values.append(Value())
        else:
            return Value(poison=True)
    content = union(values)
    return Value(content.tokens, poison=content.poison)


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
                 value.origin, value.poison or content.poison, value.exit_kind)


def copy_into(memory: Memory, token: Token, content: Value):
    for key in [key for key in memory if key[0] == token.region and key[1][:len(token.path)] == token.path]:
        memory[key] = with_content(memory[key], content)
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
                 and cell_path[-1][0] == 'elem' and (index == '?' or cell_path[-1][1] in (index, '?'))]
        if cells:
            return union(cells)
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


def join_status(paths: list[tuple[State, Value]], frame: str | None, caller_envs: list[dict[str, Value]]) -> tuple[dict[str, tuple[int, int]], set[str]]:
    status = {}
    uncertain = set()
    for region in sorted({region for path_state, _ in paths for region in path_state.status}):
        dead = [(path_state, result) for path_state, result in paths if region in path_state.status]
        if len(dead) == len(paths):
            reach = 'token'
        else:
            routes = {reaches(path_state, result, region, frame, caller_envs) for path_state, result in dead}
            reach = 'token' if 'token' in routes else 'poison' if 'poison' in routes else ''
        if not reach:
            continue
        status[region] = dead[0][0].status[region]
        if reach == 'poison' or any(region in path_state.uncertain for path_state, _ in dead):
            uncertain.add(region)
    return status, uncertain


def reaches(state: State, result: Value, region: str, frame: str | None, caller_envs: list[dict[str, Value]]) -> str:
    if frame is None:
        values = list(state.memory.values()) + list(state.env.values())
    else:
        exited = frame_stack(frame)
        values = [value for (cell_region, _), value in state.memory.items() if not cell_region.startswith(exited)]
    values += [value for env in caller_envs for value in env.values()]
    values.append(result)
    if any(token.region == region for value in values for token in value.tokens):
        return 'token'
    return 'poison' if any(value.poison for value in values) else ''


def join_paths(target: State, paths: list[State], caller_envs: list[dict[str, Value]]):
    status, uncertain = join_status([(path, Value()) for path in paths], None, caller_envs)
    for path in paths:
        if path is not target:
            merge_into(target, path)
    target.status = status
    target.uncertain = uncertain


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


def merge_branches(target: State, branches: list[State], caller_envs: list[dict[str, Value]]):
    continuing = [branch for branch in branches if branch.flow not in ('return', 'noreturn')]
    if not continuing:
        target.flow = 'noreturn'
        return
    selected = continuing
    existing_regions = set(target.kind)
    cells = {cell for branch in selected for cell in branch.memory if cell[0] in existing_regions}
    uncertain = {cell for cell in cells if any(cell not in branch.memory for branch in selected)}
    status, maybe = join_status([(branch, Value()) for branch in selected], None, caller_envs)
    for branch in selected:
        merge_into(target, branch)
    target.status = status
    target.uncertain = maybe
    for cell in uncertain:
        target.memory[cell] = union([target.memory.get(cell, Value()), Value(poison=True)])
    flows = {branch.flow for branch in selected}
    target.flow = flows.pop() if len(flows) == 1 else ''
    target.result = union(branch.result for branch in selected)


def canonical(value: Value) -> str:
    tokens = sorted(repr(token) for token in value.tokens)
    fields = [canonical(field) for field in value.fields]
    return repr((tokens, fields, value.origin, value.poison, value.exit_kind, value.length))


def state_signature(state: State) -> str:
    return repr((sorted(state.status.items()), sorted(state.uncertain), sorted(state.kind.items()),
                 sorted((region, sorted(owner)) for region, owner in state.owner.items()), sorted(state.extent.items()),
                 sorted(state.generation.items()), sorted(state.checks.items()), state.flow, canonical(state.result),
                 sorted((key, state_signature(error_state)) for key, error_state in state.errors.items()),
                 sorted((repr(k), canonical(v)) for k, v in state.memory.items()), sorted((k, canonical(v)) for k, v in state.env.items()),
                 sorted((repr(k), v) for k, v in state.suspended.items())))


SCALAR_TAGS = frozenset('add add_safe sub sub_safe mul mul_safe div div_floor div_trunc div_exact rem mod cmp_eq cmp_neq cmp_lt cmp_lte cmp_gt cmp_gte cmp_lte_errors_len bool_not not and or xor bit_and bit_or shl shl_exact shr min max add_wrap sub_wrap mul_wrap add_sat sub_sat shl_sat abs clz ctz popcount byte_swap bit_reverse int_cast fpext reduce get_union_tag is_named_enum_value tag_name error_name int_from_error error_from_int error_set_has_value ret_addr is_null is_non_null is_err is_non_err unwrap_errunion_err wrap_errunion_err err_name int_from_bool slice_len breakpoint fence'.split())
