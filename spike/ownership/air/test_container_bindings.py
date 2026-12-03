import unittest

from container_bindings import match_container_binding
from checker import AllocatorHandle, Checker, CorpusCapability, State, Token, Value, aggregate, clone_state, merge_states, rename_state, state_signature
from contracts import DEBUG_ALLOCATOR_RECEIVER, DEBUG_ALLOCATOR_SOURCE
from parser import Function, Instruction, Operand, SourceLocation


ALLOCATOR = '25099a1aaed1fe80b811e1eaedf8c3e2059a3fe7b6c29db868a68da3085b7997'
ARRAY_LIST = '28680fc88fffc34d890244196532193b7e66f909ed05e4d9f02d889ad60c29ef'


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
            debug_id: [function(debug_id, 'std:heap/debug_allocator.zig::@14227', DEBUG_ALLOCATOR_SOURCE,
                                (DEBUG_ALLOCATOR_RECEIVER,))],
            append_id: [function(append_id, 'std:array_list.zig::@47740', ARRAY_LIST,
                                 ('*array_list.Aligned(u8,null)', 'mem.Allocator', 'u8'))],
        }
        checker = Checker(functions, [], lambda _: '', corpus=CorpusCapability('test', reviewed_fixtures=True))
        checker.active = ['root']
        state = State(kind={'stack:list': 'stack', 'stack:allocator': 'stack'}, reviewed_backings={'stack:allocator'})
        receiver = Value(frozenset({Token('stack:list', (), (1, 1))}))
        debug = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        handle_call = Instruction('1', 'call', '', [], operands=(Operand('function', debug_id),), result_type='mem.Allocator')
        allocator = checker.call(state, handle_call, [debug], debug_id, 'root')[0][1]
        self.assertEqual(allocator.constant, AllocatorHandle(debug_id, 'debug-allocator'))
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
        function = Function(append_id, [], args, declaration='std:array_list.zig::@47740', source_digest=ARRAY_LIST)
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
        def call(digest, state, receiver):
            arg = Instruction('0', 'arg', '', [], result_type=DEBUG_ALLOCATOR_RECEIVER)
            function = Function(identity, [], [arg], declaration='std:heap/debug_allocator.zig::@14227', source_digest=digest)
            checker = Checker({identity: [function]}, [], lambda _: '', corpus=CorpusCapability('test', reviewed_fixtures=True))
            checker.active = ['root']
            node = Instruction('1', 'call', '', [], operands=(Operand('function', identity),), result_type='mem.Allocator')
            return checker.call(state, node, [receiver], identity, 'root')[0][1]
        pointer = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        for state in (State(kind={'stack:allocator': 'stack'}, status={'stack:allocator': (2, 1)}),
                      State(kind={'stack:allocator': 'param'})):
            self.assertNotEqual(call(DEBUG_ALLOCATOR_SOURCE, state, pointer).constant, AllocatorHandle(identity, 'debug-allocator'))
        interior = Value(frozenset({Token('stack:allocator', (('field', 0),), (1, 1))}))
        self.assertNotEqual(call(DEBUG_ALLOCATOR_SOURCE, State(kind={'stack:allocator': 'stack'}), interior).constant,
                            AllocatorHandle(identity, 'debug-allocator'))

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

    def test_only_reviewed_byte_slice_and_array_list_specializations_match(self):
        cases = (
            ('std:mem/Allocator.zig::@7994', ALLOCATOR, ('mem.Allocator', 'usize'), 'error{OutOfMemory}![]u8', 'allocate-byte-slice'),
            ('std:mem/Allocator.zig::@17875', ALLOCATOR, ('mem.Allocator', '[]u8'), 'void', 'free-byte-slice'),
        )
        for decl, digest, args, result, effect in cases:
            with self.subTest(decl=decl):
                self.assertEqual(match_container_binding(decl, digest, result, args)[1], effect)
                self.assertIsNone(match_container_binding(decl, '0' * 64, result, args))
                self.assertIsNone(match_container_binding(decl.replace('std:', 'root:'), digest, result, args))
                self.assertIsNone(match_container_binding(decl, digest, 'void!' + result, args))
                self.assertIsNone(match_container_binding(decl, digest, result, args + ('u8',)))
                changed = tuple(arg.replace('u8', 'u16') for arg in args)
                if changed != args:
                    self.assertIsNone(match_container_binding(decl, digest, result, changed))
        for decl, args, result, effect in (
            ('std:array_list.zig::@47740', ('*array_list.Aligned(u8,null)', 'mem.Allocator', 'u8'), 'error{OutOfMemory}!void', 'list-byte-append'),
            ('std:array_list.zig::@31869', ('*array_list.Aligned(u8,null)', 'mem.Allocator'), 'void', 'list-byte-deinit'),
        ):
            self.assertIsNone(match_container_binding(decl, ARRAY_LIST, result, args))
            self.assertEqual(match_container_binding(decl, ARRAY_LIST, result, args, array_list_u8=True)[1], effect)
            self.assertIsNone(match_container_binding(decl, '0' * 64, result, args, array_list_u8=True))
            self.assertIsNone(match_container_binding(decl, ARRAY_LIST, result, args + ('u8',), array_list_u8=True))

    def test_byte_slice_allocation_and_free_require_full_known_extent(self):
        alloc_id, free_id = 'a' * 64, 'b' * 64
        def function(identity, declaration, types):
            args = [Instruction(str(i), 'arg', '', [], result_type=ty, operands=()) for i, ty in enumerate(types)]
            return Function(identity, [], args, declaration=declaration, source_digest=ALLOCATOR)
        functions = {
            alloc_id: [function(alloc_id, 'std:mem/Allocator.zig::@7994', ('mem.Allocator', 'usize'))],
            free_id: [function(free_id, 'std:mem/Allocator.zig::@17875', ('mem.Allocator', '[]u8'))],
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
