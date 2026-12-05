import dataclasses
import json
from pathlib import Path
import re
from collections.abc import Callable

if __package__:
    from .parser import Function, Operand
else:
    from parser import Function, Operand

CONTRACT_DIRECTORY = Path(__file__).resolve().parents[1] / 'contracts'

EFFECTS = frozenset((
    'observe', 'reads', 'print', 'panic', 'alignment-units',
    'allocate-one', 'allocate-many', 'free-one', 'free-many', 'allocate-slice', 'free-slice',
    'allocator-handle', 'arena-handle', 'allocator-deinit', 'arena-init', 'arena-reset', 'arena-deinit',
    'list-grow', 'list-append', 'list-add', 'list-push', 'list-slot', 'list-pop', 'list-storage', 'list-deinit',
    'list-byte-append',
    'intern-names-grow', 'intern-names-push', 'intern-names-pop', 'intern-names-deinit',
    'intern-chunks-append', 'intern-chunks-deinit',
    'key-table-get', 'key-table-put', 'key-table-deinit',
    'sqlite-open', 'sqlite-prepare', 'sqlite-close', 'sqlite-step', 'sqlite-reset', 'sqlite-finalize',
    'sqlite-parameter-name', 'sqlite-column',
))
CAPABILITIES = frozenset(('sqlite', 'reviewed_fixtures', 'intern_pool'))
STRUCTURED_CAPABILITIES = frozenset(('reviewed_fixtures', 'intern_pool'))
INTERFACE_EFFECTS = ('allocator-alloc', 'allocator-resize', 'allocator-remap', 'allocator-free')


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
    signatures: frozenset[str] | None
    effect: str
    reason: str
    capability: str | None
    callers: frozenset[Declaration]
    call: CallSite | None
    shape: str | None
    table_policy: 'TablePolicy | None' = None
    export_gap: bool = False

    def binds_signature(self, signature: str) -> bool:
        return self.signatures is None or signature in self.signatures


@dataclasses.dataclass(frozen=True)
class TablePolicy:
    """Bucket policy of a key table: the first allocation holds `initial` buckets, a table of b buckets holds
    b // load[1] * load[0] entries, and an insertion of a new key into a full table multiplies the bucket count by
    `growth`. Only the `key-table-put` effect reads it, to prove that an insertion cannot allocate."""
    initial: int
    load: tuple[int, int]
    growth: int

    def capacity(self, buckets: int) -> int:
        return buckets // self.load[1] * self.load[0]

    def grown(self, buckets: int) -> int:
        return self.initial if buckets == 0 else buckets * self.growth

    def reachable(self, buckets: int) -> bool:
        if buckets == 0:
            return True
        size = self.initial
        while size < buckets:
            size *= self.growth
        return size == buckets


class BoundContract(tuple):
    """The (declaration, effect, reason) triple of a bound contract, carrying the contract's table policy."""
    table_policy: TablePolicy | None

    def __new__(cls, declaration: str, effect: str, reason: str, table_policy: TablePolicy | None = None):
        bound = super().__new__(cls, (declaration, effect, reason))
        bound.table_policy = table_policy
        return bound


@dataclasses.dataclass(frozen=True)
class InterfaceField:
    index: int
    name: str
    pointer_type: str
    effect: str


IMPLEMENTATION_CONTEXTS = ('reviewed-backing', 'any')


@dataclasses.dataclass(frozen=True)
class Implementation:
    declaration: Declaration
    target: str
    context: str
    reason: str

    def binds(self, function: Function) -> bool:
        return self.declaration.binds(function) and function.target == self.target


@dataclasses.dataclass(frozen=True)
class Interface:
    declaration: Declaration
    target: str
    handle: str
    fields: tuple[InterfaceField, ...]
    implementations: tuple[Implementation, ...]
    reason: str

    def implementation(self, definer: Function) -> Implementation | None:
        return next((implementation for implementation in self.implementations if implementation.binds(definer)), None)

    @property
    def identity(self) -> str:
        return self.declaration.source + '::' + self.declaration.qualified_name

    def field(self, table_pointer_type: str | None, index: int, pointer_type: str | None, source_digests: frozenset[str],
              target: str | None) -> InterfaceField | None:
        if (table_pointer_type != '*const ' + self.declaration.qualified_name or target != self.target
                or source_digests != {self.declaration.source_sha256} or not 0 <= index < len(self.fields)):
            return None
        field = self.fields[index]
        return field if field.pointer_type == pointer_type else None


@dataclasses.dataclass(frozen=True)
class SpanAnchor:
    source: str
    source_sha256: str
    target: str
    reason: str

    def covers(self, function: Function) -> bool:
        return (function.declaration is not None and function.declaration.rpartition('::')[0] == self.source
                and function.source_digest == self.source_sha256 and function.target == self.target)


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


@dataclasses.dataclass(frozen=True)
class Requirement:
    capability: str | None = None
    callers: bool = False
    call: bool = False
    shape: str | None = None
    source_pinned: bool = True
    every_instance: bool = False


PLAIN = (Requirement(),)
INTERN_POOL = (Requirement('intern_pool', callers=True),)
TABLE_POLICY_EFFECTS = frozenset(('key-table-put',))
EXPORT_GAP_EFFECTS = frozenset(('alignment-units', 'allocate-slice'))
REQUIREMENTS: dict[str, tuple[Requirement, ...]] = {
    'observe': (Requirement(shape='pointer-barrier', source_pinned=False), Requirement(call=True)),
    'panic': (Requirement(), Requirement(every_instance=True)),
    'print': (Requirement(every_instance=True),),
    'alignment-units': PLAIN,
    'allocate-one': PLAIN, 'free-one': PLAIN,
    'allocate-slice': (Requirement(every_instance=True),), 'free-slice': (Requirement(every_instance=True),),
    'arena-handle': PLAIN, 'arena-init': PLAIN, 'arena-deinit': PLAIN, 'arena-reset': PLAIN,
    'allocator-deinit': PLAIN,
    'list-byte-append': (Requirement('reviewed_fixtures'),),
    'intern-names-grow': INTERN_POOL, 'intern-names-push': INTERN_POOL, 'intern-names-pop': INTERN_POOL,
    'intern-names-deinit': INTERN_POOL, 'intern-chunks-append': INTERN_POOL, 'intern-chunks-deinit': INTERN_POOL,
    'key-table-get': PLAIN, 'key-table-put': PLAIN, 'key-table-deinit': PLAIN,
    'sqlite-open': PLAIN, 'sqlite-prepare': PLAIN, 'sqlite-close': PLAIN, 'sqlite-step': PLAIN,
    'sqlite-reset': PLAIN, 'sqlite-finalize': PLAIN, 'sqlite-parameter-name': PLAIN, 'sqlite-column': PLAIN,
}


def name_capability(effect: str) -> str | None:
    return 'sqlite' if effect.startswith('sqlite-') else None


def _contract(value: object, label: str) -> Contract:
    fields = _fields(value, label, {'declaration', 'target', 'effect', 'reason'},
                     {'signatures', 'every_instance', 'capability', 'callers', 'call', 'shape', 'table_policy', 'export_gap'})
    if ('signatures' in fields) == ('every_instance' in fields):
        raise InvalidContract(f'{label} needs exactly one of signatures or every_instance')
    if 'every_instance' in fields and fields['every_instance'] is not True:
        raise InvalidContract(f'{label} every_instance must be true')
    signatures = fields.get('signatures')
    if signatures is not None:
        if type(signatures) is not list or not signatures:
            raise InvalidContract(f'{label} signatures must be a non-empty list')
        for signature in signatures:
            if signature_parameters(_string(signature, label + ' signature')) is None or signature_result(signature) is None:
                raise InvalidContract(f'{label} signature {signature!r} is not a function signature')
        if len(set(signatures)) != len(signatures):
            raise InvalidContract(f'{label} signatures repeat')
    effect = _choice(fields['effect'], label + ' effect', EFFECTS)
    capability = _choice(fields['capability'], label + ' capability', STRUCTURED_CAPABILITIES) if 'capability' in fields else None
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
    shape = _choice(fields['shape'], label + ' shape', frozenset(SHAPES)) if 'shape' in fields else None
    declaration = _declaration(fields['declaration'], label + ' declaration', file_pinned=False)
    requirement = Requirement(capability, bool(caller_set), call is not None, shape, declaration.source_sha256 is not None,
                              signatures is None)
    if requirement not in REQUIREMENTS.get(effect, ()):
        raise InvalidContract(f'{label} effect {effect!r} does not allow {requirement}')
    policy = None
    if 'table_policy' in fields:
        if effect not in TABLE_POLICY_EFFECTS:
            raise InvalidContract(f'{label} effect {effect!r} takes no table_policy')
        policy = _table_policy(fields['table_policy'], label + ' table_policy')
    if 'export_gap' in fields:
        if fields['export_gap'] is not True:
            raise InvalidContract(f'{label} export_gap must be true')
        if effect not in EXPORT_GAP_EFFECTS:
            raise InvalidContract(f'{label} effect {effect!r} takes no export_gap')
    return Contract(declaration, _string(fields['target'], label + ' target'),
                    None if signatures is None else frozenset(signatures), effect, _string(fields['reason'], label + ' reason'),
                    capability, caller_set, call, shape, policy, 'export_gap' in fields)


def _count(value: object, label: str, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise InvalidContract(f'{label} must be an integer of at least {minimum}')
    return value


def _table_policy(value: object, label: str) -> TablePolicy:
    fields = _fields(value, label, {'initial_buckets', 'load', 'growth_factor'})
    load = fields['load']
    if type(load) is not list or len(load) != 2:
        raise InvalidContract(f'{label} load must be [numerator, denominator]')
    numerator, denominator = _count(load[0], label + ' load numerator', 1), _count(load[1], label + ' load denominator', 1)
    if numerator >= denominator:
        raise InvalidContract(f'{label} load must leave a bucket empty')
    initial = _count(fields['initial_buckets'], label + ' initial_buckets', denominator)
    return TablePolicy(initial, (numerator, denominator), _count(fields['growth_factor'], label + ' growth_factor', 2))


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


def _interface(value: object, label: str) -> Interface:
    fields = _fields(value, label, {'declaration', 'target', 'handle', 'fields', 'implementations', 'reason'})
    declaration = _declaration(fields['declaration'], label + ' declaration', file_pinned=True)
    entries = fields['fields']
    if type(entries) is not list or len(entries) != len(INTERFACE_EFFECTS):
        raise InvalidContract(f'{label} fields must list {len(INTERFACE_EFFECTS)} function pointer fields')
    members = []
    for index, entry in enumerate(entries):
        member = _fields(entry, f'{label} field {index}', {'name', 'signature', 'effect'})
        signature = _string(member['signature'], f'{label} field {index} signature')
        if signature_parameters(signature) is None or signature_result(signature) is None:
            raise InvalidContract(f'{label} field {index} signature {signature!r} is not a function signature')
        effect = _choice(member['effect'], f'{label} field {index} effect', frozenset(INTERFACE_EFFECTS))
        if effect != INTERFACE_EFFECTS[index]:
            raise InvalidContract(f'{label} field {index} must have effect {INTERFACE_EFFECTS[index]!r}')
        members.append(InterfaceField(index, _string(member['name'], f'{label} field {index} name'), '*const ' + signature, effect))
    implementations = fields['implementations']
    if type(implementations) is not list or not implementations:
        raise InvalidContract(f'{label} implementations must be a non-empty list')
    declared = []
    for index, entry in enumerate(implementations):
        item = _fields(entry, f'{label} implementation {index}', {'declaration', 'target', 'context', 'reason'})
        pinned = _declaration(item['declaration'], f'{label} implementation {index} declaration', file_pinned=True)
        if (pinned.source, pinned.qualified_name) == (declaration.source, declaration.qualified_name):
            raise InvalidContract(f'{label} implementation {index} names the interface itself')
        declared.append(Implementation(pinned, _string(item['target'], f'{label} implementation {index} target'),
                                       _choice(item['context'], f'{label} implementation {index} context', frozenset(IMPLEMENTATION_CONTEXTS)),
                                       _string(item['reason'], f'{label} implementation {index} reason')))
    if len({(item.declaration, item.target) for item in declared}) != len(declared):
        raise InvalidContract(f'{label} declares an implementation twice')
    return Interface(declaration, _string(fields['target'], label + ' target'), _string(fields['handle'], label + ' handle'),
                     tuple(members), tuple(declared), _string(fields['reason'], label + ' reason'))


def _span_anchor(value: object, label: str) -> SpanAnchor:
    fields = _fields(value, label, {'source', 'source_sha256', 'target', 'reason'})
    source = _string(fields['source'], label + ' source')
    if not re.fullmatch(r'(?:root|std|dep(?:/[A-Za-z0-9_-]+)+):[^:]+', source):
        raise InvalidContract(f'{label} source must name a module file')
    return SpanAnchor(source, _digest(fields['source_sha256'], label + ' source_sha256'),
                      _string(fields['target'], label + ' target'), _string(fields['reason'], label + ' reason'))


def contract_files(directory: Path = CONTRACT_DIRECTORY) -> list[Path]:
    return sorted(directory.glob('*.json'))


def contract_documents(directory: Path) -> list[tuple[str, str, list[object]]]:
    documents = []
    for path in contract_files(directory):
        try:
            document = json.loads(path.read_bytes(), object_pairs_hook=_unique_object)
        except json.JSONDecodeError as exc:
            raise InvalidContract(f'{path.name}: {exc}') from exc
        fields = _fields(document, path.name, set(), {'contracts', 'name_contracts', 'interfaces', 'span_anchors'})
        if len(fields) != 1:
            raise InvalidContract(f'{path.name} must hold exactly one of contracts, name_contracts, interfaces or span_anchors')
        (kind, entries), = fields.items()
        if type(entries) is not list or not entries:
            raise InvalidContract(f'{path.name} {kind} must be a non-empty list')
        documents.append((path.name, kind, entries))
    return documents


def load_span_anchors(directory: Path = CONTRACT_DIRECTORY) -> tuple[SpanAnchor, ...]:
    anchors = [_span_anchor(entry, f'{name} {kind}[{index}]')
               for name, kind, entries in contract_documents(directory) if kind == 'span_anchors'
               for index, entry in enumerate(entries)]
    if len({(anchor.source, anchor.target) for anchor in anchors}) != len(anchors):
        raise InvalidContract('two span anchors name the same file')
    return tuple(anchors)


def load_contracts(directory: Path = CONTRACT_DIRECTORY) -> tuple[tuple[Contract, ...], tuple[NameContract, ...], tuple[Interface, ...]]:
    contracts: list[Contract] = []
    names: list[NameContract] = []
    interfaces: list[Interface] = []
    for name, kind, entries in contract_documents(directory):
        if kind == 'span_anchors':
            continue
        for index, entry in enumerate(entries):
            label = f'{name} {kind}[{index}]'
            if kind == 'contracts':
                contracts.append(_contract(entry, label))
            elif kind == 'interfaces':
                interfaces.append(_interface(entry, label))
            else:
                names.append(_name_contract(entry, label))
    patterns = [contract.pattern for contract in names]
    if len(set(patterns)) != len(patterns):
        raise InvalidContract('two name contracts share a pattern')
    bindings = set()
    for contract in contracts:
        for signature in contract.signatures or (None,):
            key = (contract.declaration, contract.target, signature)
            if key in bindings:
                raise InvalidContract(f'two contracts bind {contract.declaration.qualified_name} {signature}')
            bindings.add(key)
    generic = {(contract.declaration, contract.target) for contract in contracts if contract.signatures is None}
    for declaration, target, signature in bindings:
        if signature is not None and (declaration, target) in generic:
            raise InvalidContract(f'two contracts bind {declaration.qualified_name} {signature}')
    declarations = [(interface.declaration.source, interface.declaration.qualified_name, interface.target) for interface in interfaces]
    if len(set(declarations)) != len(declarations):
        raise InvalidContract('two interfaces bind the same declaration')
    return tuple(contracts), tuple(names), tuple(interfaces)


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


SHAPES: dict[str, Callable[[Contract, Function, str, dict[str, list[Function]]], bool]] = {
    'pointer-barrier': pointer_barrier,
}


class ContractSet:
    def __init__(self, contracts: tuple[Contract, ...], names: tuple[NameContract, ...], interfaces: tuple[Interface, ...],
                 span_anchors: tuple[SpanAnchor, ...] = ()):
        self.names = names
        self.interfaces = interfaces
        self.span_anchors = span_anchors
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
                    and contract.binds_signature(binding.signature)
                    and (contract.capability is None or contract.capability in capabilities)
                    and (not contract.callers or caller is not None and any(declaration.binds(caller) for declaration in contract.callers))
                    and (contract.call is None or call == contract.call)
                    and (contract.shape is None or SHAPES[contract.shape](contract, function, result_type, functions))
                    and (not contract.export_gap or self.omits_operand(function, functions))):
                return BoundContract(function.declaration, contract.effect, contract.reason, contract.table_policy)
        return None

    def omits_operand(self, function: Function, functions: dict[str, list[Function]]) -> bool:
        """Whether the export omits an operand in the body of `function` or of an instance it reaches through direct
        calls the checker interprets; a call that binds a contract ends the search, because its body is never read."""
        seen = {function.name}
        pending = [function]
        while pending:
            caller = pending.pop()
            nodes = list(caller.body)
            while nodes:
                node = nodes.pop()
                nodes.extend(child for arm in node.arms for child in arm)
                operands = list(node.operands or ())
                while operands:
                    operand = operands.pop()
                    if operand.kind == 'unsupported':
                        return True
                    if isinstance(operand.value, tuple):
                        operands.extend(item for item in operand.value if isinstance(item, Operand))
                    elif operand.kind == 'function' and isinstance(operand.value, str) and operand.value not in seen:
                        seen.add(operand.value)
                        callee = functions.get(operand.value, ())[:1]
                        site = CallSite(node.tag, node.origin) if node.origin is not None else None
                        if callee and self.bind(callee[0], node.result_type, functions, frozenset(), caller=caller, call=site) is None:
                            pending.extend(callee)
        return False

    def bind_interface(self, table_pointer_type: str | None, index: int, pointer_type: str | None,
                       source_digests: dict[str, frozenset[str]], target: str | None) -> tuple[Interface, InterfaceField] | None:
        for interface in self.interfaces:
            field = interface.field(table_pointer_type, index, pointer_type,
                                    source_digests.get(interface.declaration.source, frozenset()), target)
            if field is not None:
                return interface, field
        return None

    def bind_name(self, name: str, capabilities: frozenset[str]) -> tuple[str, str, str] | None:
        for contract in self.names:
            if (contract.capability is None or contract.capability in capabilities) and re.fullmatch(contract.pattern, name):
                return contract.pattern, contract.effect, contract.reason
        return None


DECLARED = ContractSet(*load_contracts(), span_anchors=load_span_anchors())
