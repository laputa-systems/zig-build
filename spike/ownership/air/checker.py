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
    requirements: list[tuple[str, str, tuple[tuple[str, int | str], ...]]]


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
    kind: dict[str, str] = dataclasses.field(default_factory=dict)
    owner: dict[str, frozenset[str]] = dataclasses.field(default_factory=dict)
    extent: dict[str, str] = dataclasses.field(default_factory=dict)
    suspended: dict[Token, tuple[str, tuple[int, int]]] = dataclasses.field(default_factory=dict)
    errors: dict[str, State] = dataclasses.field(default_factory=dict)
    checks: dict[str, tuple[str, bool]] = dataclasses.field(default_factory=dict)
    loc: tuple[int, int] = (0, 0)
    flow: str = ''
    result: Value = dataclasses.field(default_factory=Value)


def clone_state(state: State) -> State:
    return State(env=dict(state.env), memory=dict(state.memory), status=dict(state.status),
                 kind=dict(state.kind), owner=dict(state.owner), extent=dict(state.extent), suspended=dict(state.suspended),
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
        self.requirements: set[tuple[str, str, tuple[tuple[str, int | str], ...]]] = set()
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
                self.requirements.add(('live', token.region, token.path))
            dead = state.status.get(token.region)
            if dead:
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

    def memory_load(self, state: State, pointer: Value) -> Value:
        if not pointer.tokens:
            self.unknown('unknown-provenance')
        self.use(state, pointer)
        value = union(read_cell(state.memory, token.region, token.path) for token in pointer.tokens)
        if len(pointer.tokens) == 1:
            t = next(iter(pointer.tokens))
            value.origin = (t.region, t.path)
        return value

    def memory_store(self, state: State, pointer: Value, value: Value):
        self.use(state, pointer, write=True)
        for token in pointer.tokens:
            if len(pointer.tokens) == 1:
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
        for token in value.tokens:
            kind = state.kind.get(token.region, 'unknown')
            if any(step[0] == 'field' for step in token.path):
                self.violations.add(('R2', token.borrow, loc, loc))
                continue
            if token.path:
                self.unknown('free-base')
                continue
            if token.region in state.status:
                self.violations.add(('R2', token.borrow, state.status[token.region], loc))
            elif kind in ('stack', 'global', 'const'):
                self.violations.add(('R2', token.borrow, loc, loc))
            elif kind == 'param':
                self.requirements.add(('free-capable', token.region, token.path))
            elif kind != 'heap':
                self.unknown('unknown-provenance')
            elif not handle.tokens or token.region not in state.owner:
                self.unknown('allocator-handle')
            elif not (state.owner[token.region] & frozenset(t.region for t in handle.tokens)):
                self.violations.add(('R2', token.borrow, loc, loc))
            elif len(state.owner[token.region]) != 1 or len({t.region for t in handle.tokens}) != 1:
                self.unknown('possible-allocator-mismatch')
            elif state.extent.get(token.region) != extent:
                self.unknown('free-extent')
            state.status[token.region] = loc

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
                region = 'heap:' + frame + ':' + node.number
                if region in state.kind:
                    self.unknown('loop-allocation-reuse')
                state.kind[region] = 'heap'
                state.owner[region] = frozenset(t.region for t in args[0].tokens) if args else frozenset()
                if not state.owner[region]:
                    self.unknown('allocator-handle')
                state.extent[region] = effect.removeprefix('allocate-')
                state.status.pop(region, None)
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
                handles = frozenset(t.region for t in args[0].tokens) if args else frozenset()
                if not handles:
                    self.unknown('allocator-handle')
                for region, owner in state.owner.items():
                    if owner & handles:
                        state.status[region] = state.loc
                return Value()
            if effect in ('arena-reset', 'arena-deinit'):
                handles = frozenset(t.region for t in args[0].tokens) if args and effect == 'arena-reset' else frozenset([args[0].origin[0]]) if args and args[0].origin else frozenset()
                if not handles or effect == 'arena-deinit':
                    self.unknown('arena-origin')
                for region, owner in state.owner.items():
                    if owner & handles:
                        state.status[region] = state.loc
                return Value()
            if effect in ('print', 'panic'):
                for arg in args:
                    self.use(state, arg)
                return Value()
            if effect == 'observe':
                return Value()
        if not name.startswith(self.root_prefixes):
            self.missing.add(name)
            self.unknown('missing-effect')
            return Value(poison=True)
        if name in self.active:
            self.unknown('recursive-summary')
            return Value(poison=True)
        self.active.append(name)
        before_env, before_loc = state.env, state.loc
        state.env = {}
        frame_id = frame + '/' + node.number
        results, error_exit = self.function(self.functions[name][0], state, args, frame_id)
        self.active.pop()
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
            merged = normal[0][0]
            for other, _ in normal[1:]:
                merge_into(merged, other)
            state.memory = merged.memory
            state.kind = merged.kind
            state.owner = merged.owner
            state.extent = merged.extent
            state.status = merged.status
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
            region = 'stack:' + frame + ':' + node.number
            if region in state.kind:
                self.unknown('loop-allocation-reuse')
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
        elif tag in ('ptr_cast', 'bit_cast', 'addrspace_cast', 'wrap_optional', 'optional_payload', 'optional_payload_ptr', 'unwrap_errunion_payload', 'unwrap_errunion_payload_ptr', 'wrap_errunion_payload', 'error_cast', 'intcast', 'trunc', 'array_to_slice', 'slice_ptr'):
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
            if tag == 'dbg_inline_block':
                self.unknown('inline-effects')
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
                merge_branches(state, branches)
        elif tag in ('loop', 'loop_switch_br'):
            if node.arms:
                entry = clone_state(state)
                previous = None
                for _ in range(32):
                    body_state = clone_state(state)
                    body_state.flow = ''
                    self.walk(body_state, node.arms[0], frame, baseline)
                    merge_into(state, body_state)
                    signature = state_signature(state)
                    if signature == previous:
                        break
                    previous = signature
                else:
                    self.unknown('budget:loop')
                merge_into(state, entry)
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
                self.unknown('memory-copy')
        elif tag in ('ptr_from_int', 'int_from_ptr', 'ptr_add', 'ptr_sub', 'assembly', 'field_parent_ptr', 'atomic_rmw', 'cmpxchg_strong', 'cmpxchg_weak'):
            self.unknown('unsupported:' + tag)
            out.poison = True
        elif tag in ('add_with_overflow', 'sub_with_overflow', 'mul_with_overflow'):
            values = [self.value(state, '%' + ref) for ref in re.findall(r'%([0-9]+)!?', text)]
            if any(v.tokens or v.poison for v in values):
                self.unknown('unsupported:' + tag)
            out.fields = (Value(), Value())
        elif tag in ('slice_len', 'is_null', 'is_non_null'):
            value = get(len(operands) - 1)
            if value.poison:
                self.unknown('unknown-provenance')
            out = Value()
        elif tag in SCALAR_TAGS:
            values = [self.value(state, '%' + ref) for ref in re.findall(r'%([0-9]+)!?', text)]
            if any(v.tokens or v.poison for v in values):
                self.unknown('unsupported:' + tag)
                out.poison = True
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
        return {'function': name, 'verdict': verdict, 'violations': sorted(self.violations), 'unproven': sorted(self.unproven), 'contracts': sorted(self.contracts), 'missing': sorted(self.missing), 'unresolved': sorted(self.unresolved), 'requirements': sorted(self.requirements, key=repr)}


type Path = tuple[tuple[str, int | str], ...]
type Memory = dict[tuple[str, Path], Value]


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


def merge_into(target: State, other: State):
    for key, value in other.memory.items():
        target.memory[key] = union([target.memory[key], value]) if key in target.memory else value
    target.kind.update(other.kind)
    target.owner.update(other.owner)
    target.extent.update(other.extent)
    target.status.update(other.status)
    for token, suspension in other.suspended.items():
        if token in target.suspended and target.suspended[token][0] != suspension[0]:
            target.suspended[token] = ('possible', suspension[1])
        else:
            target.suspended[token] = suspension
    for key, value in other.env.items():
        target.env[key] = union([target.env[key], value]) if key in target.env else value


def merge_branches(target: State, branches: list[State]):
    continuing = [branch for branch in branches if branch.flow not in ('return', 'noreturn')]
    if not continuing:
        target.flow = 'noreturn'
        return
    selected = continuing
    existing_regions = set(target.kind)
    cells = {cell for branch in selected for cell in branch.memory if cell[0] in existing_regions}
    uncertain = {cell for cell in cells if any(cell not in branch.memory for branch in selected)}
    for branch in selected:
        merge_into(target, branch)
    for cell in uncertain:
        target.memory[cell] = union([target.memory.get(cell, Value()), Value(poison=True)])
    flows = {branch.flow for branch in selected}
    target.flow = flows.pop() if len(flows) == 1 else ''
    target.result = union(branch.result for branch in selected)


def state_signature(state: State) -> str:
    return repr((sorted(state.status.items()), sorted((str(k), repr(v)) for k, v in state.memory.items()), sorted((str(k), repr(v)) for k, v in state.env.items()), sorted((str(k), repr(v)) for k, v in state.suspended.items())))


SCALAR_TAGS = frozenset('add add_safe sub sub_safe mul mul_safe div div_floor div_trunc rem mod cmp_eq cmp_neq cmp_lt cmp_lte cmp_gt cmp_gte bool_not not and or xor shl shr min max is_null is_non_null is_err is_non_err unwrap_errunion_err wrap_errunion_err err_name int_from_bool slice_len breakpoint fence'.split())
