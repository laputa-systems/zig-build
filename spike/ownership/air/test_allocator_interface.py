import dataclasses
import unittest
from unittest import mock

from checker import AllocatorHandle, Checker, State, Token, Value, integer_bytes, slice_element
from declared_contracts import DECLARED, Declaration, Implementation
from parser import DefinitionBinding, Function, FunctionPointer, FunctionTable, Instruction, IntegerCast, Operand, SourceLocation
from test_container_bindings import ALLOCATOR, bound, debug_allocator_handle, debug_provider_functions, free_functions, omitted_operand


INTERFACE, = DECLARED.interfaces
TARGET = INTERFACE.target
TABLE_TYPE = '*const mem.Allocator.VTable'
ROOT_BINDING = DefinitionBinding('root.main', 'fn () void', 'd' * 64)
ROOT_IMPLEMENTATION = Implementation(Declaration('root:root.zig', 'root.main', 'd' * 64, 'c' * 64), TARGET, 'any',
                                     'the test root defines the tables it calls through')
RESULTS = {'alloc': '?[*]u8', 'resize': 'bool', 'remap': '?[*]u8', 'free': 'void'}


def ref(number: int) -> Operand:
    return Operand('ref', str(number))


def usize(number: int) -> Operand:
    return Operand('constant', number, 'usize')


def alignment(exponent: int) -> Operand:
    return Operand('constant', exponent, 'mem.Alignment')


def node(number: int, tag: str, result: str | None, *operands: Operand, arms=(), file: str = 'root.zig') -> Instruction:
    return Instruction(str(number), tag, '', [list(arm) for arm in arms], operands=operands, result_type=result,
                       source=SourceLocation(file, number + 1, 1))


def vtable_call(field) -> Function:
    signature = field.pointer_type.removeprefix('*const ')
    parameters = signature.removeprefix('fn (*anyopaque, ').rpartition(') ')[0].split(', ')
    file = 'std:mem/Allocator.zig'
    args = [node(0, 'arg', 'mem.Allocator', file=file),
            *(node(index + 1, 'arg', parameter, file=file) for index, parameter in enumerate(parameters))]
    body = [*args,
            node(20, 'alloc', '*mem.Allocator', file=file),
            node(21, 'store_safe', 'void', ref(20), ref(0), file=file),
            node(22, 'struct_field_ptr_index_1', '*const ' + TABLE_TYPE, ref(20), file=file),
            node(23, 'load', TABLE_TYPE, ref(22), file=file),
            node(24, 'struct_field_ptr_index_%d' % field.index, '*const ' + field.pointer_type, ref(23), file=file),
            node(25, 'load', field.pointer_type, ref(24), file=file),
            node(26, 'struct_field_ptr_index_0', '*const *anyopaque', ref(20), file=file),
            node(27, 'load', '*anyopaque', ref(26), file=file),
            node(28, 'call', RESULTS[field.name], ref(25), ref(27), *(ref(index + 1) for index in range(len(parameters))), file=file),
            node(29, 'ret_safe', 'noreturn', ref(28), file=file)]
    return Function('raw' + field.name, [], body, 'std:mem/Allocator.zig::@%d' % (100 + field.index), 'mem/Allocator.zig',
                    ALLOCATOR, target=TARGET)


def implementation(name: str) -> tuple[dict[str, list[Function]], FunctionTable]:
    functions = {}
    pointers = []
    for field in INTERFACE.fields:
        target = name + '.' + field.name
        functions[target] = [Function(target, [], [node(0, 'unparsed', None)], 'root:%s.zig::@%d' % (name, field.index),
                                      name + '.zig', 'a' * 64, target=TARGET)]
        pointers.append(FunctionPointer(target, field.pointer_type))
    return functions, FunctionTable(TABLE_TYPE, tuple(pointers))


def raw(field: str, number: int, handle: int, *operands: Operand) -> Instruction:
    return node(number, 'call', RESULTS[field], Operand('function', 'raw' + field), ref(handle), *operands)


def root_function(body: list[Instruction]) -> Function:
    return Function('root', [], body, 'root:root.zig::main', 'root.zig', 'c' * 64, binding=ROOT_BINDING, target=TARGET)


def check(body: list[Instruction], tables: dict[str, FunctionTable] | None = None, functions=None, parameters=()) -> dict:
    root = root_function([*(node(index, 'arg', parameter) for index, parameter in enumerate(parameters)), *body])
    every = {'root': [root], **{'raw' + field.name: [vtable_call(field)] for field in INTERFACE.fields}, **(functions or {})}
    return Checker(every, [], lambda _: '').check('root')


VOID = Operand('constant', None, 'void')


def ret(number: int) -> Instruction:
    return node(number, 'ret_safe', 'noreturn', VOID)


def free(number: int, handle: int, memory: int) -> Instruction:
    return raw('free', number, handle, ref(memory), alignment(0), usize(0))


def handles(table: FunctionTable, second_context: bool = False, second_table: FunctionTable | None = None) -> list[Instruction]:
    return [node(0, 'alloc', '*u64'),
            node(1, 'aggregate_init', 'mem.Allocator', ref(0), Operand('function_table', table, TABLE_TYPE)),
            node(30, 'alloc', '*u64'),
            node(31, 'aggregate_init', 'mem.Allocator', ref(30 if second_context else 0),
                 Operand('function_table', second_table or table, TABLE_TYPE))]


def allocated(then: list[Instruction], handle: int = 1, length: int = 16) -> list[Instruction]:
    return [raw('alloc', 2, handle, usize(length), alignment(0), usize(0)),
            node(3, 'is_non_null', 'bool', ref(2)),
            node(4, 'cond_br', 'noreturn', ref(3), arms=[
                [node(5, 'optional_payload', '[*]u8', ref(2)), node(6, 'slice', '[]u8', ref(5), usize(length)), *then],
                [ret(9)]])]


def remapped(then: list[Instruction]) -> list[Instruction]:
    return [raw('remap', 11, 1, ref(6), alignment(0), usize(32), usize(0)),
            node(12, 'is_non_null', 'bool', ref(11)),
            node(13, 'cond_br', 'noreturn', ref(12), arms=[
                [node(14, 'optional_payload', '[*]u8', ref(11)), *then,
                 node(15, 'slice', '[]u8', ref(14), usize(32)), free(16, 1, 15), ret(17)],
                [free(19, 1, 6), ret(20)]])]


def resized(grown: list[Instruction], kept: list[Instruction]) -> list[Instruction]:
    return [raw('resize', 11, 1, ref(6), alignment(0), usize(8), usize(0)),
            node(12, 'cond_br', 'noreturn', ref(11), arms=[grown, kept])]


SHRUNK = [node(13, 'slice', '[]u8', ref(5), usize(8)), free(14, 1, 13), ret(15)]
KEPT = [free(16, 1, 6), ret(17)]


TRUE = Operand('constant', True, 'bool')
FALSE = Operand('constant', False, 'bool')


def grow_function(free_on_failure: bool = False) -> Function:
    """Grows the byte slice its second argument points to by one byte: the first growth allocates, a later one remaps
    and, when the allocator cannot remap, allocates new storage and frees the old. A failed allocation keeps the old
    storage and returns false, or with `free_on_failure` frees it although the slice still points to it."""
    def stored(number: int, memory: int) -> list[Instruction]:
        return [node(number, 'optional_payload', '[*]u8', ref(memory)), node(number + 1, 'slice', '[]u8', ref(number), ref(4)),
                node(number + 2, 'store_safe', 'void', ref(1), ref(number + 1))]
    allocated = [free(25, 0, 2), *stored(26, 22), node(29, 'ret_safe', 'noreturn', TRUE)]
    moved = [raw('alloc', 22, 0, ref(4), alignment(0), usize(0)), node(23, 'is_non_null', 'bool', ref(22)),
             node(24, 'cond_br', 'noreturn', ref(23), arms=[allocated, [*([free(31, 0, 2)] if free_on_failure else []),
                                                                         node(30, 'ret_safe', 'noreturn', FALSE)]])]
    remapped = [raw('remap', 15, 0, ref(2), alignment(0), ref(4), usize(0)), node(16, 'is_non_null', 'bool', ref(15)),
                node(17, 'cond_br', 'noreturn', ref(16), arms=[[*stored(18, 15), node(21, 'ret_safe', 'noreturn', TRUE)], moved])]
    first = [raw('alloc', 7, 0, ref(4), alignment(0), usize(0)), node(8, 'is_non_null', 'bool', ref(7)),
             node(9, 'cond_br', 'noreturn', ref(8), arms=[[*stored(10, 7), node(13, 'ret_safe', 'noreturn', TRUE)],
                                                          [node(14, 'ret_safe', 'noreturn', FALSE)]])]
    body = [node(0, 'arg', 'mem.Allocator'), node(1, 'arg', '*[]u8'), node(2, 'load', '[]u8', ref(1)),
            node(3, 'slice_len', 'usize', ref(2)), node(4, 'add', 'usize', ref(3), usize(1)),
            node(5, 'cmp_eq', 'bool', ref(3), usize(0)), node(6, 'cond_br', 'noreturn', ref(5), arms=[first, remapped])]
    return Function('grow', [], body, 'root:root.zig::grow', 'root.zig', 'c' * 64, target=TARGET)


def growth_loop(table: FunctionTable, limit: int | None, *, kept_pointer: bool = False, double_free: bool = False,
                header_in_heap: bool = False) -> list[Instruction]:
    """A list of bytes that one growth fills before a loop and every loop iteration grows again, then frees. A failed
    growth ends the loop, or the function before the loop.
    `limit` is the loop's trip count, or None for a bound the checker does not know. With `header_in_heap` the slice
    that describes the list lives in an allocation of its own, as the inner lists of a list of lists do."""
    bound = Operand('constant', limit, 'u64') if limit is not None else ref(72)
    grow = lambda number: node(number, 'call', 'bool', Operand('function', 'grow'), ref(1), ref(40))
    loop = node(48, 'loop', 'noreturn', arms=[[
        node(49, 'load', 'usize', ref(45)),
        node(50, 'block', 'void', arms=[[
            node(51, 'bit_cast', 'u64', ref(49)), node(52, 'cmp_lt', 'bool', ref(51), bound),
            node(53, 'cond_br', 'noreturn', ref(52), arms=[
                [grow(54), node(55, 'cond_br', 'noreturn', ref(54), arms=[[node(56, 'br', 'noreturn', ref(50), VOID)],
                                                                          [node(57, 'br', 'noreturn', ref(47), VOID)]])],
                [node(58, 'br', 'noreturn', ref(47), VOID)]])]]),
        node(59, 'add', 'usize', ref(49), usize(1)), node(60, 'store_safe', 'void', ref(45), ref(59)),
        node(61, 'repeat', 'noreturn', ref(48))]])
    grown = [node(43, 'load', '[]u8', ref(40)), node(44, 'slice_ptr', '[*]u8', ref(43)),
             node(45, 'alloc', '*usize'), node(46, 'store_safe', 'void', ref(45), usize(0)),
             node(47, 'block', 'void', arms=[[loop]])]
    if kept_pointer:
        grown.append(node(62, 'store_safe', 'void', ref(44), Operand('constant', 0, 'u8')))
    grown += [node(63, 'load', '[]u8', ref(40)), free(64, 1, 63)]
    if double_free:
        grown.append(free(65, 1, 63))
    filled = [node(41, 'store_safe', 'void', ref(40), Operand('empty_mutable_slice', None, '[]u8')),
              grow(42), node(67, 'cond_br', 'noreturn', ref(42), arms=[[*grown, ret(66)], [ret(68)]])]
    prefix = [*handles(table), node(70, 'ret_addr', 'usize'), node(72, 'bit_cast', 'u64', ref(70))]
    if not header_in_heap:
        return [*prefix, node(40, 'alloc', '*[]u8'), *filled]
    outer = lambda number: [node(number, 'slice', '[]u8', ref(81), usize(16)), free(number + 1, 1, number)]
    filled = [*filled[:-1], node(67, 'cond_br', 'noreturn', ref(42), arms=[[*grown, *outer(87), ret(66)], [*outer(89), ret(68)]])]
    return [*prefix, raw('alloc', 80, 1, usize(16), alignment(3), usize(0)), node(84, 'is_non_null', 'bool', ref(80)),
            node(85, 'cond_br', 'noreturn', ref(84), arms=[
                [node(81, 'optional_payload', '[*]u8', ref(80)), node(40, 'ptr_cast', '*[]u8', ref(81)), *filled],
                [ret(86)]])]


class AllocatorInterfaceTests(unittest.TestCase):
    def setUp(self):
        declared = mock.patch.object(DECLARED, 'interfaces',
                                     (dataclasses.replace(INTERFACE, implementations=(ROOT_IMPLEMENTATION,)),))
        declared.start()
        self.addCleanup(declared.stop)
        self.functions, self.table = implementation('impl')
        other_functions, self.other = implementation('other')
        self.functions.update(other_functions)

    def run_root(self, body: list[Instruction]) -> dict:
        return check(body, functions=self.functions)

    def assert_clean(self, result: dict):
        self.assertEqual((result['verdict'], result['violations'], result['unproven'], result['unresolved']),
                         ('accepted', [], [], []))

    def test_alloc_and_free_through_a_known_table_trust_the_declaration_defining_it(self):
        result = self.run_root(handles(self.table) + allocated([free(7, 1, 6), ret(8)]))
        self.assert_clean(result)
        self.assertEqual(result['contracts'], ['root:root.zig::main', INTERFACE.identity])
        self.assertIn('impl.alloc', result['contract_instances'])
        self.assertIn('impl.free', result['contract_instances'])

    def test_free_with_another_extent_stays_unproven_and_keeps_the_allocation_live(self):
        for length in (8, 32):
            with self.subTest(length=length):
                body = handles(self.table) + allocated([node(7, 'slice', '[]u8', ref(5), usize(length)), free(8, 1, 7),
                                                        node(10, 'store_safe', 'void', ref(5), Operand('constant', 0, 'u8')), ret(11)])
                result = self.run_root(body)
                self.assertEqual((result['verdict'], result['violations'], result['unproven']), ('unproven', [], ['free-extent']))

    def test_double_free_rejects_at_the_second_call_into_the_interface(self):
        result = self.run_root(handles(self.table) + allocated([free(7, 1, 6), free(10, 1, 6), ret(8)]))
        self.assertEqual(result['violations'], [('R2', (3, 1, 'root.zig'), (8, 1, 'root.zig'), (11, 1, 'root.zig'))])

    def test_free_through_another_context_rejects(self):
        result = self.run_root(handles(self.table, second_context=True) + allocated([free(7, 31, 6), ret(8)]))
        self.assertEqual(result['violations'], [('R2', (3, 1, 'root.zig'), (8, 1, 'root.zig'), (8, 1, 'root.zig'))])

    def test_free_through_another_table_on_the_same_context_is_unproven(self):
        result = self.run_root(handles(self.table, second_table=self.other) + allocated([free(7, 31, 6), ret(8)]))
        self.assertEqual((result['verdict'], result['violations'], result['unproven']),
                         ('unproven', [], ['unproven-allocation-provider']))

    def test_resize_success_records_the_new_extent_and_failure_keeps_the_old_one(self):
        self.assert_clean(self.run_root(handles(self.table) + allocated(resized(SHRUNK, KEPT))))
        swapped = self.run_root(handles(self.table) + allocated(resized(KEPT, SHRUNK)))
        self.assertEqual((swapped['verdict'], swapped['violations'], swapped['unproven']), ('unproven', [], ['free-extent']))

    def test_remap_exits_keep_moved_and_unmoved_memory_apart(self):
        self.assert_clean(self.run_root(handles(self.table) + allocated(remapped([]))))
        stale = node(18, 'store_safe', 'void', ref(5), Operand('constant', 0, 'u8'))
        result = self.run_root(handles(self.table) + allocated(remapped([stale])))
        self.assertEqual(result['violations'], [('R1', (3, 1, 'root.zig'), (12, 1, 'root.zig'), (19, 1, 'root.zig'))])

    def test_alloc_failure_exit_returns_null(self):
        def body(null_arm: list[Instruction]) -> list[Instruction]:
            return handles(self.table) + [
                raw('alloc', 2, 1, usize(16), alignment(0), usize(0)), node(3, 'is_null', 'bool', ref(2)),
                node(4, 'cond_br', 'noreturn', ref(3), arms=[
                    null_arm,
                    [node(6, 'optional_payload', '[*]u8', ref(2)), node(7, 'slice', '[]u8', ref(6), usize(16)), free(8, 1, 7), ret(10)]])]
        self.assert_clean(self.run_root(body([ret(9)])))
        result = self.run_root(body([node(11, 'optional_payload', '[*]u8', ref(2)),
                                     node(12, 'store_safe', 'void', ref(11), Operand('constant', 0, 'u8')), ret(9)]))
        self.assertEqual((result['verdict'], result['unproven']), ('unproven', ['unknown-provenance']))

    def test_parameter_allocator_requires_the_allocator_interface(self):
        body = [raw('alloc', 2, 0, usize(16), alignment(0), usize(0)),
                node(3, 'is_non_null', 'bool', ref(2)),
                node(4, 'cond_br', 'noreturn', ref(3), arms=[
                    [node(5, 'optional_payload', '[*]u8', ref(2)), node(6, 'slice', '[]u8', ref(5), usize(16)),
                     free(7, 0, 6), ret(8)],
                    [ret(9)]])]
        result = check(body, parameters=('mem.Allocator',))
        self.assert_clean(result)
        self.assertEqual(result['requirements'], [('allocator-interface', 'param:root:0', (), ())])
        self.assertEqual(result['contracts'], [INTERFACE.identity])

    def test_vtable_of_another_allocator_source_binds_nothing(self):
        functions = dict(self.functions)
        body = handles(self.table) + allocated([free(7, 1, 6), ret(8)])
        root = root_function(body)
        every = {'root': [root], **functions}
        for field in INTERFACE.fields:
            every['raw' + field.name] = [dataclasses.replace(vtable_call(field), source_digest='f' * 64)]
        result = Checker(every, [], lambda _: '').check('root')
        self.assertIn('unresolved-callee', result['unproven'])
        self.assertNotIn(INTERFACE.identity, result['contracts'])

    def test_single_element_view_of_an_interface_allocation_frees_exactly(self):
        body = handles(self.table) + allocated([
            node(7, 'ptr_cast', '*[1]u8', ref(5)), node(8, 'array_to_slice', '[]u8', ref(7)), free(10, 1, 8), ret(11)], length=1)
        self.assert_clean(self.run_root(body))


    def test_an_implementation_may_change_scalars_reachable_from_its_context(self):
        def returned(call: bool) -> set:
            body = [node(0, 'alloc', '*u64'), node(40, 'store_safe', 'void', ref(0), Operand('constant', 7, 'u64')),
                    node(1, 'aggregate_init', 'mem.Allocator', ref(0), Operand('function_table', self.table, TABLE_TYPE)),
                    *([raw('alloc', 2, 1, usize(16), alignment(0), usize(0))] if call else []),
                    node(41, 'load', 'u64', ref(0)), node(42, 'ret_safe', 'noreturn', ref(41))]
            root = root_function(body)
            every = {'root': [root], **{'raw' + field.name: [vtable_call(field)] for field in INTERFACE.fields}, **self.functions}
            checker = Checker(every, [], lambda _: '')
            checker.active = ['root']
            exits, _ = checker.function(root, State(), [], 'root')
            return {value.constant for _, value in exits}
        self.assertEqual(returned(False), {7})
        self.assertEqual(returned(True), {None})

class DeclaredImplementationTests(unittest.TestCase):
    def test_declared_implementations_pin_the_debug_and_arena_allocator_definers(self):
        debug = ('heap.debug_allocator.DebugAllocator(.{ .stack_trace_frames = 6, .enable_memory_limit = false, .safety = true, '
                 '.thread_safe = true, .never_unmap = %s, .retain_metadata = %s, .verbose_log = false, '
                 '.backing_allocator_zeroes = true, .resize_stack_traces = false, .canary = 10534666094765928719, '
                 '.page_size = 131072 }).allocator')
        debug_digests = ('923de56ecf190a51142c4defb25a2026c93060cd814df5205592b18c42e53527',
                         '1027468a57f27fe15aa3b8ab254d66fc5d5e29af72ba7779a74906ac4c47220f')
        self.assertEqual([(item.declaration, item.target, item.context) for item in INTERFACE.implementations], [
            (Declaration('std:heap/debug_allocator.zig', debug % ('false', 'false'), *debug_digests), TARGET, 'reviewed-backing'),
            (Declaration('std:heap/debug_allocator.zig', debug % ('true', 'true'), *debug_digests), TARGET, 'reviewed-backing'),
            (Declaration('std:heap/ArenaAllocator.zig', 'heap.ArenaAllocator.allocator',
                         '4618beaf25704287e9d8255d5cac0285da87776c1b19b7b1d7bcd6f4e1ac3b25',
                         '5058be0a88a7a4d66513c5b07e005fd5fed98efb2fbfa36b4a5181e96817ddbb'), TARGET, 'any'),
        ])

    def test_known_table_of_an_undeclared_definer_is_interpreted_without_trust(self):
        functions, table = implementation('impl')
        result = check(handles(table) + allocated([free(7, 1, 6), ret(8)]), functions=functions)
        self.assertEqual(result['verdict'], 'unproven')
        self.assertNotIn('unproven-allocation-provider', result['unproven'])
        self.assertNotIn('root:root.zig::main', result['contracts'])
        self.assertNotIn(INTERFACE.identity, result['contracts'])
        self.assertEqual([name for name in result['contract_instances'] if name.startswith('impl.')], [])


class ArenaHandleTests(unittest.TestCase):
    def setUp(self):
        def method(offset, parameters, name, result):
            args = [Instruction(str(index), 'arg', '', [], result_type=parameter, operands=()) for index, parameter in enumerate(parameters)]
            return [bound(Function(str(offset), [], args, f'std:heap/ArenaAllocator.zig::@{offset}', 'heap/ArenaAllocator.zig'),
                          'heap.ArenaAllocator.' + name, f'fn ({", ".join(parameters)}) {result}')]
        user = Function('user', [], [Instruction('0', 'arg', '', [], result_type='mem.Allocator', operands=()),
                                     node(1, 'ret_safe', 'noreturn', VOID)], 'root:root.zig::user', 'root.zig', 'c' * 64, target=TARGET)
        self.checker = Checker({'init': method(1294, ('mem.Allocator',), 'init', 'heap.ArenaAllocator'),
                                'handle': method(1050, ('*heap.ArenaAllocator',), 'allocator', 'mem.Allocator'),
                                'deinit': method(1422, ('heap.ArenaAllocator',), 'deinit', 'void'),
                                'user': [user]}, [], lambda _: '')
        self.checker.active = ['root']
        self.state = State(kind={'stack:arena': 'stack', 'stack:other': 'stack'})
        self.arena = Value(frozenset({Token('stack:arena', (), (1, 1))}))
        self.other = Value(frozenset({Token('stack:other', (), (1, 1))}))
        created = self.checker.call(self.state, self.call(1, 'heap.ArenaAllocator'), [Value()], 'init', 'frame')[0][1]
        self.checker.memory_store(self.state, self.arena, created)

    def call(self, number: int, result: str) -> Instruction:
        return Instruction(str(number), 'call', '', [], operands=(), result_type=result)

    def deinit_is_ambiguous(self) -> bool:
        self.checker.call(self.state, self.call(9, 'void'), [self.checker.memory_load(self.state, self.arena)], 'deinit', 'frame')
        return 'arena-origin' in self.checker.unproven

    def test_passing_the_arena_allocator_handle_to_an_interpreted_call_keeps_the_arena_origin(self):
        handle = self.checker.call(self.state, self.call(2, 'mem.Allocator'), [self.arena], 'handle', 'frame')[0][1]
        self.checker.call(self.state, self.call(3, 'void'), [handle], 'user', 'frame')
        self.assertFalse(self.deinit_is_ambiguous())

    def test_passing_the_arena_receiver_to_an_interpreted_call_loses_the_arena_origin(self):
        self.checker.call(self.state, self.call(3, 'void'), [self.arena], 'user', 'frame')
        self.assertTrue(self.deinit_is_ambiguous())

    def test_memset_loses_the_arena_origin_only_when_it_may_write_the_arena(self):
        for destination, ambiguous in (('other', False), ('arena', True), ('poison', True)):
            with self.subTest(destination=destination):
                self.setUp()
                self.state.env['0'] = Value(poison=True) if destination == 'poison' else getattr(self, destination)
                fill = Instruction('5', 'memset', '', [], operands=(Operand('ref', '0'), Operand('constant', 0, 'u8')))
                self.checker.instruction(self.state, fill, 'frame', 1)
                self.assertEqual(self.deinit_is_ambiguous(), ambiguous)


class AlignmentUnitsTests(unittest.TestCase):
    @staticmethod
    def from_byte_units(count: Operand) -> Function:
        body = [node(0, 'arg', 'usize', file='mem.zig'), node(1, 'ctz', 'u7', count, file='mem.zig'),
                node(2, 'int_cast_safe', 'u6', ref(1), file='mem.zig'),
                dataclasses.replace(node(3, 'bit_cast_safe', 'mem.Alignment', ref(2), file='mem.zig'), integer_cast=IntegerCast(6, False)),
                node(4, 'ret_safe', 'noreturn', ref(3), file='mem.zig')]
        return bound(Function('units', [], body, 'std:mem.zig::@1', 'mem.zig'), 'mem.Alignment.fromByteUnits', 'fn (usize) mem.Alignment')

    def test_an_export_with_the_ctz_operand_interprets_the_body(self):
        checker = Checker({'units': [self.from_byte_units(ref(0))]}, [], lambda _: '')
        checker.active = ['root']
        call = Instruction('1', 'call', '', [], operands=(), result_type='mem.Alignment')
        for argument, exponent in ((Value(constant=1), 0), (Value(constant=8), 3), (Value(constant=4096), 12), (Value(), None)):
            with self.subTest(argument=argument):
                (_, result), = checker.call(State(), call, [argument], 'units', 'frame')
                self.assertEqual(result.constant, exponent)
        self.assertEqual(checker.contracts, set())
        self.assertEqual(checker.unproven, set())

    def test_from_byte_units_returns_the_exponent_of_a_known_power_of_two(self):
        units = self.from_byte_units(Operand('unsupported', 'instruction'))
        checker = Checker({'units': [units]}, [], lambda _: '')
        checker.active = ['root']
        call = Instruction('1', 'call', '', [], operands=(), result_type='mem.Alignment')
        for argument, exponent in ((Value(constant=1), 0), (Value(constant=8), 3), (Value(constant=6), None),
                                   (Value(constant=0), None), (Value(), None), (Value(poison=True, constant=8), None)):
            with self.subTest(argument=argument):
                result = checker.call(State(), call, [argument], 'units', 'frame')[0][1]
                self.assertEqual(result.constant, exponent)
                self.assertFalse(result.poison)
        self.assertEqual(checker.contracts, {'std:mem.zig::@1'})


class SliceWrapperTests(unittest.TestCase):
    def run_pair(self, child: str, parameter: str, length: int = 4) -> tuple[Checker, State, str]:
        args = [Instruction(str(index), 'arg', '', [], result_type=type_name, operands=())
                for index, type_name in enumerate(('mem.Allocator', 'usize'))]
        alloc = bound(Function('alloc', [], omitted_operand(args), declaration='std:mem/Allocator.zig::@7994', source_digest=ALLOCATOR),
                      'mem.Allocator.alloc', f'fn (mem.Allocator, usize) error{{OutOfMemory}}![]{child}')
        element = slice_element(parameter)
        size = 1 if element.child == 'u8' else integer_bytes(element.child)
        checker = Checker({'alloc': [alloc], **free_functions('free', parameter, size), **debug_provider_functions('f' * 64)},
                          [], lambda _: '')
        checker.active = ['root']
        handle = debug_allocator_handle()
        state = State(kind={'stack:gpa': 'stack'}, reviewed_backings={'stack:gpa'})
        call = Instruction('1', 'call', '', [], operands=(Operand('function', 'alloc'),), result_type=f'error{{OutOfMemory}}![]{child}')
        state, allocated = checker.call(state, call, [handle, Value(constant=4)], 'alloc', 'root')[0]
        region, = (token.region for token in allocated.tokens)
        release = Instruction('2', 'call', '', [], operands=(Operand('function', 'free'),), result_type='void')
        (state, _), = checker.call(state, release, [handle, Value(allocated.tokens, length=length)], 'free', 'root')
        return checker, state, region

    def test_free_of_the_allocated_child_type_ends_the_allocation(self):
        for child, parameter in (('u32', '[]u32'), ('u32', '[]const u32'), ('u8', '[]align(8) u8'), ('u8', '[]const u8')):
            with self.subTest(parameter=parameter):
                checker, state, region = self.run_pair(child, parameter)
                self.assertEqual(checker.unproven, set())
                self.assertIn(region, state.status)
                self.assertEqual(state.extent[region], 'many' if child == 'u8' else 'many:u32')

    def test_free_of_another_child_type_or_length_is_unproven(self):
        for child, parameter, length in (('u32', '[]u8', 4), ('u8', '[]u16', 4), ('u32', '[]u32', 2)):
            with self.subTest(parameter=parameter, length=length):
                checker, _, _ = self.run_pair(child, parameter, length)
                self.assertIn('free-extent', checker.unproven)

    def test_sentinel_free_keeps_the_allocation_live(self):
        checker, state, region = self.run_pair('u8', '[:0]u8')
        self.assertEqual(checker.unproven, {'free-extent'})
        self.assertNotIn(region, state.status)


class GrowthLoopTests(unittest.TestCase):
    """A loop that grows interpreted storage through the allocator interface on every iteration."""

    def setUp(self):
        declared = mock.patch.object(DECLARED, 'interfaces',
                                     (dataclasses.replace(INTERFACE, implementations=(ROOT_IMPLEMENTATION,)),))
        declared.start()
        self.addCleanup(declared.stop)
        self.functions, self.table = implementation('impl')
        self.functions['grow'] = [grow_function()]

    def run_loop(self, limit: int | None, *, free_on_failure: bool = False, **changes) -> dict:
        self.functions['grow'] = [grow_function(free_on_failure)]
        root = root_function(growth_loop(self.table, limit, **changes))
        every = {'root': [root], **{'raw' + field.name: [vtable_call(field)] for field in INTERFACE.fields}, **self.functions}
        return Checker(every, [], lambda _: '', False, 50_000).check('root')

    def test_growth_loops_with_constant_counted_and_unknown_trip_counts_are_accepted(self):
        for limit in (3, 10_000, None):
            with self.subTest(limit=limit):
                result = self.run_loop(limit)
                self.assertEqual((result['verdict'], result['violations'], result['unproven']), ('accepted', [], []))
                self.assertLess(result['visits'], 20_000)

    def test_pointer_kept_across_growth_is_never_accepted(self):
        for limit in (3, 10_000, None):
            with self.subTest(limit=limit):
                result = self.run_loop(limit, kept_pointer=True)
                self.assertNotEqual(result['verdict'], 'accepted')
                if result['verdict'] == 'rejected':
                    self.assertEqual({violation[0] for violation in result['violations']}, {'R1'})

    def test_double_free_of_grown_storage_is_never_accepted(self):
        for limit in (3, 10_000, None):
            with self.subTest(limit=limit):
                result = self.run_loop(limit, double_free=True)
                self.assertNotEqual(result['verdict'], 'accepted')
                if result['verdict'] == 'rejected':
                    self.assertEqual({violation[0] for violation in result['violations']}, {'R2'})

    def test_failed_growth_keeps_the_old_storage(self):
        for limit in (3, 10_000, None):
            with self.subTest(limit=limit):
                result = self.run_loop(limit, free_on_failure=True)
                self.assertNotEqual(result['verdict'], 'accepted')
                if result['verdict'] == 'rejected':
                    self.assertEqual({violation[0] for violation in result['violations']}, {'R2'})

    def test_growth_of_a_list_whose_header_lives_in_another_allocation_is_never_wrong(self):
        for limit in (3, 10_000, None):
            with self.subTest(limit=limit):
                valid = self.run_loop(limit, header_in_heap=True)
                self.assertIn(valid['verdict'], ('accepted', 'unproven'))
                self.assertEqual(valid['violations'], [])
                self.assertNotEqual(self.run_loop(limit, header_in_heap=True, kept_pointer=True)['verdict'], 'accepted')
