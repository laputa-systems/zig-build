import dataclasses
import re
import unittest

from checker import AllocatorHandle, CallbackAllocatorHandle, Checker, CorpusCapability, State, Token, Value, aggregate, allocation_provider, clone_state, merge_states, rename_state, state_signature, structured_contract
from contracts import DEBUG_ALLOCATOR_RECEIVER, DEBUG_ALLOCATOR_SOURCE
from declared_contracts import load_contracts, runtime_signature_parameters
from parser import DefinitionBinding, Function, FunctionPointer, FunctionTable, Instruction, IntegerCast, Operand, SourceLocation


ALLOCATOR = '25099a1aaed1fe80b811e1eaedf8c3e2059a3fe7b6c29db868a68da3085b7997'
ARRAY_LIST = '28680fc88fffc34d890244196532193b7e66f909ed05e4d9f02d889ad60c29ef'
DECLARED_CONTRACTS, _, (DECLARED_INTERFACE,) = load_contracts()
FREE_FIELD = '*const fn (*anyopaque, []u8, mem.Alignment, usize) void'


def bound(function: Function, qualified_name: str, signature: str) -> Function:
    contract, = (contract for contract in DECLARED_CONTRACTS
                 if contract.declaration.qualified_name == qualified_name and contract.binds_signature(signature))
    binding = DefinitionBinding(qualified_name, signature, contract.declaration.declaration_sha256)
    body = function.body
    if not any(node.tag == 'arg' for node in body):
        body = [*(Instruction(str(index), 'arg', '', [], operands=(), result_type=parameter)
                  for index, parameter in enumerate(runtime_signature_parameters(signature))), *body]
    return dataclasses.replace(function, _body=body, binding=binding, target=contract.target,
                               source_digest=contract.declaration.source_sha256 or function.source_digest)


def bound_caller(function: Function, qualified_name: str, signature: str) -> Function:
    declaration, = {caller for contract in DECLARED_CONTRACTS for caller in contract.callers
                    if caller.qualified_name == qualified_name}
    return dataclasses.replace(function, binding=DefinitionBinding(qualified_name, signature, declaration.declaration_sha256),
                               source_digest=declaration.source_sha256)


def identity_changes(function: Function) -> dict[str, Function]:
    binding = function.binding
    signature = binding.signature.replace('fn (', 'fn (u32' if binding.signature.startswith('fn ()') else 'fn (u32, ', 1)
    extra = Instruction(str(len(function.body)), 'arg', '', [], operands=(), result_type='u8')
    return {
        'declaration_sha256': dataclasses.replace(function, binding=dataclasses.replace(binding, declaration_sha256='f' * 64)),
        'source_digest': dataclasses.replace(function, source_digest='f' * 64),
        'module': dataclasses.replace(function, declaration='root:' + function.declaration.split(':', 1)[1]),
        'signature': dataclasses.replace(function, binding=dataclasses.replace(binding, signature=signature)),
        'parameters': dataclasses.replace(function, _body=[extra, *function.body]),
        'target': dataclasses.replace(function, target='aarch64-macos.15.0...15.0-none'),
    }


def debug_provider_functions(identity: str, digest: str = DEBUG_ALLOCATOR_SOURCE) -> dict[str, list[Function]]:
    source = SourceLocation('heap/debug_allocator.zig', 1, 1)
    def node(index: int, tag: str, result: str | None, *operands: Operand) -> Instruction:
        return Instruction(str(index), tag, '', [], operands=operands, result_type=result, source=source)
    def ref(index: int) -> Operand:
        return Operand('ref', str(index))
    functions = {}
    pointers = []
    for index, (method, offset, parameters, result) in enumerate((
            ('alloc', 31987, 'usize, mem.Alignment, usize', '?[*]u8'),
            ('resize', 37078, '[]u8, mem.Alignment, usize, usize', 'bool'),
            ('remap', 37916, '[]u8, mem.Alignment, usize, usize', '?[*]u8'),
            ('free', 38772, '[]u8, mem.Alignment, usize', 'void'))):
        target = str(index + 1) * 64
        signature = f'fn (*anyopaque, {parameters}) {result}'
        binding = DefinitionBinding(DEBUG_ALLOCATOR_RECEIVER[1:] + '.' + method, signature, target)
        functions[target] = [Function(target, [], [node(0, 'unparsed', None)], f'std:heap/debug_allocator.zig::@{offset}',
                                      'heap/debug_allocator.zig', digest, binding=binding)]
        pointers.append(FunctionPointer(target, '*const ' + signature))
    table_type = '*const mem.Allocator.VTable'
    table = Operand('function_table', FunctionTable(table_type, tuple(pointers)), table_type)
    body = [node(0, 'arg', DEBUG_ALLOCATOR_RECEIVER), node(1, 'ret_ptr', '*mem.Allocator'),
            node(2, 'struct_field_ptr_index_0', '**anyopaque', ref(1)),
            node(3, 'ptr_cast', '*anyopaque', ref(0)), node(4, 'store_safe', 'void', ref(2), ref(3)),
            node(5, 'struct_field_ptr_index_1', '*' + table_type, ref(1)),
            node(6, 'store_safe', 'void', ref(5), table), node(7, 'ret_load', 'noreturn', ref(1))]
    implementation = DECLARED_INTERFACE.implementations[0]
    binding = DefinitionBinding(implementation.declaration.qualified_name, f'fn ({DEBUG_ALLOCATOR_RECEIVER}) mem.Allocator',
                                implementation.declaration.declaration_sha256)
    functions[identity] = [Function(identity, [], body, 'std:heap/debug_allocator.zig::@14227',
                                    'heap/debug_allocator.zig', digest, binding=binding, target=implementation.target)]
    return functions


def debug_allocator_handle(identity: str = 'f' * 64) -> Value:
    context = Value(frozenset({Token('stack:gpa', (), (1, 1))}))
    checker = Checker(debug_provider_functions(identity), [], lambda _: '',
                      corpus=CorpusCapability('test', reviewed_fixtures=True))
    checker.active = ['root']
    node = Instruction('1', 'call', '', [], operands=(Operand('function', identity),), result_type='mem.Allocator')
    state = State(kind={'stack:gpa': 'stack'})
    return checker.call(state, node, [context], identity, 'root')[0][1]


def omitted_operand(arguments: list[Instruction]) -> list[Instruction]:
    """A body whose overflow builtin lost its operands, as `mem.Allocator.alloc` reaches `math.mul` in exports
    before version 18; the `allocate-slice` contract binds only such a body."""
    return [*arguments, Instruction(str(len(arguments)), 'mul_with_overflow', '', [], operands=(Operand('unsupported', 'instruction'),),
                                    result_type='struct { usize, u1 }')]


def free_functions(identity: str, parameter: str, size: int = 1, alignment: int = 1) -> dict[str, list[Function]]:
    def at(file: str):
        source = SourceLocation(file, 1, 1)
        def node(index: int, tag: str, result: str | None, *operands: Operand, arms=(), **fields) -> Instruction:
            return Instruction(str(index), tag, '', [list(arm) for arm in arms], operands=operands, result_type=result,
                               source=source, **fields)
        return node
    ref = lambda index: Operand('ref', str(index))
    usize = lambda number: Operand('constant', number, 'usize')
    void = Operand('constant', None, 'void')
    absorbed = re.sub(r'^\[:[^\]]+\]', '[]', parameter)
    absorb_id, units_id = identity + ':absorb', identity + ':units'
    n = at('mem.zig')
    absorb = [n(0, 'arg', parameter), n(1, 'alloc', '*' + parameter), n(2, 'store_safe', 'void', ref(1), ref(0)),
              n(3, 'ptr_cast', '*const ' + parameter, ref(1))]
    if absorbed == parameter:
        absorb.append(n(6, 'ret_safe', 'noreturn', ref(0)))
    else:
        many = '[*' + parameter[1:]
        absorb += [n(6, 'ptr_slice_ptr_ptr', '*const ' + many, ref(3)), n(7, 'ptr_slice_len_ptr', '*const usize', ref(3)),
                   n(8, 'load', 'usize', ref(7)), n(9, 'add_safe', 'usize', ref(8), usize(1)), n(10, 'load', many, ref(6)),
                   n(11, 'ptr_add', many, ref(10), usize(0)), n(12, 'sub', 'usize', ref(9), usize(0)),
                   n(13, 'slice', absorbed, ref(11), ref(12)), n(14, 'ret_safe', 'noreturn', ref(13))]
    units = [n(0, 'arg', 'usize'), n(1, 'ctz', 'u7', ref(0)), n(2, 'int_cast_safe', 'u6', ref(1)),
             n(3, 'bit_cast_safe', 'mem.Alignment', ref(2), integer_cast=IntegerCast(6, False)), n(4, 'ret_safe', 'noreturn', ref(3))]
    n = at('mem/Allocator.zig')
    body = [n(0, 'arg', 'mem.Allocator'), n(1, 'arg', parameter), n(2, 'alloc', '*mem.Allocator'),
            n(3, 'store_safe', 'void', ref(2), ref(0)), n(4, 'ptr_cast', '*const mem.Allocator', ref(2)),
            n(10, 'call', absorbed, Operand('function', absorb_id), ref(1))]
    if size == 1:
        body.append(n(11, 'ptr_cast', '[]u8', ref(10)))
        bytes_ = 11
    else:
        body += [n(11, 'slice_ptr', '[*]' + absorbed[2:], ref(10)), n(12, 'slice_len', 'usize', ref(10)),
                 n(13, 'mul', 'usize', ref(12), usize(size)), n(14, 'ptr_cast', '[*]u8', ref(11)), n(15, 'slice', '[]u8', ref(14), ref(13))]
        bytes_ = 15
    body += [n(50, 'alloc', '*[]u8'), n(51, 'store_safe', 'void', ref(50), ref(bytes_)), n(52, 'ptr_cast', '*const []u8', ref(50)),
             n(53, 'block', 'void', arms=[[
                 n(54, 'ptr_slice_len_ptr', '*const usize', ref(52)), n(55, 'load', 'usize', ref(54)),
                 n(56, 'bit_cast', 'u64', ref(55), integer_cast=IntegerCast(64, False)),
                 n(57, 'cmp_eq', 'bool', ref(56), Operand('constant', 0, 'u64')),
                 n(60, 'cond_br', 'noreturn', ref(57), arms=[[n(58, 'ret_safe', 'noreturn', void)], [n(59, 'br', 'noreturn', ref(53), void)]])]]),
             n(61, 'slice_len', 'usize', ref(bytes_)), n(62, 'memset_safe', 'void', ref(bytes_), Operand('undefined', None, 'u8')),
             n(63, 'load', 'mem.Allocator', ref(4)),
             n(64, 'call', 'mem.Alignment', Operand('function', units_id), usize(alignment)), n(65, 'ret_addr', 'usize'),
             n(66, 'alloc', '*mem.Allocator'), n(67, 'store_safe', 'void', ref(66), ref(63)),
             n(68, 'ptr_cast', '*const mem.Allocator', ref(66)),
             n(69, 'struct_field_ptr_index_1', '*const *const mem.Allocator.VTable', ref(68)),
             n(70, 'load', '*const mem.Allocator.VTable', ref(69)),
             n(71, 'struct_field_ptr_index_3', '*const ' + FREE_FIELD, ref(70)), n(72, 'load', FREE_FIELD, ref(71)),
             n(73, 'struct_field_ptr_index_0', '*const *anyopaque', ref(68)), n(74, 'load', '*anyopaque', ref(73)),
             n(75, 'call', 'void', ref(72), ref(74), ref(bytes_), ref(64), ref(65)), n(76, 'ret_safe', 'noreturn', void)]
    target = DECLARED_INTERFACE.target
    return {identity: [Function(identity, [], body, 'std:mem/Allocator.zig::@17875', 'mem/Allocator.zig', ALLOCATOR, target=target)],
            absorb_id: [Function(absorb_id, [], absorb, 'std:mem.zig::@179427', 'mem.zig', target=target)],
            units_id: [Function(units_id, [], units, 'std:mem.zig::@1077', 'mem.zig', target=target)]}


class ContainerBindingsTests(unittest.TestCase):
    def test_slice_descriptor_length_load_tracks_initialization_and_mutation(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'stack:slice': 'stack', 'heap:data': 'heap'})
        slot = Value(frozenset({Token('stack:slice', (), (1, 1))}))
        payload = frozenset({Token('heap:data', (), (2, 1))})
        state.env['0'] = slot
        source = SourceLocation('slice.zig', 1, 1)
        projection = Instruction('1', 'ptr_slice_len_ptr', '', [], operands=(Operand('ref', '0'),),
                                 result_type='*const usize', source=source)
        load = Instruction('2', 'load', '', [], operands=(Operand('ref', '1'),),
                           result_type='usize', source=source)
        checker.instruction(state, projection, 'root', 1)
        for descriptor, expected in ((Value(payload, length=4), 4), (Value(length='zero'), 0),
                                     (Value(payload), None), (Value(payload, length=4, poison=True), None),
                                     (Value(payload, length=4, initialization='partial'), None)):
            with self.subTest(descriptor=descriptor):
                checker.memory_store(state, slot, descriptor)
                checker.instruction(state, load, 'root', 1)
                self.assertEqual(state.env['2'].constant, expected)
                if descriptor.poison or descriptor.initialization == 'partial':
                    self.assertTrue(state.env['2'].poison)
        checker.memory_store(state, slot, Value(payload, length=4))
        checker.memory_store(state, state.env['1'], Value(constant=2))
        self.assertEqual(checker.memory_load(state, slot).length, 'unknown')
        checker.instruction(state, load, 'root', 1)
        self.assertTrue(state.env['2'].poison)

    def test_empty_mutable_slice_has_length_but_no_address(self):
        checker = Checker({}, [], lambda _: '')
        literal = Operand('empty_mutable_slice', None, '[]u8')
        state = State()
        value = checker.value(state, literal)
        self.assertEqual(value.length, 'zero')
        self.assertFalse(value.tokens)
        self.assertFalse(value.poison)
        wide = checker.value(state, Operand('empty_mutable_slice', None, '[]u32'))
        self.assertEqual(wide.length, 'zero')
        self.assertFalse(wide.tokens)
        node = Instruction('0', 'slice_len', '', [], operands=(literal,), result_type='usize')
        checker.instruction(state, node, 'root', 1)
        self.assertEqual(state.env['0'].constant, 0)
        self.assertFalse(checker.unproven)
        for tag, operands in (
            ('slice_ptr', (literal,)),
            ('slice_elem_ptr', (Operand('type', '*u8'), literal, Operand('constant', 0, 'usize'))),
            ('slice_elem_val', (literal, Operand('constant', 0, 'usize'))),
        ):
            with self.subTest(tag=tag):
                checker.unproven.clear()
                checker.instruction(state, Instruction('1', tag, '', [], operands=operands, result_type='*u8'), 'root', 1)
                self.assertIn('unknown-provenance', checker.unproven)
                self.assertTrue(state.env['1'].poison)
        checker.unproven.clear()
        state.kind['stack:slice'] = 'stack'
        state.env['2'] = Value(frozenset({Token('stack:slice', (), (1, 1))}))
        checker.memory_store(state, state.env['2'], value)
        pointer = Instruction('3', 'ptr_slice_ptr_ptr', '', [],
                              operands=(Operand('type', '*[*]u8'), Operand('ref', '2')), result_type='*[*]u8')
        checker.instruction(state, pointer, 'root', 1)
        load = Instruction('4', 'load', '', [], operands=(Operand('type', '[*]u8'), Operand('ref', '3')), result_type='[*]u8')
        checker.instruction(state, load, 'root', 1)
        self.assertTrue(state.env['4'].poison)
        checker.use(state, state.env['4'])
        self.assertIn('unknown-provenance', checker.unproven)

    def test_byte_list_capacity_and_unknown_remap(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'})
        receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
        allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
        key = frozenset({('stack:list', ())})
        for count in range(1, 130):
            checker.byte_list_effect(state, 'list-byte-append', [receiver, allocator, Value(constant=7)])
            self.assertEqual(state.lists[key], (count, 129))
            self.assertFalse(checker.unproven)
        checker.byte_list_effect(state, 'list-byte-append', [receiver, allocator, Value(constant=8)])
        self.assertIn('list-remap', checker.unproven)
        self.assertFalse(state.status)

        checker.unproven.clear()
        unknown = State(kind={'stack:list': 'stack'})
        checker.byte_list_effect(unknown, 'list-byte-append', [receiver, allocator, Value(constant=7)])
        self.assertIn('list-state', checker.unproven)
        self.assertFalse(unknown.lists)

        checker.unproven.clear()
        preinitialized = State(kind={'stack:list': 'stack'})
        checker.memory_store(preinitialized, receiver, aggregate((Value(length=1), Value(constant=8), Value())))
        checker.byte_list_effect(preinitialized, 'list-byte-append', [receiver, allocator, Value(constant=7)])
        self.assertIn('list-state', checker.unproven)
        self.assertFalse(preinitialized.lists)

    def test_debug_allocator_growth_moves_only_on_success(self):
        debug_id, append_id = 'c' * 64, 'd' * 64
        def function(identity, declaration, digest, types):
            args = [Instruction(str(i), 'arg', '', [], result_type=ty) for i, ty in enumerate(types)]
            return Function(identity, [], args, declaration=declaration, source_digest=digest)
        functions = {
            **debug_provider_functions(debug_id),
            append_id: [bound(function(append_id, 'std:array_list.zig::@47740', ARRAY_LIST,
                                       ('*array_list.Aligned(u8,null)', 'mem.Allocator', 'u8')),
                              'array_list.Aligned(u8,null).append',
                              'fn (*array_list.Aligned(u8,null), mem.Allocator, u8) error{OutOfMemory}!void')],
        }
        checker = Checker(functions, [], lambda _: '', corpus=CorpusCapability('test', reviewed_fixtures=True))
        checker.active = ['root']
        state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'}, reviewed_backings={'stack:allocator'})
        receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
        debug = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        handle_call = Instruction('1', 'call', '', [], operands=(Operand('function', debug_id),), result_type='mem.Allocator')
        allocator = checker.call(state, handle_call, [debug], debug_id, 'root')[0][1]
        self.assertEqual(allocator.constant, CallbackAllocatorHandle(debug_id, 'debug-allocator', callbacks=allocator.fields[1].constant.fields))
        checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
        for _ in range(128):
            checker.byte_list_effect(state, 'list-byte-append', [receiver, allocator, Value(constant=7)])
        key = frozenset({('stack:list', ())})
        old = state.list_storage[key]
        append = Instruction('2', 'call', '', [], operands=(Operand('function', append_id),), result_type='error{OutOfMemory}!void')
        outcomes = checker.call(state, append, [receiver, allocator, Value(constant=7)], append_id, 'root')
        self.assertEqual(len(outcomes), 1)
        state, result = outcomes[0]
        self.assertEqual(result.exit_kind, 'success')
        self.assertEqual(state.lists[key], (129, 129))
        self.assertEqual(state.list_storage[key], old)
        self.assertEqual({region for region, kind in state.kind.items() if kind == 'heap'}, {old})
        self.assertNotIn(old, state.status)
        old_cells = {path: value for (region, path), value in state.memory.items() if region == old}
        before = state_signature(state)
        state.loc = (5, 3)
        outcomes = checker.call(state, append, [receiver, allocator, Value(constant=7)], append_id, 'root')
        self.assertEqual(len(outcomes), 2)
        success, failure = outcomes
        grown, result = success
        failed, error = failure
        self.assertEqual(result.exit_kind, 'success')
        self.assertEqual(error.exit_kind, 'error')
        self.assertEqual(state_signature(failed), before)
        self.assertNotIn(old, failed.status)
        self.assertEqual(failed.lists[key], (129, 129))
        new = grown.list_storage[key]
        self.assertNotEqual(new, old)
        self.assertEqual(grown.status[old], (5, 3))
        self.assertNotIn(new, grown.status)
        self.assertEqual(grown.lists[key], (130, 323))
        self.assertEqual(grown.allocation_lengths[new], 323)
        for path, value in old_cells.items():
            self.assertEqual(grown.memory[(new, path)], value)
        self.assertFalse(checker.unproven)
        checker.use(grown, Value(frozenset({Token(old, (), (2, 3))})))
        self.assertIn(('R1', (2, 3), (5, 3), (5, 3)), checker.violations)

    def test_debug_allocator_small_size_class_transitions(self):
        append_id = 'f' * 64
        args = [Instruction(str(i), 'arg', '', [], result_type=ty) for i, ty in enumerate(
            ('*array_list.Aligned(u8,null)', 'mem.Allocator', 'u8'))]
        function = bound(Function(append_id, [], args, declaration='std:array_list.zig::@47740', source_digest=ARRAY_LIST),
                         'array_list.Aligned(u8,null).append',
                         'fn (*array_list.Aligned(u8,null), mem.Allocator, u8) error{OutOfMemory}!void')
        append = Instruction('2', 'call', '', [], operands=(Operand('function', append_id),), result_type='error{OutOfMemory}!void')
        for capacity, new_capacity, moves in ((323, 614, True), (1050, 1704, False)):
            with self.subTest(capacity=capacity):
                checker = Checker({append_id: [function]}, [], lambda _: '', corpus=CorpusCapability('test', reviewed_fixtures=True))
                checker.active = ['root']
                state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'})
                receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
                allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}), constant=AllocatorHandle('std:heap/debug_allocator.zig::@14227', 'debug-allocator'))
                checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
                checker.byte_list_effect(state, 'list-byte-append', [receiver, allocator, Value(constant=7)])
                key = frozenset({('stack:list', ())})
                old = state.list_storage[key]
                pointer = Value(frozenset({Token('stack:list', (('field', 0),), (1, 1))}))
                capacity_pointer = Value(frozenset({Token('stack:list', (('field', 1),), (1, 1))}))
                checker.memory_store(state, pointer, Value(frozenset({Token(old, (), (1, 1))}), length=capacity))
                checker.memory_store(state, capacity_pointer, Value(constant=capacity))
                state.lists[key] = (capacity, capacity)
                state.allocation_lengths[old] = capacity
                before = state_signature(state)
                state.loc = (5, 3)
                outcomes = checker.call(state, append, [receiver, allocator, Value(constant=7)], append_id, 'root')
                self.assertEqual(len(outcomes), 2 if moves else 1)
                grown, result = outcomes[0]
                self.assertEqual(result.exit_kind, 'success')
                current = grown.list_storage[key]
                self.assertEqual(grown.lists[key], (capacity + 1, new_capacity))
                self.assertEqual(grown.allocation_lengths[current], new_capacity)
                self.assertEqual(current != old, moves)
                alias = Value(frozenset({Token(old, (('elem', 0),), (2, 1))}))
                checker.use(grown, alias)
                if moves:
                    self.assertEqual(grown.status[old], (5, 3))
                    self.assertIn(('R1', (2, 1), (5, 3), (5, 3)), checker.violations)
                    failed, error = outcomes[1]
                    self.assertEqual(error.exit_kind, 'error')
                    self.assertEqual(state_signature(failed), before)
                    self.assertNotIn(old, failed.status)
                else:
                    self.assertNotIn(old, grown.status)
                    self.assertFalse(checker.violations)
                self.assertFalse(checker.unproven)

    def test_debug_allocator_growth_requires_small_owned_storage(self):
        for mutation in ('large', 'other-allocation', 'dead-allocator'):
            with self.subTest(mutation=mutation):
                checker = Checker({}, [], lambda _: '')
                state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'})
                receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
                plain = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
                debug = Value(plain.tokens, constant=AllocatorHandle('std:heap/debug_allocator.zig::@14227', 'debug-allocator'))
                checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
                checker.byte_list_effect(state, 'list-byte-append', [receiver, plain if mutation == 'other-allocation' else debug, Value(constant=7)])
                key = frozenset({('stack:list', ())})
                old = state.list_storage[key]
                capacity = 22097 if mutation == 'large' else 129
                pointer = Value(frozenset({Token('stack:list', (('field', 0),), (1, 1))}))
                capacity_pointer = Value(frozenset({Token('stack:list', (('field', 1),), (1, 1))}))
                checker.memory_store(state, pointer, Value(frozenset({Token(old, (), (1, 1))}), length=capacity))
                checker.memory_store(state, capacity_pointer, Value(constant=capacity))
                state.lists[key] = (capacity, capacity)
                state.allocation_lengths[old] = capacity
                if mutation == 'dead-allocator':
                    state.status['stack:allocator'] = (3, 1)
                checker.byte_list_effect(state, 'list-byte-append', [receiver, debug, Value(constant=7)])
                self.assertIn('list-remap', checker.unproven)
                self.assertNotIn(old, state.status)
                self.assertEqual(state.list_storage[key], old)

    def test_debug_allocator_provenance_requires_reviewed_live_receiver(self):
        identity = 'e' * 64
        def call(digest: str, state: State, receiver: Value) -> Value:
            checker = Checker(debug_provider_functions(identity, digest), [], lambda _: '', corpus=CorpusCapability('test', reviewed_fixtures=True))
            checker.active = ['root']
            node = Instruction('1', 'call', '', [], operands=(Operand('function', identity),), result_type='mem.Allocator')
            return checker.call(state, node, [receiver], identity, 'root')[0][1]
        pointer = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        for state in (State(kind={'stack:allocator': 'stack'}, status={'stack:allocator': (2, 1)}),
                      State(kind={'stack:allocator': 'param'})):
            self.assertEqual(call(DEBUG_ALLOCATOR_SOURCE, state, pointer).constant.marker, '')
        interior = Value(frozenset({Token('stack:allocator', (('field', 0),), (1, 1))}))
        self.assertEqual(call(DEBUG_ALLOCATOR_SOURCE, State(kind={'stack:allocator': 'stack'}), interior).constant.marker, '')

    def test_debug_provider_requires_the_returned_context_and_reviewed_callbacks(self):
        identity = 'e' * 64
        receiver = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        for change in ('none', 'context', 'swapped', 'unreviewed'):
            with self.subTest(change=change):
                functions = debug_provider_functions(identity)
                body = functions[identity][0].body
                if change == 'context':
                    body[4].operands = (Operand('ref', '2'), Operand('undefined', None, '*anyopaque'))
                if change == 'swapped':
                    dest, operand = body[6].operands
                    table = operand.value
                    swapped = FunctionTable(table.pointer_type, tuple(reversed(table.fields)))
                    body[6].operands = (dest, Operand('function_table', swapped, table.pointer_type))
                if change == 'unreviewed':
                    functions['1' * 64][0].source_digest = '0' * 64
                checker = Checker(functions, [], lambda _: '')
                checker.active = ['root']
                node = Instruction('1', 'call', '', [], operands=(Operand('function', identity),), result_type='mem.Allocator')
                state = State(kind={'stack:allocator': 'stack'})
                _, handle = checker.call(state, node, [receiver], identity, 'root')[0]
                if change == 'none':
                    self.assertEqual(allocation_provider(handle).constructor, identity)
                    self.assertIsNone(allocation_provider(dataclasses.replace(handle, fields=())))
                    context, table = handle.fields
                    changed = FunctionTable(table.constant.pointer_type, tuple(reversed(table.constant.fields)))
                    self.assertIsNone(allocation_provider(dataclasses.replace(handle, fields=(context, Value(constant=changed)))))
                else:
                    self.assertIsNone(allocation_provider(handle))
                self.assertEqual(len(handle.fields), 2)
                self.assertIn(identity, checker.interpreted_instances)
                self.assertNotIn(identity, checker.contract_instances)

    def test_byte_list_deinit_body_frees_the_allocated_slice(self):
        # Shapes copied from the version 17 export of std.ArrayList(u8).deinit, allocatedSlice,
        # debug.SafetyLock.assertUnlocked and debug.assert (std 0.17.1 array_list.zig:690-694, 1512-1514).
        list_type, deinit_id, slice_id, unlocked_id, assert_id, free_id = (
            'array_list.Aligned(u8,null)', '1a' * 32, '2a' * 32, '3a' * 32, '4a' * 32, '5a' * 32)

        def at(line: int):
            def node(index: int, tag: str, result: str | None, *operands: Operand, arms=()) -> Instruction:
                return Instruction(str(index), tag, '', [list(arm) for arm in arms], operands=operands, result_type=result,
                                   source=SourceLocation('std:array_list.zig', line, 1))
            return node
        ref = lambda index: Operand('ref', str(index))
        call = lambda identity: Operand('function', identity)
        void = Operand('constant', None, 'void')
        n = at(691)
        deinit = [n(0, 'arg', '*' + list_type), n(1, 'arg', 'mem.Allocator'), n(2, 'alloc', '**' + list_type),
                  n(3, 'store_safe', 'void', ref(2), ref(0)), n(4, 'ptr_cast', '*const *' + list_type, ref(2)),
                  n(5, 'alloc', '*mem.Allocator'), n(6, 'store_safe', 'void', ref(5), ref(1)),
                  n(7, 'ptr_cast', '*const mem.Allocator', ref(5)), n(8, 'load', '*' + list_type, ref(4)),
                  n(9, 'struct_field_ptr_index_2', '*debug.SafetyLock', ref(8)), n(10, 'load', 'debug.SafetyLock', ref(9)),
                  n(11, 'call', 'void', call(unlocked_id), ref(10))]
        n = at(692)
        deinit += [n(12, 'load', 'mem.Allocator', ref(7)), n(14, 'load', '*' + list_type, ref(4)),
                   n(15, 'load', list_type, ref(14)), n(16, 'call', '[]u8', call(slice_id), ref(15)),
                   n(18, 'call', 'void', call(free_id), ref(12), ref(16))]
        n = at(693)
        deinit += [n(19, 'store_safe', 'void', ref(0), Operand('undefined', None, list_type)), n(20, 'ret_safe', 'noreturn', void)]
        n = at(1513)
        allocated = [n(0, 'arg', list_type), n(1, 'alloc', '*' + list_type), n(2, 'store_safe', 'void', ref(1), ref(0)),
                     n(3, 'ptr_cast', '*const ' + list_type, ref(1)), n(4, 'struct_field_ptr_index_0', '*const []u8', ref(3)),
                     n(5, 'ptr_slice_ptr_ptr', '*const [*]u8', ref(4)), n(6, 'struct_field_ptr_index_1', '*const usize', ref(3)),
                     n(7, 'load', 'usize', ref(6)), n(8, 'load', '[*]u8', ref(5)),
                     n(9, 'ptr_add', '[*]u8', ref(8), Operand('constant', 0, 'usize')),
                     n(10, 'sub', 'usize', ref(7), Operand('constant', 0, 'usize')), n(11, 'slice', '[]u8', ref(9), ref(10)),
                     n(12, 'ret_safe', 'noreturn', ref(11))]
        n = at(1896)
        unlocked = [n(0, 'arg', 'debug.SafetyLock'), n(1, 'alloc', '*debug.SafetyLock'), n(2, 'store_safe', 'void', ref(1), ref(0)),
                    n(3, 'ptr_cast', '*const debug.SafetyLock', ref(1)),
                    n(6, 'struct_field_ptr_index_0', '*const debug.SafetyLock.State__enum_21', ref(3)),
                    n(7, 'load', 'debug.SafetyLock.State__enum_21', ref(6)),
                    n(8, 'cmp_eq', 'bool', ref(7), Operand('constant', 0, 'debug.SafetyLock.State__enum_21')),
                    n(9, 'call', 'void', call(assert_id), ref(8)), n(10, 'ret_safe', 'noreturn', void)]
        n = at(442)
        check = [n(0, 'arg', 'bool'), n(1, 'block', 'void', arms=[[
            n(2, 'not', 'bool', ref(0)),
            n(6, 'cond_br', 'noreturn', ref(2), arms=[[n(4, 'unreach', 'noreturn')], [n(5, 'br', 'noreturn', ref(1), void)]])]]),
                 n(7, 'ret_safe', 'noreturn', void)]
        client = SourceLocation('root:client.zig', 9, 5)
        root = [Instruction('0', 'arg', '', [], operands=(), result_type='*' + list_type),
                Instruction('1', 'arg', '', [], operands=(), result_type='mem.Allocator'),
                Instruction('2', 'call', '', [], operands=(call(deinit_id), ref(0), ref(1)), result_type='void', source=client),
                Instruction('3', 'ret_safe', '', [], operands=(void,), result_type='noreturn', source=client)]
        functions = {'root': [Function('root', [], root, 'root:client.zig::@0', 'client.zig')],
                     deinit_id: [Function(deinit_id, [], deinit, 'std:array_list.zig::@31869', 'array_list.zig', ARRAY_LIST,
                                                  target='x86_64-linux.5.10...7.2-musl')],
                     slice_id: [Function(slice_id, [], allocated, 'std:array_list.zig::@70897', 'array_list.zig', ARRAY_LIST,
                                                    target='x86_64-linux.5.10...7.2-musl')],
                     unlocked_id: [Function(unlocked_id, [], unlocked, 'std:debug.zig::@77493', 'debug.zig')],
                     assert_id: [Function(assert_id, [], check, 'std:debug.zig::@18282', 'debug.zig')],
                     **free_functions(free_id, '[]u8'), **debug_provider_functions('f' * 64)}
        handle = debug_allocator_handle()
        receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))

        def run(items: Value, capacity: int, lock: int = 0, length: int = 129, owner: str = 'stack:gpa',
                dead: bool = False, allocator: Value = handle) -> tuple[Checker, State, list]:
            checker = Checker(functions, [], lambda _: '')
            checker.active = ['root']
            state = State(kind={'stack:list': 'stack', 'stack:gpa': 'stack', 'stack:other': 'stack', 'heap:items': 'heap'},
                          owner={'heap:items': frozenset({owner})}, extent={'heap:items': 'many'},
                          allocation_lengths={'heap:items': length}, byte_regions={'heap:items'},
                          allocation_providers={'heap:items': allocation_provider(allocator)}, reviewed_backings={'stack:gpa'})
            if dead:
                state.status['heap:items'] = (5, 5)
            checker.memory_store(state, receiver, aggregate((items, Value(constant=capacity),
                                                             aggregate((Value(constant=lock),)))))
            exits, _ = checker.function(functions['root'][0], state, [receiver, allocator], 'root')
            return checker, state, exits

        storage = Value(frozenset({Token('heap:items', (), (2, 1))}), length=1)
        checker, state, exits = run(storage, 129)
        self.assertIn(free_id, checker.interpreted_instances)
        self.assertIn(slice_id, checker.interpreted_instances)
        self.assertFalse(checker.unproven)
        self.assertFalse(checker.violations)
        [(after, _)] = exits
        self.assertEqual(after.status['heap:items'][:3], (9, 5, 'root:client.zig'))
        self.assertTrue(checker.memory_load(after, receiver).poison)
        checker.byte_list_effect(after, 'list-byte-append', [receiver, handle, Value(constant=7)])
        self.assertIn('list-state', checker.unproven)
        element = Value(frozenset({Token('heap:items', (('elem', 0),), (3, 1))}))
        checker.use(after, element)
        self.assertEqual({violation[0] for violation in checker.violations}, {'R1'})

        checker, state, exits = run(Value(length='zero'), 0)
        self.assertFalse(checker.unproven)
        self.assertFalse(checker.violations)
        [(after, _)] = exits
        self.assertNotIn('heap:items', after.status)
        checker, _, _ = run(Value(poison=True), 0)
        self.assertIn('unknown-provenance', checker.unproven)

        for case, arguments, reason in (
                ('extent', {'length': 128}, 'free-extent'),
                ('interior', {'items': Value(frozenset({Token('heap:items', (('elem', 1),), (2, 1))}), length=1)}, 'free-base')):
            with self.subTest(case=case):
                options = {'items': storage, 'capacity': 129} | arguments
                checker, _, exits = run(**options)
                self.assertIn(reason, checker.unproven)
                self.assertFalse(checker.violations)
                self.assertTrue(all('heap:items' not in after.status for after, _ in exits))
        for case, arguments, rules in (('stale', {'dead': True}, {'R1', 'R2'}), ('owner', {'owner': 'stack:other'}, {'R2'})):
            with self.subTest(case=case):
                checker, _, _ = run(storage, 129, **arguments)
                self.assertEqual({violation[0] for violation in checker.violations}, rules)
        checker, _, exits = run(storage, 129, lock=1)
        self.assertEqual(exits, [])
        self.assertFalse(checker.violations)

    def test_byte_list_requires_live_matching_storage_and_owner(self):
        for mutation in ('replacement', 'interior', 'stale', 'extent', 'owner'):
            for effect in ('list-byte-append',):
                with self.subTest(mutation=mutation, effect=effect):
                    checker = Checker({}, [], lambda _: '')
                    state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'})
                    receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
                    allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
                    checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
                    checker.byte_list_effect(state, 'list-byte-append', [receiver, allocator, Value(constant=7)])
                    key = frozenset({('stack:list', ())})
                    region = state.list_storage[key]
                    pointer = Value(frozenset({Token('stack:list', (('field', 0),), (1, 1))}))
                    if mutation in ('replacement', 'interior'):
                        token = Token('heap:replacement' if mutation == 'replacement' else region,
                                      (('elem', 1),) if mutation == 'interior' else (), (1, 1))
                        checker.memory_store(state, pointer, Value(frozenset({token}), length=1))
                    elif mutation == 'stale':
                        state.status[region] = (2, 1)
                    elif mutation == 'extent':
                        state.allocation_lengths[region] = 128
                    else:
                        allocator = Value(frozenset({Token('stack:other', (), (1, 1))}))
                    old_status = dict(state.status)
                    checker.byte_list_effect(state, effect, [receiver, allocator, Value(constant=8)])
                    self.assertIn('list-storage', checker.unproven)
                    self.assertEqual(state.status, old_status)
                    self.assertEqual(state.lists[key], (1, 129))

    def test_byte_list_requires_unlocked_pointer_stability_for_growth(self):
        for lock in (Value(), aggregate((Value(constant=1),))):
            for effect in ('list-byte-append',):
                with self.subTest(lock=lock, effect=effect):
                    checker = Checker({}, [], lambda _: '')
                    state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'})
                    receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
                    allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
                    checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), lock)))
                    checker.byte_list_effect(state, effect, [receiver, allocator, Value(constant=7)])
                    self.assertIn('list-pointer-stability', checker.unproven)
                    self.assertFalse(state.status)

    def test_slice_wrappers_bind_every_instance_and_array_lists_only_reviewed_ones(self):
        cases = (
            ('std:mem/Allocator.zig::@7994', 'mem.Allocator.alloc', 'fn (mem.Allocator, usize) error{OutOfMemory}![]u8',
             'error{OutOfMemory}![]u8', 'allocate-slice'),
        )
        self.assertFalse([contract for contract in DECLARED_CONTRACTS if contract.declaration.qualified_name == 'mem.Allocator.free'])
        for decl, name, signature, result, effect in cases:
            with self.subTest(decl=decl):
                function = bound(Function(name, [], omitted_operand([]), decl, decl.split(':', 1)[1].split('::')[0]), name, signature)
                self.assertEqual(structured_contract(function, result, {})[1], effect)
                interpreted = bound(Function(name, [], [], decl, function.source_file), name, signature)
                self.assertIsNone(structured_contract(interpreted, result, {}))
                for changed in identity_changes(function).values():
                    self.assertIsNone(structured_contract(changed, result, {}))
                self.assertIsNone(structured_contract(function, 'void!' + result, {}))
                widened = bound(Function(name, [], omitted_operand([]), decl, function.source_file), name, signature.replace('u8', 'u16'))
                self.assertEqual(structured_contract(widened, result.replace('u8', 'u16'), {})[1], effect)
        for decl, name, signature, result, effect in (
            ('std:array_list.zig::@47740', 'array_list.Aligned(u8,null).append',
             'fn (*array_list.Aligned(u8,null), mem.Allocator, u8) error{OutOfMemory}!void', 'error{OutOfMemory}!void', 'list-byte-append'),
        ):
            function = bound(Function(name, [], [], decl, 'array_list.zig'), name, signature)
            self.assertIsNone(structured_contract(function, result, {}))
            self.assertEqual(structured_contract(function, result, {}, reviewed_fixtures=True)[1], effect)
            for changed in identity_changes(function).values():
                self.assertIsNone(structured_contract(changed, result, {}, reviewed_fixtures=True))

    def test_byte_slice_allocation_and_free_require_full_known_extent(self):
        alloc_id, free_id = 'a' * 64, 'b' * 64
        args = [Instruction(str(i), 'arg', '', [], result_type=ty, operands=()) for i, ty in enumerate(('mem.Allocator', 'usize'))]
        functions = {
            alloc_id: [bound(Function(alloc_id, [], omitted_operand(args), declaration='std:mem/Allocator.zig::@7994', source_digest=ALLOCATOR),
                             'mem.Allocator.alloc', 'fn (mem.Allocator, usize) error{OutOfMemory}![]u8')],
            **free_functions(free_id, '[]u8'), **debug_provider_functions('f' * 64),
        }
        checker = Checker(functions, [], lambda _: '')
        checker.active = ['root']
        handle = debug_allocator_handle()
        def allocate(size):
            state = State(kind={'stack:gpa': 'stack'}, reviewed_backings={'stack:gpa'})
            call = Instruction('1', 'call', '', [], operands=(Operand('function', alloc_id),), result_type='error{OutOfMemory}![]u8')
            outcomes = checker.call(state, call, [handle, Value(constant=size)], alloc_id, 'root')
            return outcomes[0]
        def free(state, value):
            call = Instruction('2', 'call', '', [], operands=(Operand('function', free_id),), result_type='void')
            return [after for after, _ in checker.call(state, call, [handle, value], free_id, 'root')]
        state, empty = allocate(0)
        self.assertEqual(empty.length, 'zero')
        state, = free(state, empty)
        self.assertFalse(state.status)
        self.assertFalse(checker.unproven)
        free(state, Value(length=0))
        self.assertFalse(checker.unproven)
        state, allocated = allocate(4)
        self.assertEqual(allocated.length, 4)
        self.assertEqual(state_signature(state), state_signature(clone_state(state)))
        short = Value(allocated.tokens, length=1)
        free(state, short)
        self.assertIn('free-extent', checker.unproven)
        self.assertFalse(state.status)
        checker.unproven.clear()
        state, allocated = allocate(4)
        changed = clone_state(state)
        region = next(iter(allocated.tokens)).region
        changed.allocation_lengths[region] = 8
        self.assertNotEqual(state_signature(state), state_signature(changed))
        self.assertNotIn(region, merge_states([state, changed], 'test').allocation_lengths)
        free(state, Value(frozenset({Token(region, (('elem', 1),), (1, 1))}), length=4))
        self.assertIn('free-base', checker.unproven)
        checker.unproven.clear()
        state, allocated = allocate(4)
        freed, = free(state, allocated)
        self.assertFalse(checker.unproven)
        self.assertEqual(len(freed.status), 1)
        state, allocated = allocate(None)
        self.assertIn('allocation-length', checker.unproven)
        free(state, allocated)
        self.assertIn('free-extent', checker.unproven)

        checker.unproven.clear()
        state, allocated = allocate(4)
        def relocated(token: Token) -> Value:
            context, table = handle.fields
            return dataclasses.replace(handle, tokens=frozenset({token}), fields=(dataclasses.replace(context, tokens=frozenset({token})), table))
        renamed = clone_state(state)
        rename_state(renamed, 'stack:gpa', 'stack:moved')
        moved_handle = relocated(Token('stack:moved', (), (2, 2)))
        checker.free(renamed, allocated, moved_handle, 'many', (3, 3))
        self.assertFalse(checker.unproven)
        self.assertIn(region, renamed.status)

        for original, destination in (('stack:gpa', 'stack:moved'), ('stack:moved', 'stack:gpa')):
            collision = clone_state(state)
            collision.kind['stack:moved'] = 'stack'
            rename_state(collision, original, destination)
            merged_handle = relocated(Token(destination, (), (2, 2)))
            checker.free(collision, allocated, merged_handle, 'many', (3, 3))
            self.assertIn('unproven-allocation-provider', checker.unproven)
            self.assertNotIn(region, collision.status)
            checker.unproven.clear()

        replaced = Value(handle.tokens, constant=AllocatorHandle('std:heap/ArenaAllocator.zig::@1050'))
        subobject = relocated(Token('stack:gpa', (('field', 1),), (1, 1)))
        for wrong_handle in (replaced, subobject):
            checker.free(state, allocated, wrong_handle, 'many', (3, 3))
            self.assertIn('unproven-allocation-provider', checker.unproven)
            self.assertNotIn(region, state.status)
            checker.unproven.clear()

        unknown = clone_state(state)
        del unknown.allocation_providers[region]
        for joined in (merge_states([state, unknown], 'provider'), merge_states([unknown, state], 'provider')):
            checker.free(joined, allocated, handle, 'many', (3, 3))
            self.assertIn('unproven-allocation-provider', checker.unproven)
            self.assertNotIn(region, joined.status)
            checker.unproven.clear()

        missing_handle = Value()
        call = Instruction('2', 'call', '', [], operands=(Operand('function', free_id),), result_type='void')
        outcomes = checker.call(clone_state(state), call, [missing_handle, allocated], free_id, 'root')
        self.assertIn('unresolved-callee', checker.unproven)
        self.assertFalse(any(after.status for after, _ in outcomes))

        checker.unproven.clear()
        other_handle = relocated(Token('stack:other', (), (1, 1)))
        other = clone_state(state)
        other.kind['stack:other'] = 'stack'
        other.reviewed_backings.add('stack:other')
        outcomes = checker.call(other, call, [other_handle, allocated], free_id, 'root')
        self.assertTrue(checker.violations)
        self.assertFalse(any(after.status for after, _ in outcomes))

        checker.unproven.clear()
        outcomes = free(clone_state(state), Value(allocated.tokens, length=4, initialization='partial'))
        self.assertIn('unknown-provenance', checker.unproven)
        self.assertFalse(any(after.status for after in outcomes))

    def test_slice_ptr_write_replaces_backing_and_preserves_tracked_length(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'stack:slice': 'stack', 'heap:old': 'heap', 'heap:new': 'heap'},
                      allocation_lengths={'heap:old': 16, 'heap:new': 32})
        slot = Value(frozenset({Token('stack:slice', (), (1, 1))}))
        old_tok = Token('heap:old', (), (2, 1))
        new_tok = Token('heap:new', (), (3, 1))
        state.env['0'] = slot
        source = SourceLocation('slice.zig', 1, 1)
        ptr_proj = Instruction('1', 'ptr_slice_ptr_ptr', '', [], operands=(Operand('ref', '0'),),
                               result_type='*[*]u8', source=source)
        len_proj = Instruction('2', 'ptr_slice_len_ptr', '', [], operands=(Operand('ref', '0'),),
                               result_type='*usize', source=source)
        len_load = Instruction('3', 'load', '', [], operands=(Operand('ref', '2'),),
                               result_type='usize', source=source)
        checker.instruction(state, ptr_proj, 'root', 1)
        checker.instruction(state, len_proj, 'root', 1)
        checker.memory_store(state, slot, Value(frozenset({old_tok}), length=4))
        checker.memory_store(state, state.env['1'], Value(frozenset({new_tok})))
        loaded = checker.memory_load(state, slot)
        self.assertEqual(loaded.tokens, frozenset({new_tok}))
        self.assertEqual(loaded.length, 4)
        checker.memory_store(state, state.env['2'], Value(constant=5))
        self.assertEqual(checker.memory_load(state, slot).length, 5)
        checker.instruction(state, len_load, 'root', 1)
        self.assertEqual(state.env['3'].constant, 5)
        self.assertFalse(state.env['3'].poison)

    def test_reviewed_backing_remap_follows_small_size_classes(self):
        from checker import AllocatorHandle, NullPointer, interface_provider
        checker = Checker({}, [], lambda _: '')
        handle = Value(frozenset({Token('stack:alloc', (), (1, 1))}),
                       constant=AllocatorHandle('debug', 'debug-allocator'))
        provider = interface_provider(handle)
        assert provider is not None
        state = State(
            kind={'stack:alloc': 'stack', 'heap:buf': 'heap'},
            owner={'heap:buf': frozenset({'stack:alloc'})},
            extent={'heap:buf': 'many'},
            allocation_providers={'heap:buf': provider},
            allocation_lengths={'heap:buf': 20},
        )
        mem = Value(frozenset({Token('heap:buf', (), (2, 1))}), length=20)
        node = Instruction('1', 'call', '', [], result_type='?[*]u8')
        same_class = checker.interface_remap(
            clone_state(state), node, handle, provider,
            [handle, mem, Value(constant=0), Value(constant=28), Value(constant=0)],
            'root', reviewed_backing=True,
        )
        self.assertEqual(len(same_class), 1)
        self.assertEqual(same_class[0][0].allocation_lengths['heap:buf'], 28)
        self.assertEqual({t.region for t in same_class[0][1].tokens}, {'heap:buf'})

        cross_class = checker.interface_remap(
            clone_state(state), node, handle, provider,
            [handle, mem, Value(constant=0), Value(constant=40), Value(constant=0)],
            'root', reviewed_backing=True,
        )
        self.assertEqual(len(cross_class), 1)
        self.assertIsInstance(cross_class[0][1].constant, NullPointer)
        self.assertEqual(cross_class[0][0].allocation_lengths['heap:buf'], 20)

    def test_concrete_element_load_ignores_empty_wildcard_cell(self):
        from checker import load_cell
        tok = Token('heap:item', (), (1, 1))
        memory = {
            ('heap:arr', (('elem', '?'),)): Value(),
            ('heap:arr', (('elem', 0),)): Value(frozenset({tok}), length=8),
        }
        loaded = load_cell(memory, 'heap:arr', (('elem', 0),))
        self.assertEqual(loaded.tokens, frozenset({tok}))
        self.assertFalse(loaded.poison)
        self.assertEqual(loaded.initialization, 'definite')
        memory[('heap:arr', (('elem', '?'),))] = Value(poison=True, initialization='partial')
        poisoned = load_cell(memory, 'heap:arr', (('elem', 0),))
        self.assertTrue(poisoned.poison)


if __name__ == '__main__':
    unittest.main()
