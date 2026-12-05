import dataclasses
import unittest

from checker import AllocatorHandle, CallbackAllocatorHandle, Checker, CorpusCapability, State, Token, Value, aggregate, allocation_provider, clone_state, merge_states, rename_state, state_signature, structured_contract
from contracts import DEBUG_ALLOCATOR_RECEIVER, DEBUG_ALLOCATOR_SOURCE
from declared_contracts import load_contracts, runtime_signature_parameters
from parser import DefinitionBinding, Function, FunctionPointer, FunctionTable, Instruction, Operand, SourceLocation


ALLOCATOR = '25099a1aaed1fe80b811e1eaedf8c3e2059a3fe7b6c29db868a68da3085b7997'
ARRAY_LIST = '28680fc88fffc34d890244196532193b7e66f909ed05e4d9f02d889ad60c29ef'
DECLARED_CONTRACTS, _, (DECLARED_INTERFACE,) = load_contracts()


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

    def test_byte_list_deinit_frees_only_known_allocation(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'})
        receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
        allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
        checker.byte_list_effect(state, 'list-byte-append', [receiver, allocator, Value(constant=7)])
        checker.byte_list_effect(state, 'list-byte-deinit', [receiver, allocator])
        self.assertFalse(checker.unproven)
        self.assertEqual(len(state.status), 1)

    def test_byte_list_rejects_use_after_empty_and_nonempty_deinit(self):
        for populated in (False, True):
            with self.subTest(populated=populated):
                checker = Checker({}, [], lambda _: '')
                state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'})
                receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
                allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
                checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
                if populated:
                    checker.byte_list_effect(state, 'list-byte-append', [receiver, allocator, Value(constant=7)])
                checker.byte_list_effect(state, 'list-byte-deinit', [receiver, allocator])
                self.assertFalse(checker.unproven)
                checker.byte_list_effect(state, 'list-byte-append', [receiver, allocator, Value(constant=7)])
                self.assertIn('list-state', checker.unproven)

    def test_byte_list_requires_live_matching_storage_and_owner(self):
        for mutation in ('replacement', 'interior', 'stale', 'extent', 'owner'):
            for effect in ('list-byte-append', 'list-byte-deinit'):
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

    def test_byte_list_requires_unlocked_pointer_stability_for_growth_and_deinit(self):
        for lock in (Value(), aggregate((Value(constant=1),))):
            for effect in ('list-byte-append', 'list-byte-deinit'):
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
            ('std:mem/Allocator.zig::@17875', 'mem.Allocator.free', 'fn (mem.Allocator, []u8) void', 'void', 'free-slice'),
        )
        for decl, name, signature, result, effect in cases:
            with self.subTest(decl=decl):
                function = bound(Function(name, [], [], decl, decl.split(':', 1)[1].split('::')[0]), name, signature)
                self.assertEqual(structured_contract(function, result, {})[1], effect)
                for changed in identity_changes(function).values():
                    self.assertIsNone(structured_contract(changed, result, {}))
                self.assertIsNone(structured_contract(function, 'void!' + result, {}))
                widened = bound(Function(name, [], [], decl, function.source_file), name, signature.replace('u8', 'u16'))
                self.assertEqual(structured_contract(widened, result.replace('u8', 'u16'), {})[1], effect)
        for decl, name, signature, result, effect in (
            ('std:array_list.zig::@47740', 'array_list.Aligned(u8,null).append',
             'fn (*array_list.Aligned(u8,null), mem.Allocator, u8) error{OutOfMemory}!void', 'error{OutOfMemory}!void', 'list-byte-append'),
            ('std:array_list.zig::@31869', 'array_list.Aligned(u8,null).deinit',
             'fn (*array_list.Aligned(u8,null), mem.Allocator) void', 'void', 'list-byte-deinit'),
        ):
            function = bound(Function(name, [], [], decl, 'array_list.zig'), name, signature)
            self.assertIsNone(structured_contract(function, result, {}))
            self.assertEqual(structured_contract(function, result, {}, reviewed_fixtures=True)[1], effect)
            for changed in identity_changes(function).values():
                self.assertIsNone(structured_contract(changed, result, {}, reviewed_fixtures=True))

    def test_byte_slice_allocation_and_free_require_full_known_extent(self):
        alloc_id, free_id = 'a' * 64, 'b' * 64
        def function(identity, declaration, types, name, signature):
            args = [Instruction(str(i), 'arg', '', [], result_type=ty, operands=()) for i, ty in enumerate(types)]
            return bound(Function(identity, [], args, declaration=declaration, source_digest=ALLOCATOR), name, signature)
        functions = {
            alloc_id: [function(alloc_id, 'std:mem/Allocator.zig::@7994', ('mem.Allocator', 'usize'),
                                'mem.Allocator.alloc', 'fn (mem.Allocator, usize) error{OutOfMemory}![]u8')],
            free_id: [function(free_id, 'std:mem/Allocator.zig::@17875', ('mem.Allocator', '[]u8'),
                               'mem.Allocator.free', 'fn (mem.Allocator, []u8) void')],
        }
        checker = Checker(functions, [], lambda _: '')
        checker.active = ['root']
        handle = Value(frozenset({Token('stack:allocator', (), (1, 1))}),
                       constant=AllocatorHandle('std:heap/debug_allocator.zig::@14227'))
        def allocate(size):
            state = State(kind={'stack:allocator': 'stack'})
            call = Instruction('1', 'call', '', [], operands=(Operand('function', alloc_id),), result_type='error{OutOfMemory}![]u8')
            outcomes = checker.call(state, call, [handle, Value(constant=size)], alloc_id, 'root')
            return outcomes[0]
        def free(state, value):
            call = Instruction('2', 'call', '', [], operands=(Operand('function', free_id),), result_type='void')
            checker.call(state, call, [handle, value], free_id, 'root')
        state, empty = allocate(0)
        self.assertEqual(empty.length, 'zero')
        free(state, empty)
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
        free(state, allocated)
        self.assertFalse(checker.unproven)
        self.assertEqual(len(state.status), 1)
        state, allocated = allocate(None)
        self.assertIn('allocation-length', checker.unproven)
        free(state, allocated)
        self.assertIn('free-extent', checker.unproven)

        checker.unproven.clear()
        state, allocated = allocate(4)
        renamed = clone_state(state)
        rename_state(renamed, 'stack:allocator', 'stack:moved')
        moved_handle = Value(frozenset({Token('stack:moved', (), (2, 2))}), constant=handle.constant)
        checker.free(renamed, allocated, moved_handle, 'many', (3, 3))
        self.assertFalse(checker.unproven)
        self.assertIn(region, renamed.status)

        for original, destination in (('stack:allocator', 'stack:moved'), ('stack:moved', 'stack:allocator')):
            collision = clone_state(state)
            collision.kind['stack:moved'] = 'stack'
            rename_state(collision, original, destination)
            merged_handle = Value(frozenset({Token(destination, (), (2, 2))}), constant=handle.constant)
            checker.free(collision, allocated, merged_handle, 'many', (3, 3))
            self.assertIn('unproven-allocation-provider', checker.unproven)
            self.assertNotIn(region, collision.status)
            checker.unproven.clear()

        replaced = Value(handle.tokens, constant=AllocatorHandle('std:heap/ArenaAllocator.zig::@1050'))
        subobject = Value(frozenset({Token('stack:allocator', (('field', 1),), (1, 1))}), constant=handle.constant)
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
        checker.call(state, call, [missing_handle, allocated], free_id, 'root')
        self.assertIn('missing-return', checker.unproven)
        self.assertFalse(state.status)

        checker.unproven.clear()
        other_handle = Value(frozenset({Token('stack:other', (), (1, 1))}), constant=handle.constant)
        checker.call(state, call, [other_handle, allocated], free_id, 'root')
        self.assertTrue(checker.violations)
        self.assertFalse(state.status)

        checker.unproven.clear()
        free(state, Value(allocated.tokens, length=4, initialization='partial'))
        self.assertIn('free-extent', checker.unproven)
        self.assertFalse(state.status)


if __name__ == '__main__':
    unittest.main()
