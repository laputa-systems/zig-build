import dataclasses
import json
from pathlib import Path
import re
from collections.abc import Callable

if __package__:
    from .parser import Function, Instruction, Operand
else:
    from parser import Function, Instruction, Operand

CONTRACT_DIRECTORY = Path(__file__).resolve().parents[1] / 'contracts'

EFFECTS = frozenset((
    'observe', 'reads', 'print', 'print-bytes', 'panic',
    'allocate-one', 'allocate-many', 'free-one', 'free-many', 'allocate-byte-slice', 'free-byte-slice',
    'allocator-handle', 'arena-handle', 'allocator-deinit', 'arena-init', 'arena-reset', 'arena-deinit',
    'list-grow', 'list-append', 'list-add', 'list-push', 'list-slot', 'list-pop', 'list-storage', 'list-deinit',
    'list-byte-append', 'list-byte-deinit',
    'intern-names-grow', 'intern-names-push', 'intern-names-pop', 'intern-names-deinit',
    'intern-chunks-append', 'intern-chunks-deinit',
    'swiss-get', 'swiss-put', 'swiss-deinit', 'btree-get', 'btree-put', 'btree-clear',
    'sqlite-open', 'sqlite-prepare', 'sqlite-close', 'sqlite-step', 'sqlite-reset', 'sqlite-finalize',
    'sqlite-parameter-name', 'sqlite-column',
))
CAPABILITIES = frozenset(('sqlite', 'print_safe', 'default_panic', 'reviewed_fixtures', 'intern_pool'))


class InvalidContract(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class Declaration:
    source: str
    qualified_name: str
    declaration_sha256: str
    source_sha256: str | None

    def binds(self, function: Function) -> bool:
        binding = function.binding
        return (binding is not None and not function.unsupported_identity and function.declaration is not None
                and function.declaration.rpartition('::')[0] == self.source
                and (self.source_sha256 is None or function.source_digest == self.source_sha256)
                and binding.qualified_name == self.qualified_name
                and binding.declaration_sha256 == self.declaration_sha256)


@dataclasses.dataclass(frozen=True)
class CallSite:
    tag: str
    origin: str


@dataclasses.dataclass(frozen=True)
class Contract:
    declaration: Declaration
    target: str
    signatures: frozenset[str]
    effect: str
    reason: str
    capability: str | None
    callers: frozenset[Declaration]
    call: CallSite | None
    shape: str | None
    calls: Declaration | None
    message_length: int | None


@dataclasses.dataclass(frozen=True)
class NameContract:
    pattern: str
    effect: str
    reason: str
    capability: str | None


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidContract(f'duplicate field {key!r}')
        result[key] = value
    return result


def _fields(value: object, label: str, required: set[str], optional: set[str] = frozenset()) -> dict[str, object]:
    if type(value) is not dict:
        raise InvalidContract(f'{label} must be an object')
    missing = required - value.keys()
    unknown = value.keys() - required - optional
    if missing or unknown:
        raise InvalidContract(f'{label}: missing fields {sorted(missing)}, unknown fields {sorted(unknown)}')
    return value


def _string(value: object, label: str) -> str:
    if type(value) is not str or not value:
        raise InvalidContract(f'{label} must be a non-empty string')
    return value


def _choice(value: object, label: str, choices: frozenset[str]) -> str:
    text = _string(value, label)
    if text not in choices:
        raise InvalidContract(f'{label} {text!r} is not one of {sorted(choices)}')
    return text


def _digest(value: object, label: str) -> str:
    digest = _string(value, label)
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise InvalidContract(f'{label} must be a lowercase SHA-256 hex digest')
    return digest


def _declaration(value: object, label: str, *, file_pinned: bool) -> Declaration:
    fields = _fields(value, label, {'source', 'qualified_name', 'declaration_sha256'} | ({'source_sha256'} if file_pinned else set()),
                     set() if file_pinned else {'source_sha256'})
    source = _string(fields['source'], label + ' source')
    if not re.fullmatch(r'(?:root|std|dep(?:/[A-Za-z0-9_-]+)+):[^:]+', source):
        raise InvalidContract(f'{label} source must name a module file')
    return Declaration(source, _string(fields['qualified_name'], label + ' qualified_name'),
                       _digest(fields['declaration_sha256'], label + ' declaration_sha256'),
                       _digest(fields['source_sha256'], label + ' source_sha256') if 'source_sha256' in fields else None)


SHAPE_FIELDS = {None: frozenset(), 'pointer-barrier': frozenset(),
                'default-panic': frozenset(('calls', 'message_length')), 'empty-print': frozenset(('calls',))}


@dataclasses.dataclass(frozen=True)
class Requirement:
    capability: str | None = None
    callers: bool = False
    call: bool = False
    shape: str | None = None
    source_pinned: bool = True


PLAIN = (Requirement(),)
INTERN_POOL = (Requirement('intern_pool', callers=True),)
SQLITE = (Requirement('sqlite'),)
REQUIREMENTS: dict[str, tuple[Requirement, ...]] = {
    'observe': (Requirement(shape='pointer-barrier', source_pinned=False), Requirement(call=True)),
    'panic': (Requirement('default_panic', shape='default-panic'),),
    'print': (Requirement('print_safe', shape='empty-print'), Requirement('print_safe')),
    'print-bytes': (Requirement('print_safe'),),
    'allocate-one': PLAIN, 'free-one': PLAIN, 'allocate-byte-slice': PLAIN, 'free-byte-slice': PLAIN,
    'arena-handle': PLAIN, 'arena-init': PLAIN, 'arena-deinit': PLAIN, 'arena-reset': PLAIN,
    'allocator-deinit': (Requirement(), Requirement('reviewed_fixtures')),
    'list-byte-append': (Requirement('reviewed_fixtures'),), 'list-byte-deinit': (Requirement('reviewed_fixtures'),),
    'intern-names-grow': INTERN_POOL, 'intern-names-push': INTERN_POOL, 'intern-names-pop': INTERN_POOL,
    'intern-names-deinit': INTERN_POOL, 'intern-chunks-append': INTERN_POOL, 'intern-chunks-deinit': INTERN_POOL,
    'swiss-get': INTERN_POOL, 'swiss-put': INTERN_POOL, 'swiss-deinit': INTERN_POOL,
    'btree-get': PLAIN, 'btree-put': PLAIN, 'btree-clear': PLAIN,
    'sqlite-open': SQLITE, 'sqlite-prepare': SQLITE, 'sqlite-close': SQLITE, 'sqlite-step': SQLITE,
    'sqlite-reset': SQLITE, 'sqlite-finalize': SQLITE, 'sqlite-parameter-name': SQLITE, 'sqlite-column': SQLITE,
}


def name_capability(effect: str) -> str | None:
    return 'sqlite' if effect.startswith('sqlite-') else None


def _contract(value: object, label: str) -> Contract:
    fields = _fields(value, label, {'declaration', 'target', 'signatures', 'effect', 'reason'},
                     {'capability', 'callers', 'call', 'shape', 'calls', 'message_length'})
    signatures = fields['signatures']
    if type(signatures) is not list or not signatures:
        raise InvalidContract(f'{label} signatures must be a non-empty list')
    for signature in signatures:
        if signature_parameters(_string(signature, label + ' signature')) is None or signature_result(signature) is None:
            raise InvalidContract(f'{label} signature {signature!r} is not a function signature')
    if len(set(signatures)) != len(signatures):
        raise InvalidContract(f'{label} signatures repeat')
    effect = _choice(fields['effect'], label + ' effect', EFFECTS)
    capability = _choice(fields['capability'], label + ' capability', CAPABILITIES) if 'capability' in fields else None
    callers = fields.get('callers')
    if callers is not None and (type(callers) is not list or not callers):
        raise InvalidContract(f'{label} callers must be a non-empty list')
    caller_set = frozenset(_declaration(caller, f'{label} caller {index}', file_pinned=True) for index, caller in enumerate(callers or ()))
    if callers is not None and len(caller_set) != len(callers):
        raise InvalidContract(f'{label} callers repeat')
    call = None
    if 'call' in fields:
        site = _fields(fields['call'], label + ' call', {'tag', 'origin'})
        call = CallSite(_string(site['tag'], label + ' call tag'), _string(site['origin'], label + ' call origin'))
    shape = _choice(fields['shape'], label + ' shape', frozenset(name for name in SHAPE_FIELDS if name)) if 'shape' in fields else None
    present = frozenset(name for name in ('calls', 'message_length') if name in fields)
    if present != SHAPE_FIELDS[shape]:
        raise InvalidContract(f'{label} shape {shape!r} requires exactly the fields {sorted(SHAPE_FIELDS[shape])}')
    length = fields.get('message_length')
    if length is not None and (type(length) is not int or length <= 0):
        raise InvalidContract(f'{label} message_length must be a positive integer')
    declaration = _declaration(fields['declaration'], label + ' declaration', file_pinned=False)
    requirement = Requirement(capability, bool(caller_set), call is not None, shape, declaration.source_sha256 is not None)
    if requirement not in REQUIREMENTS.get(effect, ()):
        raise InvalidContract(f'{label} effect {effect!r} does not allow {requirement}')
    if effect == 'print' and any(bool(runtime_signature_parameters(signature)) == (shape == 'empty-print') for signature in signatures):
        raise InvalidContract(f'{label} print takes runtime arguments exactly when it has no empty-print shape')
    return Contract(declaration, _string(fields['target'], label + ' target'),
                    frozenset(signatures), effect, _string(fields['reason'], label + ' reason'),
                    capability, caller_set, call, shape,
                    _declaration(fields['calls'], label + ' calls', file_pinned=True) if 'calls' in fields else None, length)


def _name_contract(value: object, label: str) -> NameContract:
    fields = _fields(value, label, {'pattern', 'effect', 'reason'}, {'capability'})
    pattern = _string(fields['pattern'], label + ' pattern')
    try:
        re.compile(pattern)
    except re.error as exc:
        raise InvalidContract(f'{label} pattern: {exc}') from exc
    effect = _choice(fields['effect'], label + ' effect', EFFECTS)
    capability = _choice(fields['capability'], label + ' capability', CAPABILITIES) if 'capability' in fields else None
    if capability != name_capability(effect):
        raise InvalidContract(f'{label} effect {effect!r} requires capability {name_capability(effect)!r}')
    return NameContract(pattern, effect, _string(fields['reason'], label + ' reason'), capability)


def contract_files(directory: Path = CONTRACT_DIRECTORY) -> list[Path]:
    return sorted(directory.glob('*.json'))


def load_contracts(directory: Path = CONTRACT_DIRECTORY) -> tuple[tuple[Contract, ...], tuple[NameContract, ...]]:
    contracts: list[Contract] = []
    names: list[NameContract] = []
    for path in contract_files(directory):
        try:
            document = json.loads(path.read_bytes(), object_pairs_hook=_unique_object)
        except json.JSONDecodeError as exc:
            raise InvalidContract(f'{path.name}: {exc}') from exc
        fields = _fields(document, path.name, set(), {'contracts', 'name_contracts'})
        if len(fields) != 1:
            raise InvalidContract(f'{path.name} must hold exactly one of contracts or name_contracts')
        (kind, entries), = fields.items()
        if type(entries) is not list or not entries:
            raise InvalidContract(f'{path.name} {kind} must be a non-empty list')
        for index, entry in enumerate(entries):
            label = f'{path.name} {kind}[{index}]'
            if kind == 'contracts':
                contracts.append(_contract(entry, label))
            else:
                names.append(_name_contract(entry, label))
    patterns = [contract.pattern for contract in names]
    if len(set(patterns)) != len(patterns):
        raise InvalidContract('two name contracts share a pattern')
    bindings = set()
    for contract in contracts:
        for signature in contract.signatures:
            key = (contract.declaration, contract.target, signature)
            if key in bindings:
                raise InvalidContract(f'two contracts bind {contract.declaration.qualified_name} {signature}')
            bindings.add(key)
    return tuple(contracts), tuple(names)


def signature_result(signature: str) -> str | None:
    text = signature.removeprefix('noinline ')
    if not text.startswith('fn ('):
        return None
    depth = 0
    for index in range(3, len(text)):
        if text[index] == '(':
            depth += 1
        elif text[index] == ')':
            depth -= 1
            if depth == 0:
                return text[index + 2:] if text[index + 1:index + 2] == ' ' else None
    return None


def signature_parameters(signature: str) -> tuple[str, ...] | None:
    text = signature.removeprefix('noinline ')
    if not text.startswith('fn ('):
        return None
    parameters, depth, start = [], 0, 4
    for index in range(4, len(text)):
        character = text[index]
        if character in '([{':
            depth += 1
        elif character in ')]}':
            if depth == 0:
                if character != ')':
                    return None
                last = text[start:index].strip()
                if last:
                    parameters.append(last)
                elif parameters:
                    return None
                return tuple(parameters)
            depth -= 1
        elif character == ',' and depth == 0:
            parameter = text[start:index].strip()
            if not parameter:
                return None
            parameters.append(parameter)
            start = index + 1
    return None


ZERO_BIT_PARAMETERS = frozenset(('@TypeOf(.{})',))


def runtime_signature_parameters(signature: str) -> tuple[str, ...] | None:
    parameters = signature_parameters(signature)
    return None if parameters is None else tuple(parameter for parameter in parameters if parameter not in ZERO_BIT_PARAMETERS)


def runtime_parameters(function: Function) -> tuple[str | None, ...]:
    return tuple(node.result_type for node in function.body if node.tag == 'arg')


def pointer_barrier(contract: Contract, function: Function, result_type: str, functions: dict[str, list[Function]]) -> bool:
    parameters = runtime_parameters(function)
    if len(parameters) != 1 or function.binding.signature != f'fn ({parameters[0]}) {result_type}':
        return False
    if any(node.arms for node in function.body):
        return False
    body = [node for node in function.body if node.tag not in ('dbg_stmt', 'save_err_return_trace_index')]
    if [node.tag for node in body] != ['arg', 'alloc', 'store_safe', 'ptr_cast', 'assembly', 'ret_safe']:
        return False
    argument, slot, store, cast, _, ret = body
    return (argument.result_type is not None and slot.result_type == '*' + argument.result_type
            and store.operands == (Operand('ref', slot.number), Operand('ref', argument.number))
            and cast.operands == (Operand('ref', slot.number),)
            and ret.operands == (Operand('constant', None, 'void'),))


def single_callee(functions: dict[str, list[Function]], target: Operand) -> Function | None:
    if target.kind != 'function' or not isinstance(target.value, str):
        return None
    entries = functions.get(target.value, [])
    return entries[0] if len(entries) == 1 else None


def default_panic(contract: Contract, function: Function, result_type: str, functions: dict[str, list[Function]]) -> bool:
    if result_type != 'noreturn' or runtime_parameters(function):
        return False
    body = [node for node in function.body if node.tag != 'dbg_stmt']
    if body and body[0].tag == 'save_err_return_trace_index' and body[0].operands == () and body[0].result_type == 'usize':
        body = body[1:]
    if [node.tag for node in body] != ['ret_addr', 'wrap_optional', 'call', 'unreach'] or any(node.arms for node in function.body):
        return False
    address, optional, call, _ = body
    if (address.result_type != 'usize' or optional.result_type != '?usize'
            or optional.operands != (Operand('ref', address.number),)
            or call.result_type != 'noreturn' or not call.operands or len(call.operands) != 3):
        return False
    target, message, trace = call.operands
    if message != Operand('byte_slice', contract.message_length, '[]const u8') or trace != Operand('ref', optional.number):
        return False
    handler = single_callee(functions, target)
    return handler is not None and contract.calls.binds(handler)


def empty_print(contract: Contract, function: Function, result_type: str, functions: dict[str, list[Function]]) -> bool:
    calls = []

    def visit(nodes: list[Instruction]):
        for node in nodes:
            if node.tag == 'call' and node.operands and isinstance(node.operands[0], Operand):
                callee = single_callee(functions, node.operands[0])
                if callee is not None and contract.calls.binds(callee):
                    calls.append(node)
            for arm in node.arms:
                visit(arm)
    visit(function.body)
    if len(calls) != 1 or len(calls[0].operands) != 3:
        return False
    argument = calls[0].operands[2]
    return (isinstance(argument, Operand) and argument.kind == 'aggregate' and argument.value == ()
            and argument.type_name == '@TypeOf(.{})')


SHAPES: dict[str, Callable[[Contract, Function, str, dict[str, list[Function]]], bool]] = {
    'pointer-barrier': pointer_barrier, 'default-panic': default_panic, 'empty-print': empty_print,
}


class ContractSet:
    def __init__(self, contracts: tuple[Contract, ...], names: tuple[NameContract, ...]):
        self.names = names
        self.index: dict[tuple[str, str], list[Contract]] = {}
        for contract in contracts:
            self.index.setdefault((contract.declaration.qualified_name, contract.declaration.declaration_sha256), []).append(contract)

    def bind(self, function: Function, result_type: str | None, functions: dict[str, list[Function]],
             capabilities: frozenset[str], *, caller: Function | None = None, call: CallSite | None = None) -> tuple[str, str, str] | None:
        binding = function.binding
        if (binding is None or result_type is None or signature_result(binding.signature) != result_type
                or runtime_parameters(function) != runtime_signature_parameters(binding.signature)):
            return None
        for contract in self.index.get((binding.qualified_name, binding.declaration_sha256), ()):
            if (contract.declaration.binds(function) and function.target == contract.target
                    and binding.signature in contract.signatures
                    and (contract.capability is None or contract.capability in capabilities)
                    and (not contract.callers or caller is not None and any(declaration.binds(caller) for declaration in contract.callers))
                    and (contract.call is None or call == contract.call)
                    and (contract.shape is None or SHAPES[contract.shape](contract, function, result_type, functions))):
                return function.declaration, contract.effect, contract.reason
        return None

    def bind_name(self, name: str, capabilities: frozenset[str]) -> tuple[str, str, str] | None:
        for contract in self.names:
            if (contract.capability is None or contract.capability in capabilities) and re.fullmatch(contract.pattern, name):
                return contract.pattern, contract.effect, contract.reason
        return None


DECLARED = ContractSet(*load_contracts())
