import dataclasses
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from checker import CheckResult, subsume_zero_instances, UnionPayload, EmptySlicePointer, ObservedByteCount, ActiveUnionField, Checker, CorpusCapability, State, Token, Value, WordRange, aggregate, clone_state, fresh, infer_parameter_return, merge_states, rename_state, structured_contract, union
from contracts import DEBUG_ALLOCATOR_RECEIVER, DEBUG_ALLOCATOR_SOURCE, PAGE_ALLOCATOR_SOURCE, PAGE_TABLE
from declared_contracts import DECLARED, CallSite, TablePolicy, runtime_signature_parameters, signature_result
from ordered_effects import infer_ordered_effects
from parser import ConstantPointer, DefinitionBinding, UnionField, FieldOrigin, Function, FunctionPointer, FunctionTable, Instruction, Operand, SourceLocation, SourceSpan
from test_container_bindings import ALLOCATOR, allocation_provider, bound, bound_caller, debug_allocator_handle, debug_provider_functions, free_functions, identity_changes, omitted_operand
from table_dispatch import TableDispatch
from structured import read_export


ROOT_ID = 'c' * 64
CREATE_ID = 'd' * 64
DESTROY_ID = 'e' * 64
CONSTRUCTOR_ID = 'f' * 64
POLICY = TablePolicy(8, (7, 8), 2)

def typed_integers(type_name: str, *numbers: int) -> tuple[Operand, ...]:
    return tuple(Operand('constant', number, type_name) for number in numbers)


def integer_fold(tag: str, result_type: str, *operands: Operand) -> object:
    checker = Checker({}, [], lambda _: '')
    state = State()
    checker.instruction(state, Instruction('1', tag, '', [], operands=operands, result_type=result_type), 'root', 1)
    return state.env['1'].constant


ALLOCATOR_SOURCE = SourceLocation('mem/Allocator.zig', 207, 5)
VTABLE_ALLOC = '*const fn (*anyopaque, usize, mem.Alignment, usize) ?[*]u8'
VTABLE_RESIZE = '*const fn (*anyopaque, []u8, mem.Alignment, usize, usize) bool'
VTABLE_REMAP = '*const fn (*anyopaque, []u8, mem.Alignment, usize, usize) ?[*]u8'
VTABLE_FREE = '*const fn (*anyopaque, []u8, mem.Alignment, usize) void'


def allocator_node(index: int, tag: str, result_type: str | None, *operands: Operand, arms=()) -> Instruction:
    return Instruction(str(index), tag, '', [list(arm) for arm in arms], operands=operands, source=ALLOCATOR_SOURCE,
                       result_type=result_type)


def vtable_call(first: int, field: int, pointer_type: str, result_type: str, *arguments: Operand) -> list[Instruction]:
    at, ref = allocator_node, lambda index: Operand('ref', str(index))
    return [at(first, 'alloc', '*mem.Allocator'), at(first + 1, 'store_safe', 'void', ref(first), ref(0)),
            at(first + 2, 'struct_field_ptr_index_1', '*const *const mem.Allocator.VTable', ref(first)),
            at(first + 3, 'load', '*const mem.Allocator.VTable', ref(first + 2)),
            at(first + 4, f'struct_field_ptr_index_{field}', '*const ' + pointer_type, ref(first + 3)),
            at(first + 5, 'load', pointer_type, ref(first + 4)),
            at(first + 6, 'struct_field_ptr_index_0', '*const *anyopaque', ref(first)),
            at(first + 7, 'load', '*anyopaque', ref(first + 6)),
            at(first + 8, 'call', result_type, ref(first + 5), ref(first + 7), *arguments)]


def create_body(pointer_type: str = '*u8', size: int = 1) -> list[Instruction]:
    at, ref = allocator_node, lambda index: Operand('ref', str(index))
    result_type = 'error{OutOfMemory}!' + pointer_type
    return [at(0, 'arg', 'mem.Allocator'),
            *vtable_call(1, 0, VTABLE_ALLOC, '?[*]u8', Operand('constant', size, 'usize'),
                         Operand('constant', 0, 'mem.Alignment'), Operand('constant', 0, 'usize')),
            at(10, 'is_null', 'bool', ref(9)),
            at(11, 'cond_br', 'noreturn', ref(10), arms=[
                [at(12, 'ret_safe', 'noreturn', Operand('error_union_error', 'OutOfMemory', result_type))],
                [at(13, 'optional_payload', '[*]u8', ref(9)), at(14, 'ptr_cast', pointer_type, ref(13)),
                 at(15, 'wrap_errunion_payload', result_type, ref(14)), at(16, 'ret_safe', 'noreturn', ref(15))]])]


def destroy_body(pointer_type: str = '*u8', size: int = 1) -> list[Instruction]:
    at, ref = allocator_node, lambda index: Operand('ref', str(index))
    return [at(0, 'arg', 'mem.Allocator'), at(1, 'arg', pointer_type), at(2, 'ptr_cast', '[*]u8', ref(1)),
            at(3, 'ptr_cast', f'*[{size}]u8', ref(2)), at(4, 'array_to_slice', '[]u8', ref(3)),
            *vtable_call(5, 3, VTABLE_FREE, 'void', ref(4), Operand('constant', 0, 'mem.Alignment'), Operand('constant', 0, 'usize')),
            at(14, 'ret_safe', 'noreturn', Operand('constant', None, 'void'))]


class StructuredCheckerTests(unittest.TestCase):
    def test_named_tag_check_uses_the_discriminant_observed_before_the_union_dies(self):
        arg = Instruction('0', 'arg', '', [], result_type='Choice', operands=())
        extract = Instruction('1', 'get_union_tag', '', [], result_type='Tag', operands=(Operand('ref', '0'),))
        check = Instruction('2', 'is_named_enum_value', '', [], result_type='bool', operands=(Operand('ref', '1'),))
        root = Function('root', [], [arg, extract, check])
        checker = Checker({'root': [root]}, [], lambda _: '')
        checker.active = ['root']
        known = ActiveUnionField('Choice', 91, 'Tag', UnionField(2, 'usize'))
        domain = UnionPayload('Choice', 'Tag', ((17, 1), (91, 2)))
        for witness, number in ((known, 91), (domain, None)):
            state = State(env={'0': Value(constant=witness)})
            checker.instruction(state, extract, 'root', 1)
            del state.env['0']
            self.assertEqual(checker.value(state, check.operands[0]).constant, number)
            checker.instruction(state, check, 'root', 1)
            self.assertIs(state.env['2'].constant, True)
            for invalid in (Value(constant=91), Value(poison=True, constant=state.env['1'].constant),
                            dataclasses.replace(state.env['1'], initialization='partial')):
                state.env['1'] = invalid
                checker.instruction(state, check, 'root', 1)
                self.assertIsNone(state.env['2'].constant)
        state = State(env={'0': Value(constant=dataclasses.replace(known, tag_type='Other'))})
        checker.instruction(state, extract, 'root', 1)
        checker.instruction(state, check, 'root', 1)
        self.assertIsNone(state.env['2'].constant)
        self.assertIn('union-discriminant', checker.unproven)

    def test_union_payload_retag_alias_replacement_and_join(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'slot': 'stack'})
        token = Token('slot', (), (1, 1))
        slot = Value(frozenset({token}))
        def field_pointer(index):
            return Value(frozenset({dataclasses.replace(token, path=(('field', index),))}))

        def tag(number, index):
            field = ActiveUnionField('Choice', number, 'Tag', UnionField(index, '[]const u8'))
            return Value(fields=(Value(poison=True),) * (index + 1), constant=field, poison=True)

        first, second = tag(17, 1), tag(91, 2)
        checker.memory_store(state, slot, first)
        checker.memory_store(state, field_pointer(1), Value(length=3), store_type='[]const u8')
        original = checker.memory_load(state, slot)
        self.assertFalse(original.poison)
        self.assertEqual(original.fields[1].length, 3)
        checker.memory_store(state, slot, second)
        self.assertTrue(checker.memory_load(state, field_pointer(1)).poison)
        checker.memory_store(state, field_pointer(2), Value(length=8), store_type='[]const u8')
        current = checker.memory_load(state, slot)
        self.assertEqual(current.fields[2].length, 8)
        self.assertTrue(union((original, current)).poison)
        checker.memory_store(state, field_pointer(1), Value(length=19), store_type='[]const u8')
        overwritten = checker.memory_load(state, slot)
        self.assertTrue(overwritten.poison)
        self.assertIsNone(overwritten.constant)
        self.assertTrue(checker.memory_load(state, field_pointer(2)).poison)
        checker.memory_store(state, slot, first)
        checker.memory_store(state, field_pointer(1), Value(constant=2), store_type='usize')
        self.assertTrue(checker.memory_load(state, slot).poison)

    def test_partial_byte_copy_cannot_establish_a_union_discriminant(self):
        src = Token('src', (), (1, 1))
        dst = Token('dst', (), (1, 1))
        field = ActiveUnionField('Choice', 17, 'Tag', UnionField(1, '[]const u8'))
        tagged = Value(fields=(Value(poison=True), Value(length=3)), constant=field)
        for op in ('memcpy', 'memmove'):
            for content in (tagged, aggregate((tagged,))):
                checker = Checker({}, [], lambda _: '')
                state = State(kind={'src': 'stack', 'dst': 'stack'})
                state.env.update(src=Value(frozenset({src})), dst=Value(frozenset({dst}), length=16))
                checker.memory_store(state, state.env['src'], content)
                copy = Instruction('2', op, '', [], operands=(Operand('ref', 'dst'), Operand('ref', 'src')),
                                   source=SourceLocation('copy.zig', 1, 1), result_type='void')
                checker.instruction(state, copy, 'caller', 1)
                self.assertIn('union-storage-copy', checker.unproven)
                copied = checker.memory_load(state, state.env['dst'])
                self.assertTrue(copied.poison)
                self.assertIsNone(copied.constant)
                self.assertFalse(copied.fields)

    def test_unreferenced_expired_row_does_not_force_distinct_copy_outcomes_to_merge(self):
        checker = Checker({}, [], lambda _: '', alternatives=4)
        site = 'sqlite-row:step'
        row = site + '#1'
        absent = State()
        expired = State(kind={row: 'sqlite-row'}, owner={row: frozenset({'stmt'})},
                        status={row: (2, 3)}, generation={site: 1})
        alternatives = []
        for payload in ('scalar', 'text', 'blob'):
            for initial in (absent, expired):
                state = clone_state(initial)
                state.env['payload'] = Value(constant=payload)
                alternatives.append(state)
        kept = checker.select(alternatives, 'after-step')
        self.assertEqual({state.env['payload'].constant for state in kept}, {'scalar', 'text', 'blob'})
        self.assertEqual(len(kept), 3)
        for state in kept:
            self.assertFalse(state.merges)
            self.assertNotIn(row, state.kind)
            self.assertEqual(fresh(state, site), site + '#2')

        for preserved in ('borrowed', 'maybe-live', 'live'):
            state = clone_state(expired)
            if preserved == 'borrowed':
                state.result = Value(frozenset({Token(row, (), (1, 1))}))
            elif preserved == 'maybe-live':
                state.uncertain.add(row)
            else:
                del state.status[row]
            checker.select([state, *(clone_state(absent) for _ in range(4))], 'retained-row')
            self.assertIn(row, state.kind)
            self.assertNotIn(site, absent.generation)

    def test_joining_failed_prepare_and_finalized_statement_keeps_connection_closable(self):
        db = Value(frozenset({Token('db', (), (1, 1))}))
        address = Value(frozenset({Token('slot', (), (1, 1))}))
        initial = State(kind={'db': 'sqlite-connection', 'slot': 'stack'})
        checker = Checker({}, [], lambda _: '')
        checker.memory_store(initial, address, aggregate((db, Value(constant=False))))
        finalized = clone_state(initial)
        finalized.kind['stmt'] = 'sqlite-statement'
        finalized.owner['stmt'] = frozenset({'db'})
        finalized.status['stmt'] = (3, 1)
        node = Instruction('0', 'call', '', [])
        finalized.env['handle'] = Value(frozenset({Token('stmt', (), (2, 1))}))
        for scenario in ('absent', 'live', 'possibly-finalized', 'opaque'):
            other = clone_state(initial if scenario in ('absent', 'opaque') else finalized)
            if scenario == 'live':
                del other.status['stmt']
            elif scenario == 'possibly-finalized':
                other.uncertain.add('stmt')
            elif scenario == 'opaque':
                other.env['handle'] = Value(poison=True, initialization='partial')
            checker.unproven.clear()
            joined = merge_states([finalized, other], 'error-exit')
            [(result, value)] = checker.sqlite_effect(joined, node, 'root', 'sqlite-close', [address])
            if scenario == 'absent':
                self.assertFalse(checker.unproven)
                self.assertEqual(value.exit_kind, 'success')
                self.assertIn('db', result.status)
            else:
                self.assertIn('sqlite-outstanding-statements', checker.unproven)
                self.assertNotIn('db', result.status)

    def test_word_window_loses_facts_on_alias_writes_and_joins(self):
        checker = Checker({}, [], lambda _: '')
        field = (('field', 2),)
        token = Token('stack:table', field, (4, 1))
        pointer = Value(frozenset({token}), constant=WordRange(field, 4, 1, 2))
        state = State(kind={token.region: 'stack'}, word_contents={token.region: (field, (1, 3, 5, 7))})
        def load(current: State) -> Value:
            return checker.typed_load(current, pointer, '[2]u16')
        self.assertEqual(tuple(word.constant for word in load(state).fields), (3, 5))
        state.env['0'] = pointer
        for result_type in ('*const [3]u16', '*const [4]u8'):
            cast = Instruction('1', 'ptr_cast', '', [], operands=(Operand('ref', '0'),), result_type=result_type)
            checker.instruction(state, cast, 'frame', 1)
            self.assertIsNone(state.env['1'].constant)
        for index in (-1, 3):
            add = Instruction('1', 'ptr_add', '', [], operands=(Operand('ref', '0'), Operand('constant', index, 'usize')),
                              result_type='[*]u16')
            checker.instruction(state, add, 'frame', 1)
            self.assertIsNone(state.env['1'].constant)
        alias = dataclasses.replace(token, path=field + (('elem', '?'),))
        changed = clone_state(state)
        checker.memory_store(changed, Value(frozenset({alias})), Value(constant=8))
        self.assertTrue(load(changed).poison)
        self.assertTrue(load(merge_states([state, changed], 'branch')).poison)
        state.status[token.region] = (6, 3)
        self.assertTrue(load(state).poison)
        self.assertIn(('R1', token.borrow, (6, 3), state.loc), checker.violations)


    def test_word_window_in_a_heap_node_survives_only_disjoint_writes(self):
        checker = Checker({'node': [Function('node', [], [])]}, [], lambda _: '')
        checker.active = ['node']
        field = (('field', 2),)
        words = tuple(range(1, 9))
        projection = Instruction('1', 'struct_field_ptr_index_2', '', [], operands=(Operand('ref', '0'),), result_type='*[8]u16')
        for region in ('heap:node#0', 'heap:node#1'):
            base = Value(frozenset({Token(region, (), (1, 1))}))
            window = checker.field_address(State(kind={region: 'heap'}), projection, base, 2, 'node').constant
            self.assertEqual(window, None if region.endswith('#0') else WordRange(field, 8, 0, 8))
        region = 'heap:node#1'
        pointer = Value(frozenset({Token(region, field, (1, 1))}), constant=WordRange(field, 8, 0, 8))
        def scenario(*path):
            state = State(kind={region: 'heap'}, word_contents={region: (field, words)})
            if path != (None,):
                checker.memory_store(state, Value(frozenset({Token(region, path, (2, 1))})), Value(constant=7))
            return state
        def load(state):
            return checker.typed_load(state, pointer, '[8]u16')
        for path in ((None,), (('field', 3), ('elem', 0), ('field', 1)), (('field', 1),)):
            with self.subTest(kept=path):
                self.assertEqual(tuple(word.constant for word in load(scenario(*path)).fields), words)
        for path in ((('field', 2), ('elem', '?')), (('field', 2), ('elem', 3)), (), (('elem', 4),), (('slice', 'ptr'),)):
            with self.subTest(dropped=path):
                self.assertTrue(load(scenario(*path)).poison)
        freed = scenario(None)
        freed.status[region] = (3, 1)
        self.assertTrue(load(freed).poison)
        poisoned = scenario(None)
        checker.memory_store(poisoned, Value(poison=True), Value(constant=7))
        self.assertTrue(load(poisoned).poison)

    def test_span_anchor_reports_the_call_that_entered_the_anchored_file(self):
        anchor, = (item for item in DECLARED.span_anchors if item.source == 'dep/stdx:btree/map.zig')
        def at(file, line):
            return SourceLocation(file, line, 3, end_line=line, end_column=9)
        def library(name, digest=anchor.source_sha256):
            return Function(name, [], [], anchor.source + '::@' + str(len(name)), 'btree/map.zig', digest, target=anchor.target)
        entry = Instruction('1', 'call', '', [], source=at('root.zig', 16))
        nested = Instruction('2', 'call', '', [], source=at('btree/map.zig', 340))
        inside = Instruction('3', 'load', '', [], source=at('btree/map.zig', 1245))
        for digest, expected in ((anchor.source_sha256, (16, 3, 'root.zig', '', 16, 9)), ('b' * 64, (1245, 3, 'btree/map.zig', '', 1245, 9))):
            with self.subTest(anchored=digest == anchor.source_sha256):
                functions = {'root': [Function('root', [], [], 'root:root.zig::@1', 'root.zig', 'a' * 64, target=anchor.target)],
                             'get': [library('get', digest)], 'search': [library('search', digest)]}
                checker = Checker(functions, [], lambda _: '')
                checker.active, checker.call_sites = ['root', 'get', 'search'], [entry, nested]
                self.assertEqual(checker.anchored_location(inside), expected)
                self.assertNotIn(anchor.source, ' '.join(checker.contracts))
    def test_recovered_parent_retains_lifetime_and_borrow_identity(self):
        origin = FieldOrigin('e' * 64, 1)
        field = Instruction('1', 'struct_field_ptr_index_1', '', [], operands=(Operand('ref', '0'),),
                            source=SourceLocation('parent.zig', 2, 1), result_type='*u32', field_origin=origin)
        recover = Instruction('2', 'field_parent_ptr', '', [], operands=(Operand('ref', '1'), Operand('constant', 1, 'u32')),
                              source=SourceLocation('parent.zig', 3, 1), result_type='*Packet', field_origin=origin)
        parent = Token('heap:node', (), (1, 4), 'parent-loan')
        for strict in (False, True):
            checker = Checker({}, [], lambda _: '', strict)
            state = State(env={'0': Value(frozenset({parent}))}, kind={'heap:node': 'heap'})
            checker.instruction(state, field, 'frame', 1)
            checker.instruction(state, recover, 'frame', 1)
            recovered = state.env['2']
            self.assertEqual(recovered.tokens, frozenset({parent}))
            self.assertFalse(checker.unproven)
            state.status[parent.region] = (4, 2)
            state.loc = (5, 3)
            checker.use(state, recovered)
            self.assertIn(('R1', parent.borrow, (4, 2), state.loc), checker.violations)
            if strict:
                child, = state.env['1'].tokens
                state.suspended[child] = ('definite', (4, 1))
                checker.instruction(state, recover, 'frame', 1)
                self.assertIn('field-parent-provenance', checker.unproven)
                self.assertFalse(state.env['2'].tokens)

    def test_named_callback_load_requires_the_declared_field_and_type(self):
        callback = FunctionPointer('target', '*const fn () void')
        table = FunctionTable('*const Actions', (callback,), 'root:main.zig::@10')
        for mutation in ('none', 'layout', 'index', 'field-type', 'load-type', 'pointer', 'mutable', 'overwrite'):
            with self.subTest(mutation=mutation):
                state = State()
                checker = Checker({}, [], lambda _: '')
                base = checker.value(state, Operand('function_table', table, table.pointer_type))
                pointer = '*const ' + callback.pointer_type
                node = Instruction('1', 'struct_field_ptr_index_0', '', [],
                                   operands=(Operand('ref', '0'),), result_type='*u8' if mutation == 'field-type' else pointer)
                checker.active = ['root']
                checker.result_types['root'] = {'0': '*const Other' if mutation == 'layout' else table.pointer_type}
                slot = checker.field_address(state, node, base, 1 if mutation == 'index' else 0, 'root')
                token, = slot.tokens
                if mutation == 'pointer':
                    slot = dataclasses.replace(slot, tokens=frozenset({dataclasses.replace(token, path=())}))
                elif mutation == 'mutable':
                    state.kind[token.region] = 'global'
                elif mutation == 'overwrite':
                    checker.memory_store(state, slot, Value(poison=True))
                result = checker.typed_load(state, slot, Operand('type', '*const fn (u8) void'
                                                                 if mutation == 'load-type' else callback.pointer_type))
                self.assertEqual(result.constant, callback if mutation == 'none' else None)

    def test_return_slot_rejects_an_unaccounted_write(self):
        def node(index: int, tag: str, result: str, *operands: Operand) -> Instruction:
            return Instruction(str(index), tag, '', [], result_type=result, operands=operands)

        ref = lambda n: Operand('ref', str(n))
        table = FunctionTable('*const Actions', (FunctionPointer('step', '*const fn () void'),))
        literal = Operand('function_table', table, table.pointer_type)
        body = [node(0, 'arg', '**const Actions'), node(1, 'ret_ptr', '*Context'),
                node(2, 'struct_field_ptr_index_0', '**const Actions', ref(1)),
                node(3, 'store_safe', 'void', ref(2), literal)]
        ret = node(5, 'ret_load', 'noreturn', ref(1))
        other = FunctionTable(table.pointer_type, (FunctionPointer('other', '*const fn () void'),))
        overwrite = node(4, 'store_safe', 'void', ref(0), Operand('function_table', other, other.pointer_type))
        for writes in ([], [overwrite]):
            function = Function('constructor', [], [*body, *writes, ret])
            proof = TableDispatch({function.name: [function]})
            self.assertEqual(proof.returned_table(function, 'Context', 0), None if writes else table)

    def test_guarded_summary_preserves_caller_storage_only_on_early_exit(self):
        def node(index: int, tag: str, result: str, *operands: Operand) -> Instruction:
            return Instruction(str(index), tag, '', [], source=SourceLocation('guard.zig', index + 1, 1),
                               result_type=result, operands=operands)

        ref = Operand('ref', '0')
        condition = Operand('ref', '1')
        void = Operand('constant', None, 'void')
        fail = node(3, 'ret_safe', 'noreturn', Operand('error_union_error', 'Preserved'))
        proceed = node(4, 'br', 'noreturn', Operand('ref', '2'), void)
        target = Value(frozenset({Token('output', (), (1, 1))}))
        for early in (False, True):
            branch = node(5, 'cond_br', 'noreturn', condition)
            branch.arms = [[fail], [proceed]] if early else [[proceed], [fail]]
            block = dataclasses.replace(node(2, 'block', 'void'), arms=[[branch]])
            function = Function('guard', [], [
                node(0, 'arg', '*u8'), node(1, 'arg', 'bool'), block,
                node(6, 'store_safe', 'void', ref, Operand('constant', 22, 'u8')),
                node(7, 'ret_safe', 'noreturn', Operand('error_union_payload', (void,))),
            ], 'root:guard.zig::@0')
            self.assertIsNotNone(infer_ordered_effects(function))
            checker = Checker({'guard': [function]}, [], lambda _: '')
            checker.active = ['guard']
            for predicate in (True, False, None):
                with self.subTest(early=early, predicate=predicate):
                    state = State(memory={('output', ()): Value(constant=11)})
                    normal, errors = checker.function(function, state, [target, Value(constant=predicate)], 'guard')
                    self.assertEqual([checker.memory_load(s, target).constant for s, _ in normal],
                                     [22] if predicate != early else [])
                    self.assertEqual([checker.memory_load(s, target).constant for s in errors],
                                     [11] if predicate is None or predicate == early else [])
                    self.assertFalse(checker.unproven)

    def test_ordered_summary_substitutes_aliased_call_arguments_before_writing(self):
        def node(index: int, tag: str, result: str, *operands: Operand) -> Instruction:
            return Instruction(str(index), tag, '', [], operands=operands,
                               source=SourceLocation('order.zig', index + 1, 1), result_type=result)

        first, second = Operand('ref', '0'), Operand('ref', '1')
        byte = Operand('constant', 22, 'u8')
        reader = Function('read', [], [node(0, 'arg', '*u8'), node(1, 'load', 'u8', first),
                                       node(2, 'ret_safe', 'noreturn', second)], 'root:order.zig::@0')
        read = node(3, 'call', 'u8', Operand('function', 'read'), first)
        write = node(2, 'store_safe', 'void', second, byte)
        left = Value(frozenset({Token('left', (), (1, 1))}))
        right = Value(frozenset({Token('right', (), (1, 1))}))
        for operations, shared_value in [([read, write], 11), ([write, read], 22)]:
            update = Function('update', [], [node(0, 'arg', '*u8'), node(1, 'arg', '*u8'), *operations,
                                              node(4, 'ret_safe', 'noreturn', Operand('ref', '3'))], 'root:order.zig::@10')
            forward = Function('forward', [], [node(0, 'arg', '*u8'), node(1, 'arg', '*u8'),
                                               node(2, 'call', 'u8', Operand('function', 'update'), second, first),
                                               node(3, 'ret_safe', 'noreturn', Operand('ref', '2'))], 'root:order.zig::@20')
            self.assertIsNotNone(infer_ordered_effects(update))
            self.assertIsNotNone(infer_ordered_effects(forward))
            for dest, expected in [(left, shared_value), (right, 11)]:
                checker = Checker({fn.name: [fn] for fn in (reader, update, forward)}, [], lambda _: '')
                checker.active = ['forward']
                state = State(memory={('left', ()): Value(constant=11), ('right', ()): Value(constant=33)})
                normal, errors = checker.function(forward, state, [dest, left], 'forward')
                self.assertFalse(errors)
                [(exit_state, value)] = normal
                self.assertEqual(value.constant, expected)
                self.assertEqual(checker.memory_load(exit_state, dest).constant, 22)
                self.assertEqual(checker.reached_instances, {'update', 'read'})
                self.assertFalse(checker.unproven)

    def test_parameter_return_reads_current_storage_at_each_use(self):
        location = SourceLocation('reads.zig', 1, 1)
        body = [Instruction('0', 'arg', '', [], operands=(), result_type='**u8'),
                Instruction('1', 'load', '', [], operands=(Operand('ref', '0'),), source=location, result_type='*u8'),
                Instruction('2', 'load', '', [], operands=(Operand('ref', '1'),),
                            source=dataclasses.replace(location, line=2), result_type='u8'),
                Instruction('3', 'ret_safe', '', [], operands=(Operand('ref', '2'),), source=location)]
        function = Function('read', [], body, 'root:reads.zig::@0')
        self.assertIsNotNone(infer_parameter_return(function))
        checker = Checker({'read': [function]}, [], lambda _: '')
        checker.active = ['read']
        address = Value(frozenset({Token('cell', (), (7, 1))}))
        pointer = Value(frozenset({Token('payload', (), (8, 1))}))
        for value in (11, 22):
            state = State(memory={('cell', ()): pointer, ('payload', ()): Value(constant=value)})
            if value == 22:
                state.status['payload'] = (9, 1)
            normal, errors = checker.function(function, state, [address], 'caller/site')
            self.assertFalse(errors)
            self.assertEqual([result.constant for _, result in normal], [value])
            self.assertEqual(checker.violations, {('R1', (8, 1), (9, 1), (2, 1, 'reads.zig'))} if value == 22 else set())

        unused_read = dataclasses.replace(body[-1], operands=(Operand('ref', '0'),))
        self.assertIsNone(infer_parameter_return(dataclasses.replace(function, _body=[*body[:-1], unused_read])))

    def test_summarized_load_enforces_ownership_limits(self):
        location = SourceLocation('reads.zig', 1, 1)
        function = Function('read', [], [
            Instruction('0', 'arg', '', [], operands=(), result_type='**u8'),
            Instruction('1', 'load', '', [], operands=(Operand('ref', '0'),), source=location, result_type='*u8'),
            Instruction('2', 'ret', '', [], operands=(Operand('ref', '1'),), source=location),
        ], 'root:reads.zig::@0')
        pointer = Value(frozenset({Token('slot', (), (1, 1))}))
        many = Value(frozenset(Token(str(index), (), (2, 1)) for index in range(65)))
        for state, reason in [
            (State(memory={('slot', ()): many}), 'budget:tokens'),
            (State(memory={('slot', ()): pointer}, kind={str(i): 'heap' for i in range(4097)}), 'budget:regions'),
        ]:
            with self.subTest(reason=reason):
                checker = Checker({'read': [function]}, [], lambda _: '')
                checker.active = ['read']
                normal, errors = checker.function(function, state, [pointer], 'caller/read')
                self.assertFalse(errors)
                self.assertIn(reason, checker.unproven)
                if reason == 'budget:tokens':
                    self.assertTrue(normal[0][1].poison)

    def test_empty_slice_reconstruction_requires_untouched_descriptor_and_two_zeroes(self):
        def evaluate(offset: int, length: int, *, overwrite: bool = False, dereference: bool = False,
                     descriptor: Value | None = None):
            def node(number: int, tag: str, result: str, *operands: Operand) -> Instruction:
                return Instruction(str(number), tag, '', [], operands=operands, result_type=result,
                                   source=SourceLocation('empty.zig', number + 1, 1))

            ref = lambda number: Operand('ref', str(number))
            body = [node(0, 'arg', '*const []u8'),
                    node(1, 'ptr_slice_ptr_ptr', '*const [*]u8', ref(0))]
            if overwrite:
                body.append(node(2, 'store_safe', 'void', ref(1), Operand('undefined', None, '[*]u8')))
            body.extend([node(3, 'load', '[*]u8', ref(1)),
                         node(4, 'ptr_add', '[*]u8', ref(3), Operand('constant', offset, 'usize'))])
            if dereference:
                body.append(node(5, 'load', 'u8', ref(4)))
            else:
                body.append(node(5, 'slice', '[]u8', ref(4), Operand('constant', length, 'usize')))
            body.append(node(6, 'ret_safe', 'noreturn', ref(5)))
            fn = Function('reslice', [], body)
            checker = Checker({fn.name: [fn]}, [], lambda _: '')
            checker.active = [fn.name]
            state = State(kind={'storage': 'stack'},
                          memory={('storage', ()): descriptor if descriptor is not None else Value(length='zero')})
            address = Value(frozenset({Token('storage', (), (1, 1))}))
            exits, _ = checker.function(fn, state, [address], fn.name)
            return exits[0][1], checker.unproven

        value, reasons = evaluate(0, 0)
        self.assertFalse(reasons)
        self.assertEqual(value, Value(length='zero'))
        for offset, length, options in ((1, 0, {}), (0, 1, {}), (0, 0, {'overwrite': True}),
                                       (0, 0, {'dereference': True}),
                                       (0, 0, {'descriptor': Value(length='zero', initialization='partial')})):
            with self.subTest(offset=offset, length=length, options=options):
                _, reasons = evaluate(offset, length, **options)
                self.assertIn('unknown-provenance', reasons)

    def test_zero_length_copy_touches_neither_operand(self):
        # Structured @memcpy, @memmove and @memset take their length from the destination slice; a
        # zero-length destination accesses no memory, as in std.ArrayList growth from an empty list.
        source = SourceLocation('copy.zig', 1, 1)
        empty = Value(poison=True, constant=EmptySlicePointer('[*]u8'))
        for tag in ('memcpy', 'memmove', 'memset_safe'):
            for dead in (False, True):
                with self.subTest(tag=tag, dead=dead):
                    checker = Checker({}, [], lambda _: '')
                    state = State(kind={'heap:new': 'heap'}, extent={'heap:new': 'many'})
                    if dead:
                        state.status['heap:new'] = (2, 1)
                    state.env.update({'0': Value(frozenset({Token('heap:new', (), (1, 1))}), length='zero'), '1': empty})
                    checker.instruction(state, Instruction('2', tag, '', [], operands=(Operand('ref', '0'), Operand('ref', '1')),
                                                           result_type='void', source=source), 'root', 1)
                    self.assertFalse(checker.unproven)
                    self.assertFalse(checker.violations)
        for tag in ('memcpy', 'memset_safe'):
            with self.subTest(tag=tag, length=2):
                checker = Checker({}, [], lambda _: '')
                state = State(kind={'heap:new': 'heap', 'heap:old': 'heap'}, status={'heap:new': (2, 1)})
                state.env.update({'0': Value(frozenset({Token('heap:new', (), (1, 1))}), length=2),
                                  '1': Value(frozenset({Token('heap:old', (), (1, 1))}))})
                checker.instruction(state, Instruction('2', tag, '', [], operands=(Operand('ref', '0'), Operand('ref', '1')),
                                                       result_type='void', source=source), 'root', 1)
                self.assertEqual({violation[0] for violation in checker.violations}, {'R1'})
            destinations = [Value(frozenset({Token('heap:new', (), (1, 1))}), length='zero', poison=True)]
            if tag == 'memcpy':
                destinations.append(Value(frozenset({Token('heap:new', (), (1, 1))})))
            for destination in destinations:
                with self.subTest(tag=tag, destination=destination):
                    checker = Checker({}, [], lambda _: '')
                    state = State(kind={'heap:new': 'heap'})
                    state.env.update({'0': destination, '1': empty})
                    checker.instruction(state, Instruction('2', tag, '', [], operands=(Operand('ref', '0'), Operand('ref', '1')),
                                                           result_type='void', source=source), 'root', 1)
                    self.assertIn('unknown-provenance', checker.unproven)

    def test_empty_slice_pointer_is_poison_only_where_it_is_used(self):
        source = SourceLocation('empty.zig', 1, 1)
        def run(slice_value: Value, *uses: Instruction) -> tuple[Checker, State]:
            checker = Checker({}, [], lambda _: '')
            state = State(kind={'heap:data': 'heap'}, status={'heap:data': (3, 1)})
            state.env['0'] = slice_value
            for node in (Instruction('1', 'slice_ptr', '', [], operands=(Operand('ref', '0'),), result_type='[*]u32', source=source), *uses):
                checker.instruction(state, node, 'root', 1)
            return checker, state
        checker, state = run(Value(length='zero'))
        self.assertFalse(checker.unproven)
        self.assertTrue(state.env['1'].poison)
        self.assertFalse(state.env['1'].tokens)
        load = Instruction('2', 'load', '', [], operands=(Operand('ref', '1'),), result_type='u32', source=source)
        checker, state = run(Value(length='zero'), load)
        self.assertIn('unknown-provenance', checker.unproven)
        checker, state = run(Value(length='zero', poison=True))
        self.assertIn('unknown-provenance', checker.unproven)
        checker, state = run(Value(frozenset({Token('heap:data', (), (2, 1))}), length=1), load)
        self.assertEqual({violation[0] for violation in checker.violations}, {'R1'})

    def test_empty_slice_pointer_survives_a_cast_between_many_pointers(self):
        source = SourceLocation('empty.zig', 1, 1)
        for result_type, kept in (('[*]u32', True), ('[*]const u32', True), ('*u32', False), ('[*]align(1) u32', False)):
            with self.subTest(result_type=result_type):
                checker = Checker({}, [], lambda _: '')
                state = State()
                state.env['0'] = Value(poison=True, constant=EmptySlicePointer('[*]u8'))
                checker.instruction(state, Instruction('1', 'ptr_cast', '', [], operands=(Operand('ref', '0'),),
                                                       result_type=result_type, source=source), 'root', 1)
                self.assertEqual(state.env['1'].constant == EmptySlicePointer(result_type), kept)
                self.assertTrue(state.env['1'].poison)

    def test_pointer_plus_zero_keeps_the_allocation_base(self):
        source = SourceLocation('base.zig', 1, 1)
        handle = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        def add(offset: int, dead: bool = False) -> tuple[Checker, State]:
            checker = Checker({}, [], lambda _: '')
            state = State(kind={'heap:data': 'heap', 'stack:allocator': 'stack'}, extent={'heap:data': 'many:u32'},
                          owner={'heap:data': frozenset({'stack:allocator'})})
            if dead:
                state.status['heap:data'] = (3, 1)
            state.env['0'] = Value(frozenset({Token('heap:data', (), (2, 1))}))
            checker.instruction(state, Instruction('1', 'ptr_add', '', [], operands=(Operand('ref', '0'), Operand('constant', offset, 'usize')),
                                                   result_type='[*]u32', source=source), 'root', 1)
            return checker, state
        checker, state = add(0)
        self.assertEqual({token.path for token in state.env['1'].tokens}, {()})
        checker.free(state, state.env['1'], handle, 'many:u32', (4, 1))
        self.assertFalse(checker.unproven)
        self.assertIn('heap:data', state.status)
        checker, state = add(0, dead=True)
        checker.use(state, state.env['1'])
        self.assertEqual({violation[0] for violation in checker.violations}, {'R1'})
        checker, state = add(1)
        checker.free(state, state.env['1'], handle, 'many:u32', (4, 1))
        self.assertIn('free-base', checker.unproven)
        self.assertNotIn('heap:data', state.status)

    def test_reconstructed_empty_slice_does_not_lend_its_pointer(self):
        def node(number: int, tag: str, result: str, *operands: Operand) -> Instruction:
            return Instruction(str(number), tag, '', [], operands=operands, result_type=result,
                               source=SourceLocation('empty.zig', number + 1, 1))

        ref = lambda number: Operand('ref', str(number))
        zero = Operand('constant', 0, 'usize')
        body = [node(0, 'arg', '*const []u8'),
                node(1, 'ptr_slice_ptr_ptr', '*const [*]u8', ref(0)),
                node(2, 'load', '[*]u8', ref(1)),
                node(3, 'ptr_add', '[*]u8', ref(2), zero),
                node(4, 'slice', '[]u8', ref(3), zero),
                node(5, 'slice_ptr', '[*]u8', ref(4)),
                node(6, 'ptr_elem_val', 'u8', ref(5), zero),
                node(7, 'ret_safe', 'noreturn', ref(6))]
        fn = Function('escape', [], body)
        checker = Checker({fn.name: [fn]}, [], lambda _: '')
        checker.active = [fn.name]
        state = State(kind={'storage': 'stack'}, memory={('storage', ()): Value(length='zero')})
        checker.function(fn, state, [Value(frozenset({Token('storage', (), (1, 1))}))], fn.name)
        self.assertIn('unknown-provenance', checker.unproven)

    def test_inferred_field_view_uses_the_callers_receiver(self):
        def instruction(index: int, tag: str, result: str, *refs: int) -> Instruction:
            return Instruction(str(index), tag, '', [], operands=tuple(Operand('ref', str(ref)) for ref in refs),
                               source=SourceLocation('view.zig', index + 1, 1), result_type=result)

        body = [instruction(0, 'arg', '*const Record'), instruction(1, 'alloc', '**const Record'),
                instruction(2, 'store_safe', 'void', 1, 0), instruction(3, 'ptr_cast', '*const *const Record', 1),
                instruction(4, 'load', '*const Record', 3), instruction(5, 'struct_field_ptr_index_1', '*const *u8', 4),
                instruction(6, 'load', '*u8', 5), instruction(7, 'ret_safe', 'noreturn', 6)]
        view = Function('view', [], body, 'root:view.zig::@0')
        self.assertIsNotNone(infer_ordered_effects(view))
        checker = Checker({'view': [view]}, [], lambda _: '', strict=True)
        checker.active = [view.name]
        field = (('field', 1),)
        memory = {(name, field): Value(frozenset({Token(name + '-payload', (), (10, 1))}))
                  for name in ('left', 'right')}
        for receiver in ('right', 'left'):
            state = State(memory=dict(memory), status={'left': (11, 1)})
            address = Value(frozenset({Token(receiver, (), (12, 1))}))
            normal, errors = checker.function(view, state, [address], 'caller/view')
            self.assertFalse(errors)
            [(returned, value)] = normal
            self.assertEqual(value.tokens, memory[receiver, field].tokens)
            self.assertEqual(value.origin, (receiver, field))
            self.assertFalse(any(region.startswith('stack:') for region, _ in returned.memory))
            self.assertEqual(bool(checker.violations), receiver == 'left')
        self.assertFalse(checker.unproven)

        other_slot = dataclasses.replace(body[3], operands=(Operand('ref', '0'),))
        self.assertIsNone(infer_ordered_effects(dataclasses.replace(view, _body=[*body[:3], other_slot, *body[4:]])))

    def test_loaded_field_origin_follows_its_storage_generation(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'heap:record#1': 'heap', 'payload': 'heap'}, generation={'heap:record': 1})
        path = (('field', 1),)
        slot = Value(frozenset({Token('heap:record#1', path, (1, 1))}))
        payload = Value(frozenset({Token('payload', (), (2, 1))}))
        checker.memory_store(state, slot, payload)
        state.result = checker.memory_load(state, slot)
        checker.normalize(state)
        self.assertEqual(state.result.origin, ('heap:record#2', path))
        self.assertEqual(state.result.tokens, payload.tokens)
        self.assertEqual(state.memory[state.result.origin].tokens, payload.tokens)

    def test_writes_check_the_full_borrowed_byte_range(self):
        for offset, length, expected in ((5, 2, True), (6, 2, False), (1, 3, True), (0, 2, False)):
            with self.subTest(offset=offset, length=length):
                checker = Checker({}, [], lambda _: '', strict=True)
                state = State(kind={'chunk': 'heap'}, byte_regions={'chunk'}, allocation_lengths={'chunk': 12}, loc=(2, 1))
                borrowed = Value(frozenset({Token('chunk', (('elem', 2),), (1, 1))}), length=4)
                state.env['borrow'] = borrowed
                target = Value(frozenset({Token('chunk', (('elem', offset),), (2, 1))}), length=length)
                checker.use(state, target, write=True)
                state.loc = (3, 1)
                checker.use(state, borrowed)
                self.assertEqual(bool(checker.violations), expected)
                self.assertFalse(checker.unproven)

    def test_byte_copies_preserve_only_live_proven_content(self):
        from checker import known_bytes
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'buf': 'stack', 'allocation': 'heap'}, extent={'allocation': 'many'},
                      byte_regions={'allocation'}, allocation_lengths={'allocation': 12})
        src = Value(frozenset({Token('buf', (), (1, 1))}), length=2, array=(2, 'u8', 'slice'))
        dst = Value(frozenset({Token('allocation', (), (2, 1))}), length=12)
        checker.memory_store(state, src, aggregate((Value(constant=3), Value(constant=4))))
        self.assertEqual(known_bytes(state, src), bytes((3, 4)))
        state.env.update({'0': src, '1': dst})
        def execute(index, tag, result_type, *operands):
            node = Instruction(index, tag, '', [], operands=tuple(operands), result_type=result_type,
                               source=SourceLocation('copy.zig', 1, 1))
            checker.instruction(state, node, 'root', 1)
        def write(offset):
            execute('2', 'ptr_add', '[*]u8', Operand('ref', '1'), Operand('constant', offset, 'usize'))
            execute('3', 'slice', '[]u8', Operand('ref', '2'), Operand('constant', 2, 'usize'))
            execute('4', 'memcpy', 'void', Operand('ref', '3'), Operand('ref', '0'))
            return state.env['3']
        first = write(2)
        checker.memory_store(state, Value(frozenset({Token('buf', (('field', 0),), (1, 1))})), Value(constant=9))
        second = write(5)
        aliased_stack = clone_state(state)
        checker.memory_store(aliased_stack, Value(frozenset({Token('buf', (('elem', 0),), (1, 1))})), Value(constant=7))
        self.assertIsNone(known_bytes(aliased_stack, src))
        self.assertEqual(known_bytes(state, first), bytes((3, 4)))
        self.assertEqual(known_bytes(state, second), bytes((9, 4)))
        copied = clone_state(state)
        self.assertIsNone(known_bytes(state, dataclasses.replace(first, length=12)))
        checker.memory_store(state, first, Value(constant=0))
        self.assertIsNone(known_bytes(state, first))
        self.assertEqual(known_bytes(copied, first), bytes((3, 4)))
        self.assertIsNone(known_bytes(merge_states([state, copied], 'branch'), first))
        copied.status['allocation'] = (4, 2)
        self.assertIsNone(known_bytes(copied, second))

    def test_coverage_counts_distinct_interpreted_and_trusted_instances_per_root(self):
        root_a, root_b, helper, trusted = ('a' * 64, 'b' * 64, 'c' * 64, 'd' * 64)
        location = SourceLocation('root:coverage.zig', 1, 1)
        def inst(index, tag, operands=(), result_type=None):
            return Instruction(str(index), tag, '', [], operands=tuple(operands), source=location, result_type=result_type)
        def call(index, callee, result, *args):
            return inst(index, 'call', (Operand('function', callee), *args), result)
        void = Operand('constant', None, 'void')
        allocator = Operand('ref', '0')
        body_a = [inst(0, 'alloc', result_type='*heap.ArenaAllocator'),
                  call(1, helper, 'void'), call(2, helper, 'void'),
                  call(3, trusted, 'mem.Allocator', allocator), inst(4, 'ret', (void,))]
        body_b = [inst(0, 'alloc', result_type='*heap.ArenaAllocator'),
                  call(1, trusted, 'mem.Allocator', allocator), inst(2, 'ret', (void,))]
        functions = {
            root_a: [Function(root_a, [], body_a, 'root:coverage.zig::@0', 'coverage.zig')],
            root_b: [Function(root_b, [], body_b, 'root:coverage.zig::@1', 'coverage.zig')],
            helper: [Function(helper, [], [inst(0, 'ret', (void,))], 'root:coverage.zig::@2', 'coverage.zig')],
            trusted: [bound(Function(trusted, [], [inst(0, 'arg', result_type='*heap.ArenaAllocator'), inst(1, 'ret', (void,))],
                                     'std:heap/ArenaAllocator.zig::@1050', 'heap/ArenaAllocator.zig'),
                            'heap.ArenaAllocator.allocator', 'fn (*heap.ArenaAllocator) mem.Allocator')],
        }
        checker = Checker(functions, [], lambda _: '')
        for root, interpreted in ((root_a, [root_a, helper]), (root_b, [root_b])):
            result = checker.check(root)
            self.assertEqual(result['reached_instances'], sorted([*interpreted, trusted]))
            self.assertEqual(result['interpreted_instances'], sorted(interpreted))
            self.assertEqual(result['interpreted_instance_count'], len(interpreted))
            self.assertEqual(result['contract_instances'], [trusted])
            self.assertEqual(result['trusted_instance_count'], 1)
            self.assertEqual(result['trusted_only_instances'], [trusted])
            self.assertEqual(result['trusted_only_instance_count'], 1)
        direct = checker.check(trusted)
        self.assertEqual(direct['interpreted_instances'], [trusted])
        self.assertEqual(direct['contract_instances'], [])
        self.assertEqual(direct['trusted_only_instances'], [])
        limited = Checker(functions, [], lambda _: '', visit_budget=2).check(root_a)
        self.assertEqual(limited['reached_instances'], sorted([root_a, helper]))
        self.assertEqual(limited['interpreted_instances'], [root_a])
        self.assertEqual(limited['contract_instances'], [])

    def test_allocation_size_survives_unsigned_word_bitcasts(self):
        for source, result_type, expected in (('usize', 'u64', 4096), ('u64', 'usize', 4096), ('i64', 'usize', None)):
            with self.subTest(source=source, result_type=result_type):
                arg = Instruction('0', 'arg', '', [], operands=(), result_type=source)
                cast = Instruction('1', 'bit_cast', '', [], operands=(Operand('ref', '0'),), result_type=result_type)
                checker = Checker({'size': [Function('size', [], [arg, cast])]}, [], lambda _: '')
                checker.active = ['size']
                state = State(env={'0': Value(constant=4096)})
                checker.instruction(state, cast, 'size', 1)
                self.assertEqual(state.env['1'].constant, expected)

    def test_version_18_constant_forms_stay_unproven_wherever_they_appear(self):
        address = Operand('pointer', ConstantPointer('integer', None, None, 4096), '[*]const u32')
        constants = (
            Operand('optional', (Operand('constant', 1, 'u8'),), '?u8'),
            Operand('float', '3f800000', 'f32'),
            Operand('integer', str(1 << 64), 'u128'),
            Operand('bytes', 4, '[4]u8'),
            Operand('union', (Operand('constant', 0, 'Tag'), Operand('constant', 1, 'u8')), 'Choice'),
            Operand('bitpack', (Operand('constant', 3, 'u8'),), 'Flags'),
            Operand('pointer', ConstantPointer('integer', None, None, 0), '?[*]const u32'),
            Operand('slice', (address, Operand('constant', 1, 'usize')), '[]const u32'),
        )
        for constant in constants:
            for operand in (constant, Operand('aggregate', (constant,), 'struct { T }')):
                with self.subTest(operand=operand):
                    checker = Checker({}, [], lambda _: '')
                    value = checker.value(State(), operand)
                    self.assertTrue(value.poison or any(field.poison for field in value.fields))
                    self.assertEqual(checker.unproven, {'unsupported-structured-operand'})
            checker = Checker({}, [], lambda _: '')
            checker.instruction(State(), Instruction('1', 'cmp_eq', '', [], operands=(Operand('constant', 0, 'u8'), constant),
                                                     result_type='bool'), 'root', 1)
            self.assertIn('unsupported-structured-operand', checker.unproven)

    def test_zero_instance_of_another_alternative_is_subsumed(self):
        count = ObservedByteCount('byte-count:n#1')
        heap = 'heap:root:7#1'
        def general() -> State:
            return State(kind={count.region: 'byte-count', heap: 'heap', 'stack:root:1#1': 'stack'}, owner={heap: frozenset({'stack:gpa'})},
                         extent={heap: 'many'}, allocation_lengths={heap: count}, generation={'heap:root:7': 1},
                         env={'5': Value(frozenset({Token(heap, (), (1, 1))}), length=count)},
                         memory={('stack:root:1#1', ()): Value()})
        def empty() -> State:
            return State(kind={count.region: 'byte-count', 'stack:root:1#1': 'stack'}, env={'5': Value(length='zero')},
                         memory={('stack:root:1#1', ()): Value(constant=0)})
        kept, = subsume_zero_instances([empty(), general()])
        self.assertIn(heap, kept.kind)
        dead = general()
        dead.status[heap] = (2, 2)
        self.assertEqual(len(subsume_zero_instances([empty(), dead])), 1)
        checker = Checker({}, [], lambda _: '', alternatives=1)
        self.assertEqual(len(checker.select([empty(), general()], 'test')), 1)
        self.assertFalse(checker.merges)
        for change in ('known-scalar', 'other-region', 'dead-elsewhere', 'nonzero'):
            with self.subTest(change=change):
                specific, wider = empty(), general()
                if change == 'known-scalar':
                    wider.memory[('stack:root:1#1', ())] = Value(constant=1)
                elif change == 'other-region':
                    specific.env['5'] = Value(frozenset({Token('stack:root:1#1', (), (1, 1))}), length='zero')
                elif change == 'dead-elsewhere':
                    specific.status['stack:root:1#1'] = (3, 3)
                else:
                    specific.env['5'] = Value(length=1)
                self.assertEqual(len(subsume_zero_instances([specific, wider])), 2)

    def test_integer_address_names_no_object(self):
        address = Operand('pointer', ConstantPointer('integer', None, None, 2**64 - 4), '[*]align(4) u8')
        source = SourceLocation('alloc.zig', 1, 1)
        def node(number: str, tag: str, operands: tuple[Operand, ...], result_type: str) -> Instruction:
            return Instruction(number, tag, '', [], operands=operands, source=source, result_type=result_type)
        for length, expected in ((0, Value(length='zero')), (1, Value(poison=True))):
            with self.subTest(length=length):
                checker = Checker({}, [], lambda _: '')
                checker.active = ['root']
                state = State()
                for instruction in (node('1', 'ptr_add', (address, Operand('constant', 0, 'usize')), '[*]u8'),
                                    node('2', 'slice', (Operand('ref', '1'), Operand('constant', length, 'usize')), '[]u8')):
                    state, = checker.instruction(state, instruction, 'root', 1)
                self.assertEqual(checker.unproven, set())
                self.assertFalse(state.env['1'].tokens)
                self.assertEqual(state.env['2'], expected)
        load = node('1', 'load', (address,), 'u8')
        store = node('2', 'store_safe', (address, Operand('constant', 1, 'u8')), 'void')
        for instruction in (load, store):
            with self.subTest(tag=instruction.tag):
                checker = Checker({'root': [Function('root', [], [instruction])]}, [], lambda _: '')
                checker.active = ['root']
                checker.instruction(State(), instruction, 'root', 1)
                self.assertEqual(checker.unproven, {'unknown-provenance'})

    def test_structured_loop_switch_is_not_walked_as_a_plain_loop(self):
        source = SourceLocation('dispatch.zig', 1, 1)
        exit_arm = [Instruction('3', 'br', '', [], operands=(Operand('ref', '1'), Operand('constant', None, 'void')),
                                source=source, result_type='noreturn')]
        dispatch_arm = [Instruction('4', 'switch_dispatch', '', [], operands=(Operand('ref', '2'), Operand('constant', 0, 'u8')),
                                    source=source, result_type='noreturn')]
        loop = Instruction('2', 'loop_switch_br', '', [exit_arm, dispatch_arm], operands=(Operand('constant', 1, 'u8'),),
                           source=source, result_type='noreturn', switch_cases=((0, 0),))
        block = Instruction('1', 'block', '', [[loop]], operands=(), source=source, result_type='void')
        ret = Instruction('5', 'ret_safe', '', [], operands=(Operand('constant', None, 'void'),), source=source,
                          result_type='noreturn')
        result = Checker({'root': [Function('root', [], [block, ret])]}, [], lambda _: '').check('root')
        self.assertEqual(result['verdict'], 'unproven')
        self.assertIn('unsupported:loop_switch_br', result['unproven'])

    def test_union_initializer_reads_the_payload_after_the_field_index(self):
        token = Token('slot', (), (1, 1))
        node = Instruction('1', 'union_init', '', [], operands=(Operand('constant', 1, 'u32'), Operand('ref', '0')),
                           result_type='Choice')
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'slot': 'stack'}, env={'0': Value(frozenset({token}))})
        checker.instruction(state, node, 'root', 1)
        self.assertEqual(state.env['1'].tokens, frozenset({token}))
        self.assertEqual(checker.unproven, set())

    def test_c_null_pointer_compares_equal_to_optional_null(self):
        checker = Checker({}, [], lambda _: '')
        c_null = Operand('constant', None, '[*c]u8')
        absent = Operand('constant', None, '?*anyopaque')
        self.assertIs(checker.scalar(State(), 'cmp_eq', (c_null, absent), 'bool').constant, True)
        self.assertIs(checker.scalar(State(), 'is_non_null', (c_null,), 'bool').constant, False)

    def test_vector_reduction_keeps_uncertain_or_mismatched_lanes_unproven(self):
        for lanes, expected in (
            ((Value(constant=255), Value(constant=2)), 1),
            ((Value(constant=True), Value(constant=2)), None),
            ((Value(constant=256), Value(constant=2)), None),
            ((Value(constant=1, poison=True), Value(constant=2)), None),
            ((Value(constant=1, initialization='partial'), Value(constant=2)), None),
            ((Value(constant=1),), None),
            ((Value(frozenset({Token('p', (), (1, 1))}), constant=1), Value(constant=2)), None),
        ):
            arg = Instruction('0', 'arg', '', [], operands=(), result_type='@Vector(2, u8)')
            op = Instruction('1', 'reduce', '', [], operands=(Operand('ref', '0'),), result_type='u8',
                             vector_operation='Add')
            checker = Checker({'example': [Function('example', [], [arg, op])]}, [], lambda _: '')
            checker.active = ['example']
            state = State(env={'0': aggregate(lanes)})
            checker.instruction(state, op, 'example', 1)
            self.assertEqual(state.env['1'].constant, expected)
            self.assertEqual('vector-operands' in checker.unproven, expected is None)

    def test_payload_slot_requires_private_storage_and_all_fields_initialized(self):
        def inst(number, tag, *refs, ty=None, fields=None):
            return Instruction(str(number), tag, '', [], operands=tuple(Operand('ref', str(i)) for i in refs),
                               result_type=ty, payload_fields=fields)

        slot = inst(0, 'ret_ptr', ty='*error{Skip}!Pair')
        setter = inst(1, 'errunion_payload_ptr_set', 0, ty='*Pair', fields=2)
        load = inst(2, 'ret_load', 0)
        for alias in (False, True):
            body = [slot, setter, load]
            if alias:
                body.insert(1, inst(3, 'ptr_cast', 0, ty='*Pair'))
            checker = Checker({'pair': [Function('pair', [], body)]}, [], lambda _: '')
            checker.active = ['pair']
            state = State()
            checker.instruction(state, slot, 'pair', 1)
            checker.instruction(state, setter, 'pair', 1)
            if alias:
                self.assertIn('error-union-payload-slot', checker.unproven)
                self.assertTrue(state.env['1'].poison)
                continue
            payload = state.env['1']
            pointer = state.env['0']
            for count in range(3):
                value = checker.memory_load(state, pointer)
                self.assertEqual(value.exit_kind, 'success')
                self.assertEqual(value.poison, count < 2)
                self.assertEqual([field.constant for field in value.fields], [5 if count else None, 7 if count == 2 else None])
                if count < 2:
                    target = checker.field_address(state, setter, payload, count, 'pair')
                    checker.memory_store(state, target, Value(constant=5 + 2 * count))

    def test_nullable_pointer_load_distinguishes_typed_absence_from_missing_provenance(self):
        checker = Checker({}, [], lambda _: '')
        field = Value(frozenset({Token('slot', (('field', 1),), (1, 1))}))
        for stored, load_type, expected in (
            (Operand('constant', None, '?*u8'), '?*u8', True),
            (Operand('constant', None, '[*c]u8'), '[*c]u8', True),
            (Operand('constant', False, 'bool'), '?*u8', None),
            (Operand('constant', None, '?*u8'), '*u8', None),
            (Operand('constant', None, '?*u8'), '?bool', None),
            (Operand('undefined', None, '?*u8'), '?*u8', None),
        ):
            with self.subTest(stored=stored, load_type=load_type):
                state = State()
                checker.memory_store(state, field, checker.value(state, stored))
                state.env['0'] = checker.typed_load(state, field, Operand('type', load_type))
                self.assertIs(checker.scalar(state, 'is_null', (Operand('ref', '0'),), 'bool').constant, expected)

    def test_optional_integer_zero_is_distinct_from_absence(self):
        checker = Checker({}, [], lambda _: '')
        ref = Operand('ref', '0')
        absent = State(env={'0': checker.value(State(), Operand('constant', None, '?usize'))})
        zero = State(env={'0': Value(constant=0)})
        self.assertIs(checker.scalar(absent, 'is_non_null', (ref,), 'bool').constant, False)
        self.assertIs(checker.scalar(zero, 'is_non_null', (ref,), 'bool').constant, True)
        self.assertEqual(len(checker.select([absent, zero], 'optional')), 2)
        merged = merge_states([absent, zero], 'optional')
        self.assertIsNone(checker.scalar(merged, 'is_non_null', (ref,), 'bool').constant)

    def test_compiler_integer_operations_preserve_only_representable_indices(self):
        checker = Checker({}, [], lambda _: '')
        cases = [('int_cast', 'u32', [4], 4), ('int_cast_safe', 'u8', [256], None),
                 ('int_cast_safe', 'u32', [0], 0), ('add_safe', 'usize', [4095, 1], 4096),
                 ('add_safe', 'usize', [2**64 - 1, 1], None), ('sub_safe', 'usize', [2, 1], 1),
                 ('sub_safe', 'usize', [0, 1], None), ('shr', 'usize', [258, 8], 1),
                 ('shr', 'usize', [258, 64], None)]
        for tag, result_type, numbers, expected in cases:
            with self.subTest(tag=tag, numbers=numbers):
                state = State()
                operands = tuple(Operand('constant', number, 'usize') for number in numbers)
                node = Instruction('1', tag, '', [], operands=operands, result_type=result_type)
                checker.instruction(state, node, 'root', 1)
                self.assertEqual(state.env['1'].constant, expected)
        state = State(env={'0': Value(frozenset({Token('table', (), (1, 1))}), length=2),
                           '1': Value(constant=1)})
        node = Instruction('2', 'slice_elem_ptr', '', [], operands=(Operand('ref', '0'), Operand('ref', '1')),
                           result_type='*usize')
        checker.instruction(state, node, 'root', 1)
        self.assertEqual(next(iter(state.env['2'].tokens)).path, (('elem', 1),))
        state.env['1'] = Value(constant=1, initialization='partial')
        checker.instruction(state, node, 'root', 1)
        self.assertEqual(next(iter(state.env['2'].tokens)).path, (('elem', '?'),))

    def test_checked_arithmetic_overflow_is_illegal_behavior_not_a_constant(self):
        # Zig langref "Integer Overflow": +, -, * overflowing the result type is detectable illegal behavior.
        for tag, result_type, numbers, expected in (
            ('add', 'u8', (200, 100), None), ('add_safe', 'i8', (100, 100), None),
            ('sub', 'u8', (1, 2), None), ('sub_safe', 'i8', (-100, 100), None),
            ('mul', 'u8', (16, 16), None), ('mul_safe', 'i32', (2**16, 2**15), None),
            ('add', 'usize', (2**64 - 1, 1), None), ('add', 'u8', (256, 0), None),
            ('add', 'i8', (-3, 5), 2), ('mul_safe', 'i8', (-8, 16), -128), ('sub', 'u32', (7, 7), 0),
        ):
            with self.subTest(tag=tag, result_type=result_type, numbers=numbers):
                self.assertEqual(integer_fold(tag, result_type, *typed_integers(result_type, *numbers)), expected)

    def test_wrapping_arithmetic_wraps_to_the_result_width(self):
        # Zig langref "Wrapping Operations": +%, -%, *% wrap in two's complement at the result width.
        for tag, result_type, numbers, expected in (
            ('add_wrap', 'u8', (200, 100), 44), ('sub_wrap', 'u8', (0, 1), 255),
            ('mul_wrap', 'i8', (64, 2), -128), ('sub_wrap', 'i8', (-128, 1), 127),
            ('add_wrap', 'usize', (2**64 - 1, 2), 1), ('add_wrap', 'u8', (256, 0), None),
        ):
            with self.subTest(tag=tag, result_type=result_type, numbers=numbers):
                self.assertEqual(integer_fold(tag, result_type, *typed_integers(result_type, *numbers)), expected)

    def test_bitwise_min_max_and_comparisons_keep_operands_in_their_types(self):
        # Zig langref "Operators": &, |, ^, @min and @max of in-range operands stay in the operand type.
        for tag, result_type, numbers, expected in (
            ('bit_and', 'i8', (-1, 5), 5), ('bit_or', 'i8', (-128, 1), -127), ('xor', 'u8', (255, 1), 254),
            ('min', 'u8', (3, 9), 3), ('max', 'i8', (-3, -9), -3), ('bit_or', 'u8', (256, 1), None),
            ('max', 'u8', (300, 1), None),
        ):
            with self.subTest(tag=tag, result_type=result_type, numbers=numbers):
                self.assertEqual(integer_fold(tag, result_type, *typed_integers(result_type, *numbers)), expected)
        for operand_type, numbers, expected in (('u8', (300, 255), None), ('i8', (-129, 0), None),
                                                ('u8', (255, 254), True), ('i8', (-128, 127), False)):
            with self.subTest(operand_type=operand_type, numbers=numbers):
                self.assertEqual(integer_fold('cmp_gt', 'bool', *typed_integers(operand_type, *numbers)), expected)

    def test_booleans_are_not_integer_operands(self):
        # Zig langref "Primitive Types": bool is not an integer; arithmetic and ordering reject it and
        # @intFromBool is the conversion. Boolean and/or/xor/== stay boolean.
        true, false, one = Operand('constant', True, 'bool'), Operand('constant', False, 'bool'), Operand('constant', 1, 'u1')
        for tag, result_type, operands, expected in (
            ('add', 'u8', (true, true), None), ('sub', 'u1', (true, false), None),
            ('cmp_eq', 'bool', (true, one), None), ('cmp_lt', 'bool', (false, true), None),
            ('max', 'u1', (true, false), None), ('bit_or', 'u1', (true, one), None),
            ('bit_or', 'bool', (true, false), True), ('bit_and', 'bool', (true, false), False),
            ('xor', 'bool', (true, true), False), ('cmp_eq', 'bool', (true, true), True),
            ('cmp_neq', 'bool', (true, false), True), ('int_from_bool', 'u1', (true,), 1),
        ):
            with self.subTest(tag=tag, operands=operands):
                self.assertIs(integer_fold(tag, result_type, *operands), expected)

    def test_signed_truncating_division_overflow_is_not_folded(self):
        # Zig langref "@divTrunc": minInt / -1 overflows (Sema.zirDivTrunc adds addDivIntOverflowSafety).
        self.assertIsNone(integer_fold('div_trunc', 'i8', *typed_integers('i8', -128, -1)))
        self.assertEqual(integer_fold('div_trunc', 'i8', *typed_integers('i8', -127, -1)), 127)
        self.assertEqual(integer_fold('rem', 'i8', *typed_integers('i8', -7, 2)), -1)
        self.assertIsNone(integer_fold('div_trunc', 'u8', *typed_integers('u8', 512, 2)))

    def test_unsigned_division_folds_and_inexact_exact_division_has_no_value(self):
        for tag, numerator, denominator, expected in (
            ('div_exact', 24, 8, 3), ('div_exact', 25, 8, None), ('div_floor', 25, 8, 3),
            ('div_trunc', 25, 8, 3), ('rem', 25, 8, 1), ('mod', 24, 8, 0),
        ):
            with self.subTest(tag=tag, numerator=numerator, denominator=denominator):
                self.assertEqual(integer_fold(tag, 'usize', *typed_integers('usize', numerator, denominator)), expected)
        self.assertIsNone(integer_fold('div_exact', 'usize', *typed_integers('usize', 24, 0)))

    def test_saturating_arithmetic_clamps_to_the_result_type(self):
        # Zig langref "Saturating Arithmetic": +| and -| clamp to the result type's minimum and maximum.
        true = Operand('constant', True, 'bool')
        for tag, result_type, operands, expected in (
            ('add_sat', 'u8', typed_integers('u8', 200, 100), 255), ('add_sat', 'i8', typed_integers('i8', 100, 100), 127),
            ('add_sat', 'i8', typed_integers('i8', -100, -100), -128), ('sub_sat', 'u8', typed_integers('u8', 1, 2), 0),
            ('sub_sat', 'i8', typed_integers('i8', -100, 100), -128), ('add_sat', 'usize', typed_integers('usize', 2, 3), 5),
            ('sub_sat', 'i16', typed_integers('i16', -5, -7), 2), ('add_sat', 'u8', typed_integers('u8', 256, 0), None),
            ('add_sat', 'u1', (true, true), None),
        ):
            with self.subTest(tag=tag, result_type=result_type, operands=operands):
                self.assertEqual(integer_fold(tag, result_type, *operands), expected)

    def test_overflow_builtins_return_the_wrapped_value_and_the_exact_overflow_bit(self):
        # Zig langref "@addWithOverflow", "@subWithOverflow", "@mulWithOverflow": the result is
        # struct { T, u1 } holding the wrapped result and 1 exactly when the true result does not fit T.
        def fields(tag, result_type, *operands):
            checker = Checker({}, [], lambda _: '')
            state = State()
            node = Instruction('1', tag, '', [], operands=operands, result_type=result_type)
            checker.instruction(state, node, 'root', 1)
            return tuple(field.constant for field in state.env['1'].fields)

        for tag, operand_type, numbers, expected in (
            ('add_with_overflow', 'u8', (200, 100), (44, 1)), ('add_with_overflow', 'u8', (1, 2), (3, 0)),
            ('sub_with_overflow', 'u8', (0, 1), (255, 1)), ('sub_with_overflow', 'i8', (-128, 1), (127, 1)),
            ('mul_with_overflow', 'usize', (2**32, 2**32), (0, 1)), ('mul_with_overflow', 'i8', (-8, 16), (-128, 0)),
            ('mul_with_overflow', 'u64', (2**32 - 1, 2**32 + 1), (2**64 - 1, 0)),
            ('add_with_overflow', 'u8', (256, 0), (None, None)), ('shl_with_overflow', 'u8', (1, 3), (None, None)),
        ):
            with self.subTest(tag=tag, operand_type=operand_type, numbers=numbers):
                result_type = f'struct {{ {operand_type}, u1 }}'
                self.assertEqual(fields(tag, result_type, *typed_integers(operand_type, *numbers)), expected)
        true = Operand('constant', True, 'bool')
        self.assertEqual(fields('add_with_overflow', 'struct { u16, u1 }', *typed_integers('u8', 1, 2)), (None, None))
        self.assertEqual(fields('add_with_overflow', 'struct { u8, u1 }', *typed_integers('u8', 1)), (None, None))
        self.assertEqual(fields('add_with_overflow', 'struct { u1, u1 }', true, true), (None, None))
        self.assertEqual(fields('add_with_overflow', 'struct { u8, u1 }', Operand('unsupported', 'instruction')), (None, None))

        def math_mul(a, b):
            body = [Instruction('1', 'mul_with_overflow', '', [], operands=typed_integers('usize', a, b),
                                result_type='struct { usize, u1 }'),
                    Instruction('2', 'struct_field_val', '', [], operands=(Operand('ref', '1'), Operand('constant', 1, 'u32')),
                                result_type='u1'),
                    Instruction('3', 'cmp_neq', '', [], operands=(Operand('ref', '2'), Operand('constant', 0, 'u1')),
                                result_type='bool'),
                    Instruction('4', 'struct_field_val', '', [], operands=(Operand('ref', '1'), Operand('constant', 0, 'u32')),
                                result_type='usize')]
            checker = Checker({'mul': [Function('mul', [], body)]}, [], lambda _: '')
            checker.active = ['mul']
            state = State()
            for node in body:
                checker.instruction(state, node, 'mul', 1)
            return state.env['3'].constant, state.env['4'].constant

        self.assertEqual(math_mul(5, 2**62), (True, 2**62))
        self.assertEqual(math_mul(24, 16), (False, 384))

    def test_memcpy_alias_check_folds_only_for_provably_distinct_storage(self):
        # Sema.zirMemcpy (Zig 0.17.1 src/Sema.zig:24871-24878) guards @memcpy with
        # bit_or(cmp_gte(dest, src + len), cmp_gte(src, dest + len)) before calling panic.memcpyAlias.
        kinds = {'stack:copy:a#1': 'stack', 'stack:copy:a#2': 'stack', 'stack:copy:a#0': 'stack', 'stack:copy:d#2': 'stack',
                 'stack:copy/3:d#1': 'stack', 'stack:copy/9:e#1': 'stack', 'stack:cop:e#1': 'stack',
                 'heap:copy:b#1': 'heap', 'heap:copy:b#2': 'heap', 'heap:copy:b#0': 'heap', 'heap:copy:c#1': 'heap',
                 'global:table': 'global', 'global:other': 'global', 'global:literal-bytes#0': 'const',
                 'param:copy:2': 'param', 'param:copy:3': 'param', 'sqlite-row:copy:7#1': 'sqlite-row'}

        def check(dest, source, *, status=(), uncertain=(), first_base='2', second_base='1', second_length=None,
                  first_bound='ptr_add', first_compare='cmp_gte', user='bit_or', extra_use=False, frame='copy'):
            length = Operand('constant', 4, 'usize')
            def node(number, tag, result_type, *operands):
                return Instruction(str(number), tag, '', [], operands=operands, result_type=result_type)
            body = [node(0, 'arg', '[*]u32'), node(1, 'arg', '[*]u32'), node(2, 'arg', '[*]const u32'),
                    node(3, first_bound, '[*]const u32', Operand('ref', first_base), length),
                    node(4, 'ptr_add', '[*]u32', Operand('ref', second_base), second_length or length),
                    node(5, first_compare, 'bool', Operand('ref', '1'), Operand('ref', '3')),
                    node(6, 'cmp_gte', 'bool', Operand('ref', '2'), Operand('ref', '4')),
                    node(7, user, 'bool', Operand('ref', '5'), Operand('ref', '6'))]
            if extra_use:
                body.append(node(8, 'bool_not', 'bool', Operand('ref', '6')))
            checker = Checker({'copy': [Function('copy', [], body)]}, [], lambda _: '')
            checker.active = ['copy']
            state = State(env={'0': pointer('heap:copy:c#1'), '1': dest, '2': source}, kind=dict(kinds),
                          status={region: (1, 1) for region in status}, uncertain=set(uncertain))
            for instruction in body[3:]:
                checker.instruction(state, instruction, frame, 1)
            witnesses = [type(state.env[ref].constant).__name__ for ref in ('5', '6')]
            return state.env['7'].constant, witnesses

        def pointer(*regions, path=(), **fields):
            return Value(frozenset(Token(region, path, (1, 1)) for region in regions), **fields)

        stack, heap = pointer('stack:copy:a#1'), pointer('heap:copy:b#1')
        param, row, table = pointer('param:copy:2'), pointer('sqlite-row:copy:7#1'), pointer('global:table')
        literal = pointer('global:literal-bytes#0')
        self.assertEqual(check(stack, heap), (True, ['PointerOrder', 'PointerOrder']))
        for label, arguments, options in (
            ('heap into stack', (heap, stack), {}),
            ('two stack slots of one frame', (stack, pointer('stack:copy:d#2')), {}),
            ('stack slot of a caller frame', (stack, pointer('stack:copy/3:d#1')), {'frame': 'copy/3'}),
            ('two live heap allocations', (pointer('heap:copy:c#1'), heap), {}),
            ('fresh heap from caller storage', (heap, param), {}),
            ('fresh heap from external row bytes', (heap, row), {}),
            ('caller storage into fresh heap', (param, heap), {}),
            ('freed heap and a stack slot', (stack, heap), {'status': ('heap:copy:b#1',)}),
            ('possibly freed heap and a stack slot', (stack, heap), {'uncertain': ('heap:copy:b#1',)}),
            ('exited stack slot and heap', (pointer('stack:copy/9:e#1'), heap), {}),
            ('stack slot and a global', (stack, table), {}),
            ('heap and the literal bytes summary', (heap, literal), {}),
        ):
            with self.subTest(label):
                self.assertIs(check(*arguments, **options)[0], True)
        for label, arguments, options in (
            ('same region', (stack, pointer('stack:copy:a#1', path=(('elem', 8),))), {}),
            ('stack summary and heap', (pointer('stack:copy:a#0'), heap), {}),
            ('heap summary and caller storage', (pointer('heap:copy:b#0'), param), {}),
            ('heap summary and a heap allocation', (pointer('heap:copy:b#0'), pointer('heap:copy:c#1')), {}),
            ('literal bytes summary and caller storage', (literal, param), {}),
            ('two destination tokens', (pointer('stack:copy:a#1', 'heap:copy:c#1'), heap), {}),
            ('two source tokens', (stack, pointer('heap:copy:b#1', 'heap:copy:c#1')), {}),
            ('poisoned destination', (pointer('stack:copy:a#1', poison=True), heap), {}),
            ('poisoned source', (stack, pointer('heap:copy:b#1', poison=True)), {}),
            ('partially initialized source', (stack, pointer('heap:copy:b#1', initialization='partial')), {}),
            ('partially initialized destination', (pointer('stack:copy:a#1', initialization='partial'), heap), {}),
            ('unknown destination provenance', (Value(), heap), {}),
            ('unknown source provenance', (stack, Value()), {}),
            ('freed heap and another heap allocation', (pointer('heap:copy:c#1'), heap), {'status': ('heap:copy:b#1',)}),
            ('possibly freed heap and another heap allocation', (pointer('heap:copy:c#1'), heap), {'uncertain': ('heap:copy:b#1',)}),
            ('freed heap and caller storage', (heap, param), {'status': ('heap:copy:b#1',)}),
            ('heap and freed caller storage', (heap, param), {'status': ('param:copy:2',)}),
            ('heap and possibly freed row bytes', (heap, row), {'uncertain': ('sqlite-row:copy:7#1',)}),
            ('two caller regions', (param, pointer('param:copy:3')), {}),
            ('two globals', (table, pointer('global:other')), {}),
            ('stack slot and caller storage', (stack, param), {}),
            ('global and caller storage', (table, param), {}),
            ('unrecorded region', (pointer('heap:copy:z#1'), heap), {}),
            ('two generations of one heap site', (pointer('heap:copy:b#2'), heap), {}),
            ('two generations of one stack slot', (stack, pointer('stack:copy:a#2')), {}),
            ('stack slot of an exited frame', (pointer('stack:copy/9:e#1'), stack), {}),
            ('stack slot of a sibling frame', (stack, pointer('stack:cop:e#1')), {}),
            ('different lengths', (stack, heap), {'second_length': Operand('constant', 5, 'usize')}),
            ('first bound built from a third pointer', (stack, heap), {'first_base': '0'}),
            ('second bound built from the source', (stack, heap), {'second_base': '2'}),
            ('bound below the source', (stack, heap), {'first_bound': 'ptr_sub'}),
        ):
            with self.subTest(label):
                self.assertIsNone(check(*arguments, **options)[0])
        for label, options, witnesses in (('strict comparison', {'first_compare': 'cmp_gt'}, ['NoneType', 'NoneType']),
                                          ('conjunction', {'user': 'bit_and'}, ['NoneType', 'NoneType']),
                                          ('comparison with another user', {'extra_use': True}, ['PointerOrder', 'NoneType'])):
            with self.subTest(label):
                self.assertEqual(check(stack, heap, **options), (None, witnesses))

    def test_region_budget_counts_stack_slots_that_can_still_be_reached(self):
        from checker import Frame
        checker = Checker({}, [], lambda _: '')
        state = State(kind={f'stack:finished:{i}': 'stack' for i in range(4096)})
        returned = Value(frozenset({Token('stack:finished:1', (), (1, 1))}))
        state.callers.append(Frame({'0': returned}, {}))
        state.memory[('global:kept', ())] = aggregate((Value(origin=('stack:finished:2', ())),))
        node = Instruction('1', 'alloc', '', [], operands=(), result_type='*usize', source=SourceLocation('loop.zig', 1, 1))
        checker.instruction(state, node, 'caller', 1)
        self.assertFalse(checker.unproven)
        current = next(iter(state.env['1'].tokens)).region
        self.assertEqual(set(state.kind), {'stack:finished:1', 'stack:finished:2', current})
        full = State(kind={f'stack:live:{i}': 'stack' for i in range(4096)})
        full.memory.update({(region, ()): Value(constant=1) for region in full.kind})
        checker.instruction(full, node, 'caller', 1)
        self.assertIn('budget:regions', checker.unproven)

    def check_scoped_local(self, *, after_scope: bool) -> CheckResult:
        def ref(number: int) -> Operand:
            return Operand('ref', str(number))

        void = Operand('constant', None, 'void')
        def node(number: int, tag: str, line: int, operands: tuple[Operand, ...] = (),
                 result_type: str = 'void', arms: tuple[list[Instruction], ...] = ()) -> Instruction:
            return Instruction(str(number), tag, '', list(arms), operands=tuple(operands), result_type=result_type,
                               source=SourceLocation('scope.zig', line, 5))
        def read(number: int, line: int) -> list[Instruction]:
            return [node(number, 'load', line, (ref(0),), '*u8'), node(number + 1, 'load', line, (ref(number),), 'u8')]
        inner = [node(3, 'alloc', 11, result_type='*u8'), node(4, 'store_safe', 11, (ref(3), Operand('constant', 5, 'u8'))),
                 node(5, 'borrow', 12, (ref(3),), '*u8'), node(6, 'store_safe', 12, (ref(0), ref(5))),
                 *([] if after_scope else read(7, 13)),
                 node(9, 'lifetime_end', 14, (ref(3),)), node(10, 'br', 13, (ref(2), void), 'noreturn')]
        body = [node(0, 'alloc', 9, result_type='**u8'), node(2, 'block', 10, arms=(inner,)),
                *(read(11, 15) if after_scope else []),
                node(13, 'lifetime_end', 16, (ref(0),)), node(14, 'ret', 15, (void,), 'noreturn')]
        root = Function(ROOT_ID, [], body, 'root:scope.zig::main', 'scope.zig')
        return Checker({ROOT_ID: [root]}, [], lambda _: '').check(ROOT_ID)

    def test_lifetime_end_kills_the_scope_local_for_later_uses(self):
        valid = self.check_scoped_local(after_scope=False)
        self.assertEqual((valid['verdict'], valid['unproven']), ('accepted', []))
        invalid = self.check_scoped_local(after_scope=True)
        self.assertEqual(invalid['verdict'], 'rejected')
        [(rule, borrow, invalidated, use)] = invalid['violations']
        self.assertEqual((rule, borrow[:2], invalidated[:2], use[:2]), ('R1', (11, 5), (14, 5), (15, 5)))

    def test_lifetime_end_of_a_loop_local_spares_the_next_iteration(self):
        def ref(number: int) -> Operand:
            return Operand('ref', str(number))

        void = Operand('constant', None, 'void')
        def node(number: int, tag: str, operands: tuple[Operand, ...] = (),
                 result_type: str = 'void', arms: tuple[list[Instruction], ...] = ()) -> Instruction:
            return Instruction(str(number), tag, '', list(arms), operands=tuple(operands), result_type=result_type,
                               source=SourceLocation('loop.zig', number + 1, 5))
        iteration = [node(4, 'alloc', result_type='*u8'), node(5, 'store_safe', (ref(4), Operand('constant', 1, 'u8'))),
                     node(6, 'borrow', (ref(4),), '*u8'), node(7, 'load', (ref(6),), 'u8'),
                     node(8, 'lifetime_end', (ref(4),)), node(9, 'repeat', (ref(2),), 'noreturn')]
        loop = node(2, 'loop', arms=([node(10, 'load', (ref(0),), 'bool'),
                                      node(11, 'cond_br', (ref(10),), 'noreturn', arms=(iteration, [node(12, 'br', (ref(1), void), 'noreturn')]))],),
                    result_type='noreturn')
        body = [node(0, 'arg', result_type='*bool'), node(1, 'block', arms=([loop],)), node(13, 'ret', (void,), 'noreturn')]
        root = Function(ROOT_ID, [], body, 'root:loop.zig::run', 'loop.zig')
        result = Checker({ROOT_ID: [root]}, [], lambda _: '').check(ROOT_ID)
        self.assertEqual((result['verdict'], result['violations'], result['unproven']), ('accepted', [], []))

    def check_counted_split(self, effects: str) -> dict:
        # for (0..3) |_| { if (flag.*) A else B } over an allocation made before the loop and
        # released after it. A and B differ, so each iteration ends in two back-edge states.
        source = SourceLocation('split.zig', 2, 5)
        ref = lambda number: Operand('ref', str(number))
        void = Operand('constant', None, 'void')
        def node(number, tag, operands=(), result_type='void', arms=()):
            return Instruction(str(number), tag, '', list(arms), operands=tuple(operands), result_type=result_type, source=source)
        destroy = lambda number: node(number, 'call', (Operand('function', DESTROY_ID), ref(0), ref(11)))
        store = lambda number, value: node(number, 'store', (ref(11), Operand('constant', value, 'u8')))
        arms = {'valid': ([store(30, 1)], [store(31, 2)]),
                'double-free': ([destroy(30)], [store(31, 2)]),
                'use-after-free': ([node(32, 'load', (ref(11),), 'u8'), destroy(30)], [store(31, 2)])}[effects]
        taken, other = arms
        loop = node(21, 'loop', arms=([node(22, 'load', (ref(20),), 'usize'),
            node(23, 'block', arms=([node(24, 'bit_cast', (ref(22),), 'u64'),
                node(25, 'cmp_lt', (ref(24), Operand('constant', 3, 'u64')), 'bool'),
                node(26, 'cond_br', (ref(25),), arms=([node(27, 'load', (ref(1),), 'bool'),
                    node(28, 'cond_br', (ref(27),), arms=([*taken, node(33, 'br', (ref(23), void))],
                                                          [*other, node(34, 'br', (ref(23), void))]))],
                    [node(35, 'br', (ref(19), void))]))],)),
            node(36, 'add', (ref(22), Operand('constant', 1, 'usize')), 'usize'),
            node(37, 'store_safe', (ref(20), ref(36))), node(38, 'repeat', (ref(21),))],))
        failure = node(12, 'ret', (void,))
        body = [node(0, 'arg', result_type='mem.Allocator'), node(1, 'arg', result_type='*bool'),
                node(10, 'call', (Operand('function', CREATE_ID), ref(0)), 'error{OutOfMemory}!*u8'),
                node(11, 'try', (ref(10),), '*u8', arms=([failure],)),
                store(13, 0),
                node(20, 'alloc', result_type='*usize'), node(14, 'store_safe', (ref(20), Operand('constant', 0, 'usize'))),
                node(19, 'block', arms=([loop],)),
                *([destroy(40)] if effects == 'valid' else []),
                node(41, 'ret', (void,))]
        functions = {
            ROOT_ID: [Function(ROOT_ID, [], body, 'root:split.zig::split', 'split.zig')],
            CREATE_ID: [Function(CREATE_ID, [], create_body(), 'std:mem/Allocator.zig::@6009', 'mem/Allocator.zig', ALLOCATOR,
                                 target='x86_64-linux.5.10...7.2-musl')],
            DESTROY_ID: [Function(DESTROY_ID, [], destroy_body(), 'std:mem/Allocator.zig::@7141', 'mem/Allocator.zig', ALLOCATOR,
                                  target='x86_64-linux.5.10...7.2-musl')],
        }
        return Checker(functions, [], lambda _: '').check(ROOT_ID)

    def test_counted_loop_carries_every_back_edge_state(self):
        # Reproducer: a counted loop whose body branches ended on budget:loop after its first iteration.
        result = self.check_counted_split('valid')
        self.assertEqual(result['verdict'], 'accepted', result['unproven'])
        self.assertEqual(result['iterations'], 4)

    def test_counted_loop_finds_a_release_repeated_in_a_later_iteration(self):
        for effects, rule in (('double-free', 'R2'), ('use-after-free', 'R1')):
            with self.subTest(effects=effects):
                result = self.check_counted_split(effects)
                self.assertEqual(result['verdict'], 'rejected', result['unproven'])
                self.assertIn(rule, {violation[0] for violation in result['violations']})
                self.assertNotIn('budget:loop', result['unproven'])

    def check_row_loop(self, shape: str) -> Checker:
        # A function over two prepared statements: an optional first step, then
        # while (try stmt.step()) |row| { ... }, the reviewed sqlite-step contract creating a fresh row each time.
        errors = ('error{Abort,Auth,Busy,Canceled,CantOpen,Constraint,Corrupt,DeadlineExceeded,Format,Full,Internal,'
                  'Interrupted,IoFailed,Locked,Mismatch,Misuse,NoLargeFiles,NotADatabase,NotFound,OutOfMemory,Permission,'
                  'Protocol,Range,ReadOnly,Schema,Sql,TooBig,Unexpected}')
        source = SourceLocation('rows.zig', 1, 1)
        ref = lambda number: Operand('ref', str(number))
        void = Operand('constant', None, 'void')
        step_id, column_id = 'a' * 64, 'b' * 64
        def node(number, tag, operands=(), result_type='void', arms=()):
            return Instruction(str(number), tag, '', list(arms), operands=tuple(operands), result_type=result_type, source=source)
        def attempt(number, call, payload):
            return [call, node(number, 'try', (ref(call.number),), payload, arms=([
                node(number + 100, 'unwrap_errunion_err', (ref(call.number),), errors),
                node(number + 200, 'ret_safe', (ref(number + 100),))],))]
        def library(identity, name, signature):
            return bound(Function(identity, [], [], 'dep/sqlite:root.zig::@' + identity[:2], 'root.zig'), name, signature)
        step = lambda number, receiver: node(number, 'call', (Operand('function', step_id), ref(receiver)), errors + '!?root.Row')
        column = lambda number, row: node(number, 'call', (Operand('function', column_id), ref(row), Operand('constant', 0, 'usize')),
                                          errors + '!root.Value')
        # repeated: the first row and every loop row come from the same statement and are never read.
        # current: each loop row is read before the next step. stale: the row of the previous
        # iteration is read after the next step, which invalidated it (the first one, from the other
        # statement, stays valid, so only the second iteration reads a dead row).
        kept = [] if shape == 'repeated' else [node(8, 'store', (ref(2), ref(7)))]
        use = {'repeated': [], 'current': attempt(51, column(50, 44), 'root.Value'),
               'stale': [node(45, 'load', (ref(2),), 'root.Row'), *attempt(51, column(50, 45), 'root.Value')]}[shape]
        inner = [*attempt(41, step(40, 0), '?root.Row'), node(42, 'is_non_null', (ref(41),), 'bool'),
                 node(43, 'cond_br', (ref(42),), arms=([node(44, 'optional_payload', (ref(41),), 'root.Row'), *use,
                                                        *([node(52, 'store', (ref(2), ref(44)))] if kept else []),
                                                        node(53, 'br', (ref(32), void))],
                                                       [node(54, 'br', (ref(30), void))]))]
        body = [node(0, 'arg', result_type='*root.Statement'), node(1, 'arg', result_type='*root.Statement'),
                node(2, 'alloc', result_type='*root.Row'),
                *attempt(4, step(3, 0 if shape == 'repeated' else 1), '?root.Row'),
                node(5, 'is_non_null', (ref(4),), 'bool'),
                node(6, 'cond_br', (ref(5),), arms=([node(7, 'optional_payload', (ref(4),), 'root.Row'), *kept],
                                                     [node(9, 'ret_safe', (void,))])),
                node(30, 'block', arms=([node(31, 'loop', arms=([node(32, 'block', arms=(inner,)), node(60, 'repeat', (ref(31),))],))],)),
                node(70, 'ret_safe', (void,))]
        root = Function('rows', [], body, 'root:rows.zig::rows', 'rows.zig')
        checker = Checker({'rows': [root], step_id: [library(step_id, 'root.Statement.step', f'fn (*root.Statement) {errors}!?root.Row')],
                           column_id: [library(column_id, 'root.Row.column', f'fn (root.Row, usize) {errors}!root.Value')]},
                          [], lambda _: '')
        state = State(kind={'conn': 'sqlite-connection', 'stmt': 'sqlite-statement', 'other': 'sqlite-statement',
                            'slot': 'stack', 'other-slot': 'stack'},
                      owner={'stmt': frozenset({'conn'}), 'other': frozenset({'conn'})})
        connection = Value(frozenset({Token('conn', (), (1, 1))}))
        slots = []
        for slot, handle in (('slot', 'stmt'), ('other-slot', 'other')):
            address = Value(frozenset({Token(slot, (), (1, 1))}))
            checker.memory_store(state, address, aggregate((connection, Value(frozenset({Token(handle, (), (1, 1))})))), definite=True)
            slots.append(address)
        checker.active = ['rows']
        checker.function(root, state, slots, 'rows')
        return checker

    def test_row_loop_exits_settle_when_expired_rows_are_collected(self):
        # Reproducer: the exits of a row loop alternated between three and four states because
        # expired rows were collected only when duplicates pushed the count past the bound.
        for shape in ('repeated', 'current'):
            with self.subTest(shape=shape):
                checker = self.check_row_loop(shape)
                self.assertFalse(checker.unproven)
                self.assertFalse(checker.violations)

    def test_row_loop_reading_the_previous_row_after_the_next_step_is_rejected(self):
        checker = self.check_row_loop('stale')
        self.assertEqual({violation[0] for violation in checker.violations}, {'R1'})
        self.assertNotIn('budget:loop', checker.unproven)

    def test_alternative_bound_counts_distinct_states(self):
        checker = Checker({}, [], lambda _: '', alternatives=2)
        site = 'sqlite-row:step'
        expired = State(kind={site + '#1': 'sqlite-row'}, owner={site + '#1': frozenset({'stmt'})},
                        status={site + '#1': (2, 3)}, generation={site: 1})
        other = State(env={'0': Value(constant=1)})
        kept = checker.select([expired, clone_state(expired), clone_state(expired), other], 'exit')
        self.assertEqual(len(kept), 2)
        self.assertIn(site + '#1', kept[0].kind)
        self.assertEqual(len(checker.select([*kept, clone_state(kept[0])], 'exit')), 2)
        self.assertIn(site + '#1', kept[0].kind)

    def test_counted_loop_preserves_the_exit_counter_and_executes_its_body(self):
        loc = SourceLocation('count.zig', 1, 1)
        ref = lambda number: Operand('ref', str(number))
        integer = lambda value: Operand('constant', value, 'usize')
        def node(number, tag, operands=(), result_type='void', arms=()):
            return Instruction(str(number), tag, '', list(arms), operands=tuple(operands),
                               result_type=result_type, source=loc)
        for start, limit, fallible in ((0, 49, False), (3, 2, False), (0, 49, True)):
            with self.subTest(start=start, limit=limit, fallible=fallible):
                effects = [node(11, 'store_safe', (ref(1), ref(6))), node(12, 'br', (ref(7),))]
                if fallible:
                    failure = [node(21, 'wrap_errunion_err', (Operand('error', 'OutOfMemory'),)),
                               node(22, 'ret_safe', (ref(21),))]
                    effects = [node(20, 'cond_br', (Operand('constant', None, 'bool'),), arms=(failure, effects))]
                loop = node(5, 'loop', arms=([node(6, 'load', (ref(0),), 'usize'),
                    node(7, 'block', arms=([node(8, 'bit_cast', (ref(6),), 'u64'),
                        node(9, 'cmp_lt', (ref(8), Operand('constant', limit, 'u64')), 'bool'),
                        node(10, 'cond_br', (ref(9),), arms=(
                            effects, [node(13, 'br', (ref(4),))]))],)),
                    node(14, 'add', (ref(6), integer(1)), 'usize'),
                    node(15, 'store_safe', (ref(0), ref(14))), node(16, 'repeat', (ref(5),))],))
                body = [node(0, 'alloc', result_type='*usize'), node(1, 'alloc', result_type='*usize'),
                        node(2, 'store_safe', (ref(0), integer(start))), node(3, 'store_safe', (ref(1), integer(71))),
                        node(4, 'block', arms=([loop],)), node(17, 'load', (ref(1),), 'usize'),
                        node(18, 'ret_safe', (ref(17),))]
                function = Function('count', [], body, 'root:count.zig::count')
                checker = Checker({'count': [function]}, [], lambda _: '', corpus=CorpusCapability('x'))
                checker.active = ['count']
                normal, errors = checker.function(function, State(), [], 'count')
                self.assertEqual(bool(errors), fallible)
                self.assertEqual({value.constant for _, value in normal}, {limit - 1 if start < limit else 71})
                self.assertFalse(checker.unproven)

    def test_counted_chunk_teardown_frees_each_exact_slice(self):
        loc = SourceLocation('intern.zig', 1, 1)
        ref = lambda number: Operand('ref', str(number))
        integer = lambda value: Operand('constant', value, 'usize')
        def node(number, tag, operands=(), result_type='void', arms=()):
            return Instruction(str(number), tag, '', list(arms), operands=tuple(operands),
                               result_type=result_type, source=loc)
        free_id = 'b' * 64
        loop = node(16, 'loop', arms=([node(17, 'load', (ref(8),), 'usize'),
            node(18, 'block', arms=([node(19, 'bit_cast', (ref(17),), 'u64'),
                node(20, 'bit_cast', (ref(14),), 'u64'),
                node(21, 'cmp_lt', (ref(19), ref(20)), 'bool'),
                node(34, 'cond_br', (ref(21),), arms=([
                    node(22, 'slice_elem_val', (ref(13), ref(17)), 'intern.Pool.Chunk'),
                    node(23, 'alloc', result_type='*intern.Pool.Chunk'),
                    node(24, 'store_safe', (ref(23), ref(22))),
                    node(28, 'struct_field_ptr_index_0', (ref(23),), '*[]u8'),
                    node(29, 'load', (ref(28),), '[]u8'),
                    node(31, 'call', (Operand('function', free_id), ref(26), ref(29))),
                    node(32, 'br', (ref(18),))], [node(33, 'br', (ref(15),))]))],)),
            node(35, 'add', (ref(17), integer(1)), 'usize'),
            node(36, 'store_safe', (ref(8), ref(35))), node(37, 'repeat', (ref(16),))],))
        body = [node(13, 'arg', result_type='[]intern.Pool.Chunk'), node(26, 'arg', result_type='mem.Allocator'),
                node(8, 'alloc', result_type='*usize'), node(9, 'store_safe', (ref(8), integer(0))),
                node(14, 'slice_len', (ref(13),), 'usize'), node(15, 'block', arms=([loop],)),
                node(38, 'ret_safe', (Operand('constant', None, 'void'),))]
        function = Function('pool', [], body, declaration='dep/stdx:intern.zig::@3667')
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate):
                checker = Checker({'pool': [function], **free_functions(free_id, '[]u8'), **debug_provider_functions('f' * 64)},
                                  [], lambda _: '', corpus=CorpusCapability('x', intern_pool=True))
                checker.active = ['pool']
                allocator = debug_allocator_handle()
                allocations = {f'heap:payload#{i}': 4 if i <= 2 else 8 for i in range(1, 5)}
                state = State(kind={'heap:chunks': 'heap', 'stack:gpa': 'stack', **dict.fromkeys(allocations, 'heap')},
                              owner=dict.fromkeys(allocations, frozenset({'stack:gpa'})),
                              extent={'heap:chunks': 'many', **dict.fromkeys(allocations, 'many')},
                              allocation_lengths={'heap:chunks': 48, **allocations}, generation={'heap:payload': 4},
                              allocation_providers=dict.fromkeys(allocations, allocation_provider(allocator)),
                              reviewed_backings={'stack:gpa'})
                for label, region in (('survivor', 'heap:payload#1'), ('released', 'heap:payload#2')):
                    state.memory[('global:' + label, ())] = Value(frozenset({Token(region, (), (1, 1))}))
                second = 'heap:payload#2' if duplicate else 'heap:payload#3'
                for index, region in enumerate(('heap:payload#2', second)):
                    slot = Value(frozenset({Token('heap:chunks', (('elem', index),), (1, 1))}))
                    payload = Value(frozenset({Token(region, (), (1, 1))}), length=allocations[region])
                    checker.memory_store(state, slot, aggregate((payload, Value(constant=0))))
                chunks = Value(frozenset({Token('heap:chunks', (), (1, 1))}), length=2)
                normal, errors = checker.function(function, state, [chunks, allocator], 'pool')
                self.assertFalse(errors)
                self.assertEqual(len(normal), 1)
                final = normal[0][0]
                self.assertEqual(any(rule == 'R2' for rule, *_ in checker.violations), duplicate)
                before = set(checker.violations)
                checker.use(final, final.memory[('global:survivor', ())])
                self.assertEqual(checker.violations, before)
                checker.use(final, final.memory[('global:released', ())])
                self.assertTrue(any(rule == 'R1' for rule, *_ in checker.violations))
                self.assertEqual('heap:payload#3' in final.status, not duplicate)
                self.assertFalse(checker.unproven)

    def test_chunk_element_value_requires_exact_bounds_and_unambiguous_base(self):
        checker = Checker({}, [], lambda _: '', corpus=CorpusCapability('x', intern_pool=True))
        loc = SourceLocation('intern.zig', 1, 1)
        node = Instruction('2', 'slice_elem_val', '', [], operands=(Operand('ref', '0'), Operand('ref', '1')),
                           result_type='intern.Pool.Chunk', source=loc)
        for mode in ('out-of-bounds', 'unknown-index', 'multiple-bases', 'wildcard'):
            with self.subTest(mode=mode):
                tokens = {Token('heap:chunks', (), (1, 1))}
                if mode == 'multiple-bases':
                    tokens.add(Token('heap:other', (), (1, 1)))
                state = State(env={'0': Value(frozenset(tokens), length=1),
                                   '1': Value(constant=1 if mode == 'out-of-bounds' else None if mode == 'unknown-index' else 0)},
                              kind={'heap:chunks': 'heap', 'heap:other': 'heap'},
                              extent={'heap:chunks': 'many'}, allocation_lengths={'heap:chunks': 24})
                checker.memory_store(state, Value(frozenset({Token('heap:chunks', (('elem', 0),), (1, 1))})), aggregate((Value(),)))
                if mode == 'wildcard':
                    checker.memory_store(state, Value(frozenset({Token('heap:chunks', (('elem', '?'),), (1, 1))})), aggregate((Value(),)))
                checker.unproven.clear()
                checker.instruction(state, node, 'root', 1)
                self.assertIn('slice-element-bounds', checker.unproven)
                self.assertTrue(state.env['2'].poison)

    def test_tracked_slice_element_value_loads_without_corpus_permission(self):
        checker = Checker({}, [], lambda _: '', corpus=None)
        loc = SourceLocation('pool.zig', 1, 1)
        node = Instruction('2', 'slice_elem_val', '', [], operands=(Operand('ref', '0'), Operand('ref', '1')),
                           result_type='CustomEntry', source=loc)
        payload = Value(frozenset({Token('heap:payload', (), (3, 1))}), length=16)
        state = State(env={'0': Value(frozenset({Token('heap:entries', (), (1, 1))}), length=1),
                           '1': Value(constant=0)},
                      kind={'heap:entries': 'heap', 'heap:payload': 'heap'},
                      extent={'heap:entries': 'many'}, allocation_lengths={'heap:entries': 64})
        state.memory[('heap:entries', (('elem', '?'),))] = Value()
        checker.memory_store(state, Value(frozenset({Token('heap:entries', (('elem', 0),), (1, 1))})),
                             aggregate((payload, Value(constant=0))))
        checker.instruction(state, node, 'root', 1)
        self.assertFalse(checker.unproven)
        self.assertFalse(state.env['2'].poison)
        self.assertEqual(state.env['2'].fields[0].tokens, payload.tokens)

    def test_pointer_field_getter_requires_contents_and_checks_callers(self):
        source = SourceLocation('getter.zig', 1, 1)
        ref = lambda index: Operand('ref', str(index))
        def node(index, tag, operands=(), result_type=None):
            return Instruction(str(index), tag, '', [], operands=tuple(operands), source=source, result_type=result_type)
        getter = Function('getter', [], [
            node(0, 'arg', result_type='*const Map'),
            node(1, 'struct_field_ptr_index_0', (ref(0),), '**u8'),
            node(2, 'load', (ref(1),), '*u8'),
            node(3, 'ret_safe', (ref(2),)),
        ], 'root:getter.zig::Map.getPtr', 'getter.zig')
        checker = Checker({'getter': [getter]}, [], lambda _: '')
        result = checker.check('getter')
        self.assertEqual(result['verdict'], 'accepted')
        self.assertIn(('pointer-content', 'param:getter:0', (('field', 0),), ()), result['requirements'])

        for content, dead, expected in (('live', False, 'accepted'), ('live', True, 'rejected'),
                                         ('undefined', False, 'unproven'), ('missing', False, 'unproven')):
            with self.subTest(content=content, dead=dead):
                caller = State(kind={'map': 'stack', 'payload': 'heap'})
                map_pointer = Value(frozenset({Token('map', (), (1, 1))}))
                payload = Value(frozenset({Token('payload', (), (2, 1))}))
                if content != 'missing':
                    value = payload if content == 'live' else Value(poison=True, initialization='partial')
                    checker.memory_store(caller, map_pointer, aggregate((value,)))
                if dead:
                    caller.status['payload'] = (3, 1)
                checker.unproven.clear()
                checker.violations.clear()
                checker.active = ['caller']
                call = node(4, 'call', (Operand('function', 'getter'),), '*u8')
                outcomes = checker.call(caller, call, [map_pointer], 'getter', 'caller')
                for exit_state, returned in outcomes:
                    checker.use(exit_state, returned)
                verdict = 'rejected' if checker.violations else 'unproven' if checker.unproven else 'accepted'
                self.assertEqual(verdict, expected)

    def test_conditional_pointer_return_rejects_unknown_mutation_and_derived_returns(self):
        source = SourceLocation('getter.zig', 1, 1)
        ref = lambda index: Operand('ref', str(index))
        def node(index, tag, operands=(), result_type=None):
            return Instruction(str(index), tag, '', [], operands=tuple(operands), source=source, result_type=result_type)
        prefix = [node(0, 'arg', result_type='*const Map'),
                  node(1, 'struct_field_ptr_index_0', (ref(0),), '**u8'),
                  node(2, 'load', (ref(1),), '*u8')]
        for middle, returned in (([node(4, 'assembly')], ref(2)),
                                  ([node(4, 'ptr_cast', (ref(2),), '*u16')], ref(4))):
            fn = Function('getter', [], prefix + middle + [node(3, 'ret_safe', (returned,))],
                          'root:getter.zig::Map.getPtr', 'getter.zig')
            self.assertEqual(Checker({'getter': [fn]}, [], lambda _: '').check('getter')['verdict'], 'unproven')
        undefined = Operand('undefined', None, '*u8')
        overwrite = node(4, 'store', (ref(1), undefined))
        fn = Function('getter', [], prefix[:2] + [overwrite] + prefix[2:] + [node(3, 'ret_safe', (ref(2),))],
                      'root:getter.zig::Map.getPtr', 'getter.zig')
        self.assertEqual(Checker({'getter': [fn]}, [], lambda _: '').check('getter')['verdict'], 'unproven')

    def test_fixed_array_slice_tracks_live_backing_and_bounds(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'old': 'heap', 'new': 'heap'})
        ref = lambda index: Operand('ref', str(index))
        def run(index, tag, operands=(), result_type=None):
            node = Instruction(str(index), tag, '', [], operands=tuple(operands), result_type=result_type,
                               source=SourceLocation('slice.zig', index + 1, 1))
            checker.instruction(state, node, 'slice', 1)
            return state.env[str(index)]

        state.env['90'] = Value(frozenset({Token('old', (), (1, 1))}))
        state.env['91'] = Value(frozenset({Token('new', (), (2, 1))}))
        run(0, 'aggregate_init', (ref(90),), '[1]*u8')
        run(1, 'alloc', result_type='*[1]*u8')
        run(2, 'store', (ref(1), ref(0)))
        run(3, 'ptr_cast', (ref(1),), '*const [1]*u8')
        run(4, 'array_to_slice', (ref(3),), '[]const *u8')
        run(5, 'alloc', result_type='*[]const *u8')
        run(6, 'store', (ref(5), ref(4)))
        run(7, 'load', (ref(5),), '[]const *u8')
        self.assertEqual(run(8, 'slice_len', (ref(7),), 'usize').constant, 1)
        zero = Operand('constant', 0, 'usize')
        run(9, 'slice_elem_ptr', (ref(7), zero), '*const *u8')
        self.assertEqual(run(10, 'load', (ref(9),), '*u8').tokens, state.env['90'].tokens)
        state.status['old'] = (20, 1)
        checker.use(state, state.env['10'])
        self.assertEqual({violation[0] for violation in checker.violations}, {'R1'})
        checker.violations.clear()
        run(11, 'ptr_elem_ptr', (ref(1), zero), '**u8')
        run(12, 'store', (ref(11), ref(91)))
        updated = run(13, 'load', (ref(9),), '*u8')
        checker.use(state, updated)
        self.assertEqual(updated.tokens, state.env['91'].tokens)
        self.assertFalse(checker.violations)
        self.assertFalse(checker.unproven)
        for index in (Operand('constant', 1, 'usize'), ref(92)):
            with self.subTest(index=index):
                checker.unproven.clear()
                run(14, 'slice_elem_ptr', (ref(7), index), '*const *u8')
                self.assertIn('array-slice-bounds', checker.unproven)

    def test_projected_array_slice_fails_closed(self):
        checker = Checker({}, [], lambda _: '')
        state = State(env={'0': Value(frozenset({Token('stack:main:0', (('field', 0),), (1, 1))}), array=(1, '*u8', 'pointer'))})
        node = Instruction('1', 'array_to_slice', '', [], operands=(Operand('ref', '0'),), result_type='[]const *u8')
        checker.instruction(state, node, 'main', 1)
        checker.use(state, state.env['1'])
        self.assertIn('unknown-provenance', checker.unproven)

    def test_array_pointer_casts_and_origins_fail_closed(self):
        checker = Checker({}, [], lambda _: '')
        state = State()
        def run(index, tag, operands=(), result_type=None):
            checker.instruction(state, Instruction(str(index), tag, '', [], operands=tuple(operands),
                result_type=result_type, source=SourceLocation('slice.zig', index + 1, 1)), 'main', 1)
            return state.env[str(index)]
        ref = lambda index: Operand('ref', str(index))
        pointer = run(0, 'alloc', result_type='*[0]u8')
        cast = run(1, 'ptr_cast', (ref(0),), '*u8')
        checker.free(state, cast, Value(), 'one', (3, 1))
        self.assertEqual({violation[0] for violation in checker.violations}, {'R2'})
        self.assertEqual(pointer.length, 'unknown')
        run(2, 'ptr_cast', (ref(1),), '*const [0]u8')
        checker.use(state, run(3, 'array_to_slice', (ref(2),), '[]const u8'))
        self.assertIn('unknown-provenance', checker.unproven)
        checker.unproven.clear()
        state.env['4'] = Value(frozenset({Token('global:other', (), (1, 1))}), array=(0, 'u8', 'pointer'))
        checker.use(state, run(5, 'array_to_slice', (ref(4),), '[]const u8'))
        self.assertIn('unknown-provenance', checker.unproven)
        checker.unproven.clear()
        state.env['6'] = union([pointer, state.env['4']])
        checker.use(state, run(7, 'array_to_slice', (ref(6),), '[]const u8'))
        self.assertIn('unknown-provenance', checker.unproven)

    def check_allocation(self, *, stale: bool, through_slot: bool = False,
                         inline_block: bool = False, declaration_digest: str | None = None, destroy_type: str = '*u8',
                         backing_digest: str = PAGE_ALLOCATOR_SOURCE, backing_table: str = PAGE_TABLE,
                         stack_free: bool = False, walked: bool = False, definer_change: str | None = None):
        void = Operand('constant', None, 'void')
        zero = Operand('constant', 0, 'u8')

        def instruction(index, tag, operands=(), *, arms=None, result_type=None, source=None):
            return Instruction(str(index), tag, '', arms or [], operands=tuple(operands),
                               source=source or SourceLocation('pair.zig', index + 1, 5),
                               result_type=result_type)

        def ref(index):
            return Operand('ref', str(index))

        allocation_type = 'error{OutOfMemory}!*u8'
        before_release = [
            instruction(8, 'alloc', result_type='**u8'),
            instruction(9, 'store', (ref(8), ref(3))),
        ] if through_slot else []
        loads = [instruction(10, 'load', (ref(8),), result_type='*u8')] if through_slot else []
        loads.append(instruction(6, 'load', (ref(10 if through_slot else 3),), result_type='u8'))
        release = instruction(5, 'call', (Operand('function', DESTROY_ID), ref(0), ref(3)),
                              result_type='void', source=SourceLocation('release.zig', 9, 14, 9, 22,
                                  inline_calls=(SourceSpan('pair.zig', 10, 3, 10, 11),), cleanup=True))
        if inline_block:
            release = instruction(11, 'dbg_inline_block', arms=[[
                release, instruction(12, 'br', (ref(11), void)),
            ]], result_type='void')
        body = [
            instruction(13, 'alloc', result_type=DEBUG_ALLOCATOR_RECEIVER),
            instruction(0, 'call', (Operand('function', CONSTRUCTOR_ID), ref(13)), result_type='mem.Allocator'),
            instruction(1, 'call', (Operand('function', CREATE_ID), ref(0)), result_type=allocation_type),
            instruction(3, 'try', (ref(1),), arms=[[instruction(2, 'ret_safe', (zero,))]], result_type='*u8'),
            instruction(4, 'store', (ref(3), zero)),
            *before_release,
            *((release, *loads) if stale else (*loads, release)),
            instruction(7, 'ret_safe', (void,)),
        ]
        if stack_free:
            body = [
                instruction(13, 'alloc', result_type=DEBUG_ALLOCATOR_RECEIVER),
                instruction(0, 'call', (Operand('function', CONSTRUCTOR_ID), ref(13)), result_type='mem.Allocator'),
                instruction(15, 'alloc', result_type='*u8'),
                instruction(16, 'store_safe', (ref(15), zero)),
                *([instruction(17, 'dbg_stmt')] if walked else []),
                instruction(5, 'call', (Operand('function', DESTROY_ID), ref(0), ref(15)), result_type='void'),
                instruction(7, 'ret_safe', (void,)),
            ]

        def encode(node):
            operands = []
            assert node.operands is not None
            for operand in node.operands:
                value = int(operand.value) if operand.kind == 'ref' else operand.value
                record = {operand.kind: value}
                if isinstance(value, FunctionTable):
                    record = {'function_table': [{'function': field.target, 'type': field.pointer_type} for field in value.fields]}
                if operand.kind == 'error_union_error':
                    record = {'error_union': {'error': value}}
                if operand.type_name is not None:
                    record['type'] = operand.type_name
                operands.append(record)
            source = dataclasses.asdict(node.source)
            inline_calls = source.pop('inline_calls')
            cleanup = source.pop('cleanup')
            source = {key: value for key, value in source.items() if value is not None}
            if inline_calls or cleanup:
                source['context'] = {'inline_calls': inline_calls, 'cleanup': cleanup}
            return {'index': int(node.number), 'tag': node.tag, 'operands': operands,
                    'arms': [[encode(child) for child in arm] for arm in node.arms],
                    'result_type': node.result_type, 'source': source, 'origin': node.origin}

        allocator_arg = encode(instruction(0, 'arg', result_type='mem.Allocator'))
        unsupported = encode(instruction(2, 'unparsed', (Operand('unsupported', 'callee body'),)))
        records = [
            {'kind': 'header', 'schema': 'zig-ownership-export', 'version': 9,
             'compiler_build_id': 'a' * 64, 'inputs_sha256': 'b' * 64,
             'target': 'x86_64-linux.5.10...7.2-musl', 'optimize': 'Debug', 'strip': False},
            {'kind': 'func', 'id': ROOT_ID, 'decl': 'root:pair.zig::main', 'file': 'pair.zig',
             'body': [encode(node) for node in body]},
            {'kind': 'func', 'id': CREATE_ID, 'decl': 'std:mem/Allocator.zig::@6009',
             'file': 'mem/Allocator.zig', 'body': [encode(node) for node in create_body()], 'source_digest': ALLOCATOR},
            {'kind': 'func', 'id': DESTROY_ID, 'decl': 'std:mem/Allocator.zig::@7141',
             'file': 'mem/Allocator.zig', 'body': [encode(node) for node in destroy_body(destroy_type, {'*u8': 1, '*u16': 2}[destroy_type])],
             'source_digest': ALLOCATOR},
        ]
        records[1]['body'].insert(1, {
            'index': 14, 'tag': 'store_safe', 'operands': [
                {'ref': 13},
                {'type': DEBUG_ALLOCATOR_RECEIVER[1:], 'aggregate': [
                    {'type': 'mem.Allocator', 'aggregate': [
                        {'type': '*anyopaque', 'undefined': True},
                        {'type': '*const mem.Allocator.VTable', 'static_address': backing_table}]}]}],
            'arms': [], 'result_type': 'void', 'source': {'file': 'pair.zig', 'line': 1, 'column': 1}, 'origin': None})
        records.append({'kind': 'func', 'id': 'b' * 64, 'decl': 'std:heap/PageAllocator.zig::@6715',
                        'file': 'heap/PageAllocator.zig', 'source_digest': backing_digest,
                        'body': [unsupported]})
        for record in records[1:]:
            record['binding'] = None
        create = DefinitionBinding('mem.Allocator.create', 'fn (mem.Allocator) error{OutOfMemory}!*u8',
                                   '5449641ac9c4dec6cfa1c53d8ce5dc781825049491a583c74c8f36d3d1e5ee0a')
        destroy = DefinitionBinding('mem.Allocator.destroy', f'fn (mem.Allocator, {destroy_type}) void',
                                    'b6f8fd116b3ba5b625ac13a68cfb35b7afa4c496daba81bd588333d778961904')
        for record, binding in ((records[2], create), (records[3], destroy)):
            record['binding'] = {'qualified_name': binding.qualified_name, 'signature': binding.signature,
                                 'declaration_sha256': declaration_digest or binding.declaration_sha256}
        for name, (function,) in debug_provider_functions(CONSTRUCTOR_ID).items():
            records.append({'kind': 'func', 'id': name, 'decl': function.declaration, 'file': function.source_file,
                            'binding': dataclasses.asdict(function.binding) if function.binding else None,
                            'source_digest': function.source_digest, 'body': [encode(node) for node in function.body]})
        definer, = (record for record in records if record.get('id') == CONSTRUCTOR_ID)
        if definer_change == 'declaration_sha256':
            definer['binding'] = dict(definer['binding'], declaration_sha256='f' * 64)
        elif definer_change == 'source_digest':
            definer['source_digest'] = 'f' * 64
        data = ''.join(json.dumps(record) + '\n' for record in records).encode()
        footer = {'kind': 'complete', 'functions': len(records) - 1, 'sha256': hashlib.sha256(data).hexdigest()}
        data += (json.dumps(footer) + '\n').encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ownership.jsonl'
            path.write_bytes(data)
            functions, digest = read_export(path)
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        return Checker(functions, [], lambda _: '').check(ROOT_ID)

    def test_arena_origins_prove_only_uncopied_receivers(self):
        def fn(offset, parameters, method, result):
            args = [Instruction(str(i), 'arg', '', [], result_type=parameter, operands=()) for i, parameter in enumerate(parameters)]
            return [bound(Function(str(offset), [], args, f'std:heap/ArenaAllocator.zig::@{offset}', 'heap/ArenaAllocator.zig'),
                          'heap.ArenaAllocator.' + method, f'fn ({", ".join(parameters)}) {result}')]
        table_type = '*const mem.Allocator.VTable'
        table = Operand('function_table', FunctionTable(table_type, tuple(
            FunctionPointer(f'arena.{index}', pointer_type) for index, pointer_type in enumerate((VTABLE_ALLOC, VTABLE_RESIZE, VTABLE_REMAP, VTABLE_FREE)))),
            table_type)
        handle_body = [allocator_node(0, 'arg', '*heap.ArenaAllocator'), allocator_node(1, 'ret_ptr', '*mem.Allocator'),
                       allocator_node(2, 'struct_field_ptr_index_0', '**anyopaque', Operand('ref', '1')),
                       allocator_node(3, 'ptr_cast', '*anyopaque', Operand('ref', '0')),
                       allocator_node(4, 'store_safe', 'void', Operand('ref', '2'), Operand('ref', '3')),
                       allocator_node(5, 'struct_field_ptr_index_1', '*' + table_type, Operand('ref', '1')),
                       allocator_node(6, 'store_safe', 'void', Operand('ref', '5'), table),
                       allocator_node(7, 'ret_load', 'noreturn', Operand('ref', '1'))]
        functions = {'init': fn(1294, ('mem.Allocator',), 'init', 'heap.ArenaAllocator'),
                     'handle': [bound(Function('handle', [], handle_body, 'std:heap/ArenaAllocator.zig::@1050', 'heap/ArenaAllocator.zig'),
                                      'heap.ArenaAllocator.allocator', 'fn (*heap.ArenaAllocator) mem.Allocator')],
                     'deinit': fn(1422, ('heap.ArenaAllocator',), 'deinit', 'void'),
                     'reset': fn(3876, ('*heap.ArenaAllocator', 'heap.ArenaAllocator.ResetMode'), 'reset', 'bool'),
                     'create': [Function('create', [], create_body(), 'std:mem/Allocator.zig::@6009', 'mem/Allocator.zig',
                                         ALLOCATOR, target='x86_64-linux.5.10...7.2-musl')]}
        def node(number, result):
            return Instruction(str(number), 'call', '', [], operands=(), result_type=result)
        def setup():
            checker = Checker(functions, [], lambda _: '')
            state = State()
            original = Value(frozenset({Token('stack:original', (), (1, 1))}))
            copy = Value(frozenset({Token('stack:copy', (), (1, 1))}))
            state.kind.update({'stack:original': 'stack', 'stack:copy': 'stack', 'heap:original': 'heap'})
            state.owner['heap:original'] = frozenset({'stack:original'})
            arena = checker.call(state, node(1, 'heap.ArenaAllocator'), [Value()], 'init', 'frame')[0][1]
            checker.memory_store(state, original, arena)
            return checker, state, original, copy
        for effect in ('deinit', 'reset'):
            for copied in (False, True):
                with self.subTest(effect=effect, copied=copied):
                    checker, state, original, copy = setup()
                    if copied:
                        checker.memory_store(state, copy, checker.memory_load(state, original))
                        state.kind['heap:copy'] = 'heap'
                        state.owner['heap:copy'] = frozenset({'stack:copy'})
                    receiver = checker.memory_load(state, original) if effect == 'deinit' else original
                    checker.call(state, node(2, 'void' if effect == 'deinit' else 'bool'), [receiver], effect, 'frame')
                    self.assertEqual('arena-origin' in checker.unproven, copied)
                    self.assertIn('heap:original', state.status)
                    self.assertEqual('heap:original' in state.uncertain, copied)
        checker, state, original, copy = setup()
        checker.memory_store(state, copy, checker.memory_load(state, original))
        state.kind['heap:copy'] = 'heap'
        state.owner['heap:copy'] = frozenset({'stack:copy'})
        copied_receiver = checker.memory_load(state, copy)
        checker.call(state, node(2, 'void'), [copied_receiver], 'deinit', 'frame')
        self.assertIn('arena-origin', checker.unproven)
        self.assertIn('heap:copy', state.uncertain)
        checker, state, original, _ = setup()
        checker.active.append('root')
        checker.call(state, node(3, 'void'), [original], None, 'frame')
        checker.active.pop()
        checker.call(state, node(2, 'void'), [checker.memory_load(state, original)], 'deinit', 'frame')
        self.assertIn('arena-origin', checker.unproven)
        checker, state, original, copy = setup()
        checker.memory_store(state, copy, checker.memory_load(state, original))
        allocator = checker.call(state, node(3, 'mem.Allocator'), [copy], 'handle', 'frame')[0][1]
        allocated_state, allocated = checker.call(state, node(4, 'error{OutOfMemory}!*u8'), [allocator], 'create', 'frame')[0]
        allocated_region = next(iter(allocated.tokens)).region
        self.assertEqual(allocated_state.owner[allocated_region], frozenset({'stack:copy'}))
        checker.call(allocated_state, node(5, 'void'), [checker.memory_load(allocated_state, copy)], 'deinit', 'frame')
        self.assertIn('arena-origin', checker.unproven)
        self.assertIn(allocated_region, allocated_state.uncertain)
        checker, state, original, copy = setup()
        checker.memory_store(state, copy, original)
        checker.call(state, node(2, 'void'), [checker.memory_load(state, original)], 'deinit', 'frame')
        self.assertIn('arena-origin', checker.unproven)
        checker, state, original, copy = setup()
        state.env.update({'0': copy, '1': original})
        copier = Instruction('9', 'memcpy', '', [], operands=(Operand('ref', '0'), Operand('ref', '1')))
        checker.instruction(state, copier, 'frame', 1)
        checker.call(state, node(2, 'void'), [checker.memory_load(state, original)], 'deinit', 'frame')
        self.assertIn('arena-origin', checker.unproven)
        checker, state, original, _ = setup()
        state.owner['heap:original'] = frozenset({'stack:original', 'stack:other'})
        checker.call(state, node(2, 'void'), [checker.memory_load(state, original)], 'deinit', 'frame')
        self.assertIn('heap:original', state.uncertain)
        self.assertIn('arena-origin', checker.unproven)
        checker, state, original, copy = setup()
        branch = clone_state(state)
        checker.memory_store(branch, copy, checker.memory_load(branch, original))
        joined = merge_states([state, branch], 'join')
        checker.call(joined, node(2, 'void'), [checker.memory_load(joined, original)], 'deinit', 'frame')
        self.assertIn('arena-origin', checker.unproven)
        checker, state, original, copy = setup()
        state.arena_slots['arena:other'] = ('stack:copy', ())
        rename_state(state, 'stack:copy', 'stack:original')
        checker.call(state, node(2, 'void'), [checker.memory_load(state, original)], 'deinit', 'frame')
        self.assertIn('arena-origin', checker.unproven)
        checker, state, original, _ = setup()
        checker.call(state, node(1, 'heap.ArenaAllocator'), [Value()], 'init', 'frame')
        checker.call(state, node(2, 'void'), [checker.memory_load(state, original)], 'deinit', 'frame')
        self.assertIn('arena-origin', checker.unproven)

    def test_retained_debug_metadata_deinit_binds_its_exact_configuration_without_a_capability(self):
        from contracts import RETAINED_DEBUG_ALLOCATOR_RECEIVER
        receiver = RETAINED_DEBUG_ALLOCATOR_RECEIVER
        deinit = bound(Function('deinit', [], [], 'std:heap/debug_allocator.zig::@22012', 'heap/debug_allocator.zig'),
                       receiver[1:] + '.deinit', f'fn ({receiver}) heap.Check')
        for flags in ({}, {'reviewed_fixtures': True}):
            self.assertEqual(structured_contract(deinit, 'heap.Check', {}, **flags)[1], 'allocator-deinit')
        mixed = receiver.replace('.never_unmap = true', '.never_unmap = false')
        mixed_binding = dataclasses.replace(deinit.binding, qualified_name=mixed[1:] + '.deinit', signature=f'fn ({mixed}) heap.Check')
        self.assertIsNone(structured_contract(dataclasses.replace(deinit, binding=mixed_binding), 'heap.Check', {}))
        for changed in identity_changes(deinit).values():
            self.assertIsNone(structured_contract(changed, 'heap.Check', {}))

    def test_pointer_barrier_follows_reviewed_declaration_across_source_edits(self):
        digest = '9e0824330d58ca90b4266f1887ff6d1c299acc9a3bf7e26b9a4b4618e55a567e'
        for parameter in ('*heap.ArenaAllocator', '**u8'):
            binding = DefinitionBinding('mem.doNotOptimizeAway', f'fn ({parameter}) void', digest)
            arg = Instruction('0', 'arg', '', [], operands=(), result_type=parameter)
            body = [arg, Instruction('1', 'alloc', '', [], result_type='*' + parameter),
                    Instruction('2', 'store_safe', '', [], operands=(Operand('ref', '1'), Operand('ref', '0'))),
                    Instruction('3', 'ptr_cast', '', [], operands=(Operand('ref', '1'),)),
                    Instruction('4', 'assembly', '', []),
                    Instruction('5', 'ret_safe', '', [], operands=(Operand('constant', None, 'void'),))]
            fn = Function('barrier', [], body, declaration='std:mem.zig::@182998',
                          binding=binding, target='x86_64-linux.5.10...7.2-musl')
            moved = dataclasses.replace(fn, declaration='std:mem.zig::@183002', source_digest='a' * 64)
            for candidate in (fn, moved):
                self.assertEqual(structured_contract(candidate, 'void', {})[:2], (candidate.declaration, 'observe'))
            for change in (dict(target=None), dict(declaration='root:mem.zig::@182998'),
                           dict(binding=None), dict(_body=[*body[:-1], body[2], body[-1]]),
                           dict(binding=dataclasses.replace(binding, declaration_sha256='0' * 64)),
                           dict(binding=dataclasses.replace(binding, qualified_name='other')),
                           dict(binding=dataclasses.replace(binding, signature='fn (*u8) void'))):
                self.assertIsNone(structured_contract(dataclasses.replace(fn, **change), 'void', {}))
            self.assertIsNone(structured_contract(fn, 'u8', {}))

    def test_pointer_barrier_rejects_mismatched_instantiation_and_body(self):
        digest = '9e0824330d58ca90b4266f1887ff6d1c299acc9a3bf7e26b9a4b4618e55a567e'
        binding = DefinitionBinding('mem.doNotOptimizeAway', 'fn (**u8) void', digest)

        def barrier(parameter, store_operands, cast_operand):
            body = [Instruction('0', 'arg', '', [], operands=(), result_type=parameter),
                    Instruction('1', 'alloc', '', [], result_type='*' + parameter),
                    Instruction('2', 'store_safe', '', [], operands=store_operands),
                    Instruction('3', 'ptr_cast', '', [], operands=(Operand('ref', cast_operand),)),
                    Instruction('4', 'assembly', '', []),
                    Instruction('5', 'ret_safe', '', [], operands=(Operand('constant', None, 'void'),))]
            return Function('barrier', [], body, declaration='std:mem.zig::@182998',
                            binding=binding, target='x86_64-linux.5.10...7.2-musl')

        stored = (Operand('ref', '1'), Operand('ref', '0'))
        self.assertEqual(structured_contract(barrier('**u8', stored, '1'), 'void', {})[1], 'observe')
        for candidate in (barrier('*heap.ArenaAllocator', stored, '1'),
                          barrier('**u8', (Operand('ref', '0'), Operand('ref', '1')), '1'),
                          barrier('**u8', stored, '0'),
                          dataclasses.replace(barrier('**u8', stored, '1'), unsupported_identity=True)):
            self.assertIsNone(structured_contract(candidate, 'void', {}))

    def test_arena_contracts_require_exact_source_and_signature(self):
        bindings = (
            (1050, 'allocator', 'fn (*heap.ArenaAllocator) mem.Allocator', 'arena-handle'),
            (1294, 'init', 'fn (mem.Allocator) heap.ArenaAllocator', 'arena-init'),
            (1422, 'deinit', 'fn (heap.ArenaAllocator) void', 'arena-deinit'),
            (3876, 'reset', 'fn (*heap.ArenaAllocator, heap.ArenaAllocator.ResetMode) bool', 'arena-reset'),
        )
        for offset, method, signature, effect in bindings:
            function = bound(Function(method, [], [], f'std:heap/ArenaAllocator.zig::@{offset}', 'heap/ArenaAllocator.zig'),
                             'heap.ArenaAllocator.' + method, signature)
            result = signature_result(signature)
            with self.subTest(effect=effect):
                self.assertEqual(structured_contract(function, result, {})[1], effect)
                for changed in identity_changes(function).values():
                    self.assertIsNone(structured_contract(changed, result, {}))
                self.assertIsNone(structured_contract(function, 'u32', {}))

    def test_btree_map_methods_bind_no_contract_and_are_interpreted(self):
        tree = 'btree.map.Custom(u32,u32,btree.map.AutoContext(u32),.{ .max = 31, .width = null })'
        put_result = '@typeInfo(@typeInfo(@TypeOf(' + tree + '.put)).@"fn".return_type.?).error_union.error_set!void'
        bindings = (
            (13535, 'getPtr', f'fn (*const {tree}, u32) ?*u32', '646e434f43f359de70eca25c6226c71332147c0da2d47eb5b1c33f72fdbeab30'),
            (17098, 'put', f'fn (*{tree}, mem.Allocator, u32, u32) {put_result}',
             'd9e515aa72eca11b2988d40b9f6d1bdfbb34d82f54e5a16fae1def84eb1d7fe3'),
            (19603, 'clearAndFree', f'fn (*{tree}, mem.Allocator) void', '9105362faefde5342e9e367ae12ec3236017b65848dab9dec88a76d73f121cd5'),
        )
        def method(offset, name, signature, digest):
            function = Function(name, [], [], f'dep/stdx:btree/map.zig::@{offset}', 'btree/map.zig')
            arguments = [Instruction(str(index), 'arg', '', [], operands=(), result_type=parameter)
                         for index, parameter in enumerate(runtime_signature_parameters(signature))]
            return Function(name, [], arguments, function.declaration, function.source_file,
                            '46b10944b6b7616c8b824fad7b87b66cb09cbc446d7846ba4a65756daedab8ce',
                            binding=DefinitionBinding(f'{tree}.{name}', signature, digest), target='x86_64-linux.5.10...7.2-musl')
        for offset, name, digest in ((12844, 'lockPointers', 'eedefb061571089e62a381e4f297e4dcff6232b891b5596bfcb8074f62e266fd'),
                                     (12997, 'unlockPointers', 'f5b6002642e9bf59f13484f689e7ea53f9eec1cd42680a101042663dfbee6313')):
            self.assertIsNone(structured_contract(method(offset, name, f'fn (*{tree}) void', digest), 'void', {}))
        for offset, name, signature, digest in bindings:
            with self.subTest(method=name):
                self.assertIsNone(structured_contract(method(offset, name, signature, digest), signature_result(signature), {}))

    def test_debug_print_reads_every_pointer_in_its_argument_tuple(self):
        parameter = Instruction('0', 'arg', '', [], operands=(), result_type='struct { []const u8, *const root.Node }')
        writer = bound(Function('print', [], [parameter], 'std:debug.zig::@13485', 'debug.zig'),
                       'debug.print', 'fn (struct { []const u8, *const root.Node }) void')
        checker = Checker({'print': [writer]}, [], lambda _: '')
        call = Instruction('1', 'call', '', [], operands=(Operand('function', 'print'),), result_type='void')
        state = State()
        checker.call(state, call, [aggregate((Value(length='zero'), Value()))], 'print', 'caller')
        self.assertFalse(checker.unproven | checker.violations)
        checker.call(state, call, [aggregate((Value(length=8), Value()))], 'print', 'caller')
        self.assertIn('argument-provenance', checker.unproven)
        checker = Checker({'print': [writer]}, [], lambda _: '')
        state.status['storage'] = (8, 1)
        data = Value(frozenset({Token('storage', (), (5, 3))}), length=8)
        checker.call(state, call, [aggregate((data, Value()))], 'print', 'caller')
        self.assertEqual(checker.violations, {('R1', (5, 3), (8, 1), state.loc)})
        checker = Checker({'print': [writer]}, [], lambda _: '')
        state = State(status={'name': (9, 1)})
        state.memory[('node', (('field', 0),))] = Value(frozenset({Token('name', (), (6, 2))}), length=4)
        state.memory[('node', (('field', 1),))] = Value(constant=3)
        node = Value(frozenset({Token('node', (), (5, 3))}))
        out = checker.call(state, call, [aggregate((Value(length='zero'), node))], 'print', 'caller')
        self.assertEqual(checker.violations, {('R1', (6, 2), (9, 1), state.loc)})
        self.assertEqual([(len(result.tokens), result.poison) for _, result in out], [(0, False)])
        self.assertEqual(state.memory[('node', (('field', 1),))], Value(constant=3))

    def test_safety_wrappers_are_interpreted_down_to_the_panic_handler_boundary(self):
        address = Instruction('2', 'ret_addr', '', [], operands=(), result_type='usize')
        optional = Instruction('3', 'wrap_optional', '', [], operands=(Operand('ref', '2'),), result_type='?usize')
        call = Instruction('4', 'call', '', [], operands=(Operand('function', 'handler'),
                           Operand('byte_slice', 23, '[]const u8'), Operand('ref', '3')), result_type='noreturn',
                           source=SourceLocation('debug.zig', 188, 17))
        end = Instruction('5', 'unreach', '', [], operands=(), result_type='noreturn')
        handler = bound(Function('handler', [], [], 'std:debug.zig::@20733', 'debug.zig'),
                        'debug.defaultPanic', 'fn ([]const u8, ?usize) noreturn')
        wrapper = Function('wrapper', [], [address, optional, call, end], 'std:debug.zig::@8186', 'debug.zig', handler.source_digest,
                           binding=DefinitionBinding("debug.FullPanic((function 'debug.defaultPanic')).corruptSwitch", 'fn () noreturn',
                                                     '10df88076e5b5e2de860e7e189068aaebe0f4c186e202130fe805966cd84f127'),
                           target=handler.target)
        functions = {'handler': [handler], 'wrapper': [wrapper]}
        self.assertIsNone(structured_contract(wrapper, 'noreturn', functions))
        self.assertEqual(structured_contract(handler, 'noreturn', functions)[:2], ('std:debug.zig::@20733', 'panic'))
        checker = Checker(functions, [], lambda _: '')
        checker.active = ['caller']
        node = Instruction('1', 'call', '', [], operands=(Operand('function', 'wrapper'),), result_type='noreturn')
        self.assertEqual(checker.call_outputs(State(), node, [], 'wrapper', 'caller'), [])
        self.assertEqual((checker.contracts, checker.contract_instances), ({'std:debug.zig::@20733'}, {'handler'}))
        self.assertIn('wrapper', checker.interpreted_instances)
        self.assertFalse(checker.unproven | checker.violations)

    def test_panic_boundaries_read_their_arguments(self):
        handler = bound(Function('handler', [], [], 'std:debug.zig::@20733', 'debug.zig'),
                        'debug.defaultPanic', 'fn ([]const u8, ?usize) noreturn')
        def formatter(signature):
            return bound(Function('extra', [], [], 'std:debug.zig::@19298', 'debug.zig'), 'debug.panicExtra', signature)
        for signature in ('fn (?usize, struct { usize, usize }) noreturn', 'fn (?usize, struct { [:0]const u8 }) noreturn'):
            self.assertEqual(structured_contract(formatter(signature), 'noreturn', {})[:2], ('std:debug.zig::@19298', 'panic'))
        extra = formatter('fn (?usize, struct { []const u8 }) noreturn')
        checker = Checker({'handler': [handler], 'extra': [extra]}, [], lambda _: '')
        call = Instruction('1', 'call', '', [], operands=(Operand('function', 'handler'),), result_type='noreturn')
        state = State(status={'message': (8, 1)})
        message = Value(frozenset({Token('message', (), (5, 3))}), length=8)
        checker.call(state, call, [message, Value()], 'handler', 'caller')
        self.assertEqual(checker.violations, {('R1', (5, 3), (8, 1), state.loc)})
        checker = Checker({'handler': [handler], 'extra': [extra]}, [], lambda _: '')
        call = dataclasses.replace(call, operands=(Operand('function', 'extra'),))
        state = State(status={'inner': (9, 1)})
        state.memory[('outer', (('elem', 0),))] = Value(frozenset({Token('inner', (), (6, 2))}))
        outer = Value(frozenset({Token('outer', (), (5, 3))}), length=1)
        checker.call(state, call, [Value(), aggregate((outer,))], 'extra', 'caller')
        self.assertEqual(checker.violations, {('R1', (6, 2), (9, 1), state.loc)})
        checker.call(state, call, [Value(), aggregate((Value(length=8),))], 'extra', 'caller')
        self.assertIn('argument-provenance', checker.unproven)

    def test_only_generated_calls_can_bind_the_error_trace_writer(self):
        writer = bound(Function('returnError', [], [], 'std:lang.zig::@46745', 'lang.zig'), 'lang.returnError', 'noinline fn () void')
        generated = CallSite('call_never_tail', 'error_trace_bookkeeping')
        self.assertEqual(structured_contract(writer, 'void', {}, call_site=generated)[1], 'observe')
        self.assertIsNone(structured_contract(writer, 'void', {}))
        self.assertIsNone(structured_contract(writer, 'void', {}, call_site=CallSite('call', 'error_trace_bookkeeping')))
        for changed in identity_changes(writer).values():
            self.assertIsNone(structured_contract(changed, 'void', {}, call_site=generated))

    def test_key_table_contract_binds_by_callee_identity_alone(self):
        table = 'swiss.map.Custom(hash_map.StringContext,[]const u8,u32)'
        get = bound(Function('get', [], [], 'dep/stdx:swiss/map.zig::@14353', 'swiss/map.zig'),
                    table + '.get', f'fn (*const {table}, []const u8) ?u32')
        pool = bound_caller(Function('intern', [], [], 'dep/stdx:intern.zig::@2599', 'intern.zig'), 'intern.Pool.intern',
                            'fn (*intern.Pool, mem.Allocator, []const u8) error{OutOfMemory}!u32')
        client = Function('main', [], [], 'root:main.zig::@0', 'main.zig')
        for caller in (pool, client, None):
            for flags in ({}, {'intern_pool': True}, {'reviewed_fixtures': True}):
                with self.subTest(caller=caller and caller.name, flags=flags):
                    self.assertEqual(structured_contract(get, '?u32', {}, caller=caller, **flags)[1], 'key-table-get')
        for changed in identity_changes(get).values():
            self.assertIsNone(structured_contract(changed, '?u32', {}, caller=client))
        self.assertIsNone(structured_contract(get, 'u32', {}, caller=client))
        put = bound(Function('put', [], [], 'dep/stdx:swiss/map.zig::@15024', 'swiss/map.zig'), table + '.put',
                    f'fn (*{table}, mem.Allocator, []const u8, u32) error{{OutOfMemory}}!void')
        bound_put = structured_contract(put, 'error{OutOfMemory}!void', {})
        self.assertEqual(bound_put[1], 'key-table-put')
        self.assertEqual((bound_put.table_policy.initial, bound_put.table_policy.load, bound_put.table_policy.growth), (8, (7, 8), 2))
        self.assertIsNone(structured_contract(get, '?u32', {}).table_policy)

    def test_intern_list_contract_pins_caller_role_and_specialization(self):
        names = 'array_list.Aligned([]const u8,null)'
        chunks = 'array_list.Aligned(intern.Pool.Chunk,null)'
        cases = (
            ('intern.Pool.intern', names + '.ensureUnusedCapacity', f'fn (*{names}, mem.Allocator, usize) error{{OutOfMemory}}!void', 'intern-names-grow'),
            ('intern.Pool.intern', names + '.appendAssumeCapacity', f'fn (*{names}, []const u8) void', 'intern-names-push'),
            ('intern.Pool.intern', names + '.pop', f'fn (*{names}) ?[]const u8', 'intern-names-pop'),
            ('intern.Pool.copy', chunks + '.append', f'fn (*{chunks}, mem.Allocator, intern.Pool.Chunk) error{{OutOfMemory}}!void', 'intern-chunks-append'),
            ('intern.Pool.deinit', chunks + '.deinit', f'fn (*{chunks}, mem.Allocator) void', 'intern-chunks-deinit'),
            ('intern.Pool.deinit', names + '.deinit', f'fn (*{names}, mem.Allocator) void', 'intern-names-deinit'),
        )
        for caller_name, name, signature, effect in cases:
            callee = bound(Function('callee', [], [], 'std:array_list.zig::@0', 'array_list.zig'), name, signature)
            caller = bound_caller(Function('caller', [], [], 'dep/stdx:intern.zig::@0', 'intern.zig'), caller_name, 'fn () void')
            other = dataclasses.replace(caller, binding=DefinitionBinding('intern.Pool.lookup', 'fn () void', 'a27eabade9cc1f7c7185607e7dfc60fb0407595d7ccce06b2b1f971cbe7d6ec6'))
            result = signature_result(signature)
            with self.subTest(effect=effect):
                self.assertEqual(structured_contract(callee, result, {}, intern_pool=True, caller=caller)[1], effect)
                self.assertIsNone(structured_contract(callee, result, {}, caller=caller))
                self.assertIsNone(structured_contract(callee, result, {}, intern_pool=True, caller=other))
                self.assertIsNone(structured_contract(callee, 'unexpected', {}, intern_pool=True, caller=caller))
                for key in ('declaration_sha256', 'source_digest', 'module'):
                    self.assertIsNone(structured_contract(callee, result, {}, intern_pool=True, caller=identity_changes(caller)[key]))
                for changed in identity_changes(callee).values():
                    self.assertIsNone(structured_contract(changed, result, {}, intern_pool=True, caller=caller))

    def test_intern_list_tracks_descriptor_and_chunk_payloads(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'stack:pool': 'stack', 'stack:gpa': 'stack', 'heap:payload': 'heap'})
        names = Value(frozenset({Token('stack:pool', (('field', 2),), (1, 1))}))
        chunks = Value(frozenset({Token('stack:pool', (('field', 0),), (1, 1))}))
        allocator = debug_allocator_handle()
        empty = aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),))))
        checker.memory_store(state, names, empty)
        checker.memory_store(state, chunks, empty)
        payload = Value(frozenset({Token('heap:payload', (), (2, 1))}), length=8)
        checker.intern_list_effect(state, 'intern-names-grow', [names, allocator, Value(constant=1)])
        checker.intern_list_effect(state, 'intern-names-push', [names, payload])
        checker.intern_list_effect(state, 'intern-chunks-append', [chunks, allocator, aggregate((payload, Value(constant=8)))])
        self.assertFalse(checker.unproven)
        names_key = frozenset({('stack:pool', (('field', 2),))})
        chunks_key = frozenset({('stack:pool', (('field', 0),))})
        self.assertEqual(state.lists[names_key], (1, 9))
        self.assertEqual(state.lists[chunks_key], (1, 6))
        name_storage = state.list_storage[names_key]
        chunk_storage = state.list_storage[chunks_key]
        slot = Value(frozenset({Token(chunk_storage, (('elem', 0), ('field', 0)), (1, 1))}))
        self.assertEqual(checker.memory_load(state, slot).tokens, payload.tokens)
        popped, _ = checker.intern_list_effect(state, 'intern-names-pop', [names])
        self.assertEqual(popped.tokens, payload.tokens)
        checker.intern_list_effect(state, 'intern-names-push', [names, payload])
        checker.intern_list_effect(state, 'intern-chunks-deinit', [chunks, allocator])
        checker.intern_list_effect(state, 'intern-names-deinit', [names, allocator])
        self.assertFalse(checker.unproven)
        self.assertIn(name_storage, state.status)
        self.assertIn(chunk_storage, state.status)
        self.assertNotIn('heap:payload', state.status)

    def test_intern_list_structured_call_mutates_the_pool_field(self):
        caller = bound_caller(Function('caller', [], [], 'dep/stdx:intern.zig::@2599', 'intern.zig'), 'intern.Pool.intern', 'fn () void')
        parameters = ('*array_list.Aligned([]const u8,null)', 'mem.Allocator', 'usize')
        arguments = [Instruction(str(index), 'arg', '', [], result_type=arg) for index, arg in enumerate(parameters)]
        callee = bound(Function('callee', [], arguments, 'std:array_list.zig::@64321', 'array_list.zig'),
                       'array_list.Aligned([]const u8,null).ensureUnusedCapacity', 'fn (*array_list.Aligned([]const u8,null), mem.Allocator, usize) error{OutOfMemory}!void')
        checker = Checker({'caller': [caller], 'callee': [callee]}, [], lambda _: '', corpus=CorpusCapability('x', intern_pool=True))
        checker.active = ['caller']
        state = State(kind={'stack:pool': 'stack', 'stack:gpa': 'stack'})
        receiver = Value(frozenset({Token('stack:pool', (('field', 2),), (1, 1))}))
        allocator = debug_allocator_handle()
        checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
        call = Instruction('1', 'call', '', [], operands=(Operand('function', 'callee'),), result_type='error{OutOfMemory}!void')
        outcomes = checker.call(state, call, [receiver, allocator, Value(constant=1)], 'callee', 'root')
        self.assertEqual(len(outcomes), 2)
        key = frozenset({('stack:pool', (('field', 2),))})
        self.assertEqual(outcomes[0][0].lists[key], (0, 9))
        self.assertNotIn(key, outcomes[1][0].lists)
        self.assertFalse(checker.unproven)
        no_growth = checker.call(outcomes[0][0], call, [receiver, allocator, Value(constant=1)], 'callee', 'root')
        self.assertEqual(len(no_growth), 1)
        self.assertEqual(no_growth[0][1].exit_kind, 'success')

    def test_intern_chunk_append_omits_oom_only_with_capacity(self):
        caller = bound_caller(Function('caller', [], [], 'dep/stdx:intern.zig::@3975', 'intern.zig'), 'intern.Pool.copy', 'fn () void')
        parameters = ('*array_list.Aligned(intern.Pool.Chunk,null)', 'mem.Allocator', 'intern.Pool.Chunk')
        arguments = [Instruction(str(index), 'arg', '', [], result_type=arg) for index, arg in enumerate(parameters)]
        callee = bound(Function('callee', [], arguments, 'std:array_list.zig::@47740', 'array_list.zig'),
                       'array_list.Aligned(intern.Pool.Chunk,null).append', 'fn (*array_list.Aligned(intern.Pool.Chunk,null), mem.Allocator, intern.Pool.Chunk) error{OutOfMemory}!void')
        checker = Checker({'caller': [caller], 'callee': [callee]}, [], lambda _: '', corpus=CorpusCapability('x', intern_pool=True))
        checker.active = ['caller']
        state = State(kind={'stack:pool': 'stack', 'stack:gpa': 'stack', 'heap:bytes': 'heap'})
        receiver = Value(frozenset({Token('stack:pool', (('field', 0),), (1, 1))}))
        allocator = debug_allocator_handle()
        chunk = aggregate((Value(frozenset({Token('heap:bytes', (), (1, 1))}), length=4), Value(constant=0)))
        checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
        call = Instruction('1', 'call', '', [], operands=(Operand('function', 'callee'),), result_type='error{OutOfMemory}!void')
        first = checker.call(state, call, [receiver, allocator, chunk], 'callee', 'root')
        self.assertEqual(len(first), 2)
        second = checker.call(first[0][0], call, [receiver, allocator, chunk], 'callee', 'root')
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0][1].exit_kind, 'success')
        self.assertFalse(checker.unproven)

    def test_intern_list_growth_retains_entries_and_marks_old_backing_uncertain(self):
        checker = Checker({}, [], lambda _: '')
        state = State(kind={'stack:pool': 'stack', 'stack:gpa': 'stack', 'heap:payload': 'heap'})
        receiver = Value(frozenset({Token('stack:pool', (('field', 2),), (1, 1))}))
        allocator = debug_allocator_handle()
        payload = Value(frozenset({Token('heap:payload', (), (2, 1))}), length=8)
        checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
        key = frozenset({('stack:pool', (('field', 2),))})
        for _ in range(9):
            checker.intern_list_effect(state, 'intern-names-grow', [receiver, allocator, Value(constant=1)])
            checker.intern_list_effect(state, 'intern-names-push', [receiver, payload])
        old = state.list_storage[key]
        checker.intern_list_effect(state, 'intern-names-grow', [receiver, allocator, Value(constant=1)])
        new = state.list_storage[key]
        self.assertNotEqual(old, new)
        self.assertEqual(state.lists[key], (9, 23))
        self.assertIn(old, state.uncertain)
        first = Value(frozenset({Token(new, (('elem', 0),), (1, 1))}))
        self.assertEqual(checker.memory_load(state, first).tokens, payload.tokens)
        checker.use(state, Value(frozenset({Token(old, (), (1, 1))})))
        self.assertIn('maybe-dead', checker.unproven)

    def test_intern_list_rejects_wrong_and_stale_storage(self):
        for mutation in ('wrong-role', 'replacement', 'interior', 'stale', 'extent', 'owner', 'dead-owner', 'uncertain-owner', 'owner-alias', 'callbacks', 'constructor', 'unstamped', 'locked'):
            with self.subTest(mutation=mutation):
                checker = Checker({}, [], lambda _: '')
                state = State(kind={'stack:pool': 'stack', 'stack:gpa': 'stack'})
                receiver = Value(frozenset({Token('stack:pool', (('field', 2),), (1, 1))}))
                allocator = debug_allocator_handle()
                checker.memory_store(state, receiver, aggregate((Value(length='zero'), Value(constant=0), aggregate((Value(constant=0),)))))
                checker.intern_list_effect(state, 'intern-names-grow', [receiver, allocator, Value(constant=1)])
                key = frozenset({('stack:pool', (('field', 2),))})
                storage = state.list_storage[key]
                items = Value(frozenset({Token('stack:pool', (('field', 2), ('field', 0)), (1, 1))}))
                if mutation == 'wrong-role':
                    receiver = Value(frozenset({Token('stack:pool', (('field', 0),), (1, 1))}))
                elif mutation in ('replacement', 'interior'):
                    token = Token('heap:other' if mutation == 'replacement' else storage,
                                  (('elem', 1),) if mutation == 'interior' else (), (1, 1))
                    checker.memory_store(state, items, Value(frozenset({token}), length='zero'))
                elif mutation == 'stale':
                    state.status[storage] = (2, 1)
                elif mutation == 'extent':
                    state.allocation_lengths[storage] -= 1
                elif mutation == 'owner':
                    allocator = Value(frozenset({Token('stack:other', (), (1, 1))}))
                elif mutation == 'dead-owner':
                    state.status['stack:gpa'] = (2, 1)
                elif mutation == 'uncertain-owner':
                    state.uncertain.add('stack:gpa')
                elif mutation == 'callbacks':
                    allocator = dataclasses.replace(allocator, fields=(allocator.fields[0], Value()))
                elif mutation == 'constructor':
                    allocator = dataclasses.replace(allocator, constant=dataclasses.replace(allocator.constant, constructor='other'))
                elif mutation == 'unstamped':
                    allocator = dataclasses.replace(allocator, constant=None)
                elif mutation == 'owner-alias':
                    allocator = Value(frozenset({Token('stack:gpa', (('field', 0),), (1, 1))}))
                else:
                    guard = Value(frozenset({Token('stack:pool', (('field', 2), ('field', 2)), (1, 1))}))
                    checker.memory_store(state, guard, aggregate((Value(constant=1),)))
                checker.intern_list_effect(state, 'intern-names-deinit', [receiver, allocator])
                self.assertTrue(checker.unproven)

    def test_key_table_receiver_is_one_live_frame_cell_reached_through_fields(self):
        allocator = debug_allocator_handle()
        empty = aggregate((Value(length='zero'), Value(length='zero'), Value(length='zero'),
                           Value(constant=0), Value(constant=0), aggregate(())))
        node = Instruction('3', 'call', '', [], operands=())
        def run(token):
            checker = Checker({}, [], lambda _: '')
            state = State(loc=(1, 1), kind={'stack:gpa': 'stack', 'heap:key': 'heap', token.region: state_kind(token.region)})
            state.byte_regions.add('heap:key')
            state.allocation_lengths['heap:key'] = 3
            state.byte_contents[('heap:key', 0)] = b'cat'
            table = Value(frozenset({token}))
            key = Value(frozenset({Token('heap:key', (), (1, 1))}), length=3)
            checker.memory_store(state, table, empty)
            checker.key_table_effect(state, node, 'root', 'key-table-put', [table, allocator, key, Value(constant=4)], POLICY)
            found = checker.key_table_effect(state, node, 'root', 'key-table-get', [table, key], POLICY)
            checker.key_table_effect(state, node, 'root', 'key-table-deinit', [table, allocator], POLICY)
            return checker, found
        def state_kind(region):
            return 'heap' if region.startswith('heap:') else 'stack'
        for path in ((), (('field', 0),), (('field', 3), ('field', 1))):
            with self.subTest(path=path):
                checker, found = run(Token('stack:map', path, (1, 1)))
                self.assertEqual(found.constant, 4)
                self.assertFalse(checker.unproven)
                self.assertFalse(checker.violations)
        for token in (Token('heap:map', (), (1, 1)), Token('stack:map#0', (), (1, 1)), Token('stack:map', (('elem', 0),), (1, 1)),
                      Token('stack:map', (('field', 3), ('elem', '?')), (1, 1)), Token('global:map', (), (1, 1))):
            with self.subTest(token=token):
                checker, found = run(token)
                self.assertIn('key-table-receiver', checker.unproven)
                self.assertTrue(found.poison)

    def test_key_table_reads_retained_keys_and_invalidates_only_its_storage(self):
        checker = Checker({}, [], lambda _: '')
        state = State(loc=(1, 1))
        table = Value(frozenset([Token('stack:pool', (('field', 3),), state.loc)]))
        allocator = debug_allocator_handle()
        state.kind['stack:gpa'] = 'stack'
        key = Value(frozenset([Token('heap:bytes', (), (2, 1))]), length=6)
        state.kind['heap:bytes'] = 'heap'
        node = Instruction('3', 'call', '', [], operands=())
        def effect(kind, *args):
            return checker.key_table_effect(state, node, 'root', 'key-table-' + kind, [table, *args], POLICY)
        effect('get', key)
        self.assertIn('key-table-initialization', checker.unproven)
        checker.unproven.clear()
        empty_table = aggregate((Value(length='zero'), Value(length='zero'), Value(length='zero'),
                                 Value(constant=0), Value(constant=0), aggregate(())))
        checker.memory_store(state, table, empty_table)
        self.assertIs(effect('get', key).constant, False)
        effect('put', allocator, key, Value(constant=3))
        self.assertFalse(checker.unproven)
        state.status['heap:bytes'] = (4, 1)
        state.loc = (5, 1)
        effect('get', Value(frozenset([Token('global:query', (), state.loc)]), length=1))
        self.assertIn(('R1', (2, 1), (4, 1), (5, 1)), checker.violations)
        checker.violations.clear()
        effect('deinit', allocator)
        self.assertFalse(checker.violations)
        self.assertFalse(checker.unproven)
        effect('deinit', allocator)
        self.assertIn('key-table-initialization', checker.unproven)

    def test_key_table_compares_current_checked_bytes_and_preserves_ids(self):
        checker = Checker({}, [], lambda _: '')
        state = State(loc=(1, 1), kind={'stack:pool': 'stack', 'stack:gpa': 'stack',
                                       'heap:key': 'heap', 'stack:query': 'stack'})
        table = Value(frozenset({Token('stack:pool', (('field', 3),), (1, 1))}))
        allocator = debug_allocator_handle()
        key = Value(frozenset({Token('heap:key', (), (2, 1))}), length=3)
        query = Value(frozenset({Token('stack:query', (), (2, 1))}), length=3)
        checker.memory_store(state, table, aggregate((Value(length='zero'), Value(length='zero'), Value(length='zero'),
                                                      Value(constant=0), Value(constant=0), aggregate(()))))
        state.byte_regions.add('heap:key')
        state.allocation_lengths['heap:key'] = 3
        state.byte_contents[('heap:key', 0)] = b'cat'
        query = dataclasses.replace(query, array=(3, 'u8', 'slice'))
        def write_query(data):
            fields = tuple(Value(constant=byte) for byte in data) if data is not None else (Value(poison=True),) * 3
            checker.memory_store(state, query, aggregate(fields))
        write_query(b'cat')
        node = Instruction('1', 'call', '', [], operands=())
        def apply(effect, *args):
            return checker.key_table_effect(state, node, 'root', 'key-table-' + effect, [table, *args], POLICY)
        apply('put', allocator, key, Value(constant=0))
        self.assertEqual(apply('get', query).constant, 0)
        write_query(b'dog')
        self.assertIs(apply('get', query).constant, False)
        state.byte_contents[('heap:key', 0)] = b'dog'
        self.assertIsNone(apply('get', query).constant)
        self.assertIsNone(apply('get', key).constant)
        state.byte_contents[('heap:key', 0)] = b'cat'
        write_query(b'cat')
        apply('put', allocator, query, Value(constant=42))
        self.assertEqual(apply('get', key).constant, 42)
        write_query(None)
        self.assertIsNone(apply('get', query).constant)
        short = dataclasses.replace(query, length=2)
        self.assertIs(apply('get', short).constant, False)
        state.status['heap:key'] = (3, 1)
        self.assertIsNone(apply('get', query).constant)
        self.assertTrue(checker.violations)

    def test_key_table_facts_survive_clone_and_fail_closed_on_merge(self):
        from checker import KeyEntry, MapSummary, state_signature
        token = Token('heap:key', (), (1, 1))
        key = frozenset({('stack:pool', (('field', 3),))})
        entry = KeyEntry(token, 3, 5, b'cat')
        state = State(kind={'heap:key': 'heap', 'stack:pool': 'stack'},
                      maps={key: MapSummary(frozenset({token}), frozenset({'heap:table'}), False, (entry,), (8, 1))})
        copied = clone_state(state)
        self.assertEqual(state_signature(state), state_signature(copied))
        rename_state(copied, 'heap:key', 'heap:renamed')
        self.assertEqual(copied.maps[key].entries[0].token.region, 'heap:renamed')
        self.assertEqual(copied.maps[key].table_shape, (8, 1))
        altered = clone_state(state)
        altered.maps[key].entries = (dataclasses.replace(entry, value=6),)
        altered.maps[key].table_shape = (16, 8)
        self.assertNotEqual(state_signature(state), state_signature(altered))
        merged = merge_states([state, altered], 'test')
        self.assertIsNone(merged.maps[key].entries)
        self.assertIsNone(merged.maps[key].table_shape)

    def test_key_table_put_only_fails_when_allocation_may_occur(self):
        from checker import state_signature
        table_type = '*swiss.map.Custom(hash_map.StringContext,[]const u8,u32)'
        parameters = (table_type, 'mem.Allocator', '[]const u8', 'u32')
        caller = Function('caller', [], [], 'root:main.zig::@0', 'main.zig')
        arguments = [Instruction(str(i), 'arg', '', [], result_type=arg) for i, arg in enumerate(parameters)]
        callee = bound(Function('put', [], arguments, 'dep/stdx:swiss/map.zig::@15024', 'swiss/map.zig'),
                       table_type[1:] + '.put', f'fn ({", ".join(parameters)}) error{{OutOfMemory}}!void')
        checker = Checker({'caller': [caller], 'put': [callee]}, [], lambda _: '', corpus=None)
        checker.active = ['caller']
        state = State(kind={'stack:pool': 'stack', 'stack:gpa': 'stack'})
        table = Value(frozenset({Token('stack:pool', (('field', 3),), (1, 1))}))
        allocator = debug_allocator_handle()
        checker.memory_store(state, table, aggregate((Value(length='zero'), Value(length='zero'), Value(length='zero'),
                                                      Value(constant=0), Value(constant=0), aggregate(()))))
        call = Instruction('1', 'call', '', [], operands=(Operand('function', 'put'),), result_type='error{OutOfMemory}!void')
        keys = []
        for index in range(16):
            region = f'heap:key:{index}'
            state.kind[region] = 'heap'
            state.byte_regions.add(region)
            state.allocation_lengths[region] = 1
            state.byte_contents[(region, 0)] = bytes([index])
            key = Value(frozenset({Token(region, (), (1, 1))}), length=1)
            keys.append(key)
            before = state_signature(state)
            outcomes = checker.call(state, call, [table, allocator, key, Value(constant=index)], 'put', 'root')
            self.assertEqual(len(outcomes), 2 if index in (0, 7, 14) else 1, index)
            if len(outcomes) == 2:
                self.assertEqual(state_signature(outcomes[1][0]), before)
                self.assertEqual(outcomes[1][1].exit_kind, 'error')
            state = outcomes[0][0]
            self.assertEqual(outcomes[0][1].exit_kind, 'success')
            if index in (6, 13):
                overwrite = checker.call(state, call, [table, allocator, keys[0], Value(constant=99)], 'put', 'root')
                self.assertEqual(len(overwrite), 1)
                state = overwrite[0][0]
        self.assertFalse(checker.unproven)

    def test_key_table_put_does_not_assume_unknown_capacity_or_dead_owners(self):
        table_type = '*swiss.map.Custom(hash_map.StringContext,[]const u8,u32)'
        parameters = (table_type, 'mem.Allocator', '[]const u8', 'u32')
        caller = Function('caller', [], [], 'root:main.zig::@0', 'main.zig')
        arguments = [Instruction(str(i), 'arg', '', [], result_type=arg) for i, arg in enumerate(parameters)]
        callee = bound(Function('put', [], arguments, 'dep/stdx:swiss/map.zig::@15024', 'swiss/map.zig'),
                       table_type[1:] + '.put', f'fn ({", ".join(parameters)}) error{{OutOfMemory}}!void')
        checker = Checker({'caller': [caller], 'put': [callee]}, [], lambda _: '', corpus=None)
        checker.active = ['caller']
        state = State(kind={'stack:pool': 'stack', 'stack:gpa': 'stack', 'heap:key': 'heap'})
        table = Value(frozenset({Token('stack:pool', (('field', 3),), (1, 1))}))
        allocator = debug_allocator_handle()
        key = Value(frozenset({Token('heap:key', (), (1, 1))}), length=1)
        state.byte_regions.add('heap:key')
        state.allocation_lengths['heap:key'] = 1
        state.byte_contents[('heap:key', 0)] = b'a'
        checker.memory_store(state, table, aggregate((Value(length='zero'), Value(length='zero'), Value(length='zero'),
                                                      Value(constant=0), Value(constant=0), aggregate(()))))
        call = Instruction('1', 'call', '', [], operands=(Operand('function', 'put'),), result_type='error{OutOfMemory}!void')
        state = checker.call(state, call, [table, allocator, key, Value(constant=0)], 'put', 'root')[0][0]
        map_key = frozenset({('stack:pool', (('field', 3),))})
        for handle in (dataclasses.replace(allocator, constant=None),
                       dataclasses.replace(allocator, fields=(), constant=dataclasses.replace(allocator.constant, callbacks=())),
                       dataclasses.replace(allocator, fields=(allocator.fields[0], Value())),
                       dataclasses.replace(allocator, constant=dataclasses.replace(allocator.constant, constructor='other'))):
            with self.subTest(handle=handle):
                probe = clone_state(state)
                self.assertFalse(checker.key_table_put_fits(probe, [table, handle, key], POLICY))
                result = checker.key_table_effect(probe, call, 'root', 'key-table-deinit', [table, handle], POLICY)
                self.assertTrue(result.poison)
                self.assertIn('key-table-allocator', checker.unproven)
                self.assertFalse(probe.status)
                checker.unproven.clear()
        ambiguous = clone_state(state)
        ambiguous.byte_contents.clear()
        first = checker.call(ambiguous, call, [table, allocator, key, Value(constant=1)], 'put', 'root')
        self.assertEqual(len(first), 1)
        self.assertIsNone(first[0][0].maps[map_key].table_shape)
        second = checker.call(first[0][0], call, [table, allocator, key, Value(constant=1)], 'put', 'root')
        self.assertEqual(len(second), 2)
        for changed in ('capacity', 'table-dead', 'owner-dead', 'owner-uncertain', 'map-merged', 'table-write', 'receiver-write', 'entries'):
            with self.subTest(changed=changed):
                probe = clone_state(state)
                if changed == 'capacity':
                    probe.maps[map_key].table_shape = None
                elif changed == 'table-dead':
                    probe.status[next(iter(probe.maps[map_key].tables))] = (2, 1)
                elif changed == 'owner-dead':
                    probe.status['stack:gpa'] = (2, 1)
                elif changed == 'owner-uncertain':
                    probe.uncertain.add('stack:gpa')
                elif changed == 'map-merged':
                    probe.merges = frozenset({'test'})
                elif changed == 'entries':
                    probe.maps[map_key].entries = None
                elif changed == 'table-write':
                    region = next(iter(probe.maps[map_key].tables))
                    checker.memory_store(probe, Value(frozenset({Token(region, (), (1, 1))})), Value(constant=0))
                else:
                    old = checker.memory_load(probe, table)
                    checker.memory_store(probe, table, old)
                outcomes = checker.call(probe, call, [table, allocator, key, Value(constant=0)], 'put', 'root')
                self.assertEqual(len(outcomes), 2)

    def test_column_byte_count_is_one_observation_and_loses_identity_on_raw_writes_or_aging(self):
        args = [Instruction(str(i), 'arg', '', [], operands=(), result_type='usize') for i in range(2)]
        root = Function('root', [], args)
        checker = Checker({'root': [root]}, [], lambda _: '')
        checker.active = ['root']
        state = State(kind={'row': 'sqlite-row', 'slot': 'stack'})
        token = Token('row', (), (1, 1))
        row = aggregate((Value(frozenset({token})),))
        node = Instruction('3', 'call', '', [])
        def observe():
            [(_, column)] = checker.sqlite_effect(state, node, 'root', 'sqlite-column', [row, Value(constant=0)])
            return column.fields[3].length
        first = observe()
        second = observe()
        self.assertIsInstance(first, ObservedByteCount)
        self.assertNotEqual(first, second)
        left, right = (Operand('ref', arg.number) for arg in args)
        state.env['0'] = state.env['1'] = Value(constant=first)
        self.assertIs(checker.scalar(state, 'cmp_eq', (left, right), 'bool').constant, True)
        state.env['1'] = Value(constant=second)
        self.assertIsNone(checker.scalar(state, 'cmp_eq', (left, right), 'bool').constant)
        address = Value(frozenset({Token('slot', (), (1, 1))}))
        checker.memory_store(state, address, Value(length=first))
        checker.invalidate_raw_storage(state, address)
        self.assertIn('byte-count-storage-write', checker.unproven)
        self.assertTrue(checker.memory_load(state, address).poison)
        state.allocation_lengths['heap'] = first
        rename_state(state, first.region, first.region + '#0')
        self.assertIsNone(state.env['0'].constant)
        self.assertEqual(state.env['1'].constant, second)
        self.assertNotIn('heap', state.allocation_lengths)

    def test_sqlite_copy_preserves_provider_identity_through_release(self):
        args = [Instruction(str(i), 'arg', '', [], result_type=t, operands=())
                for i, t in enumerate(('mem.Allocator', '[]const u8'))]
        source = Instruction('0', 'arg', '', [], operands=(), result_type='root.Value')
        selector = Instruction('1', 'get_union_tag', '', [], operands=(Operand('ref', '0'),),
                          result_type='@typeInfo(root.Value).@"union".tag_type.?')
        branch = Instruction('2', 'switch_br', '', [[], []], operands=(Operand('ref', '1'),), switch_cases=(((3, 3), (4, 4)),))
        count = Instruction('4', 'arg', '', [], operands=(), result_type='usize')
        root = Function('root', [], [source, selector, branch, count])
        alloc = bound(Function('alloc', [], omitted_operand([args[0], count]), 'std:mem/Allocator.zig::@7994', source_digest=ALLOCATOR),
                      'mem.Allocator.alloc', 'fn (mem.Allocator, usize) error{OutOfMemory}![]u8')
        checker = Checker({'alloc': [alloc], **free_functions('free', '[]const u8'), **debug_provider_functions(CONSTRUCTOR_ID),
                           'root': [root]}, [], lambda _: '')
        checker.active = ['root']
        state = State(kind={'stack:gpa': 'stack', 'row': 'sqlite-row'}, reviewed_backings={'stack:gpa'})
        node = Instruction('3', 'call', '', [], operands=(Operand('function', 'free'),), result_type='void')
        row = aggregate((Value(frozenset({Token('row', (), (1, 1))})),))
        allocator = debug_allocator_handle()
        [(state, column)] = checker.sqlite_effect(state, node, 'root', 'sqlite-column', [row, Value(constant=0)])
        count_value = Value(constant=column.fields[3].length)
        allocate = Instruction('5', 'call', '', [], operands=(Operand('function', 'alloc'), Operand('ref', '3'),
                               Operand('ref', '4')), result_type='error{OutOfMemory}![]u8')
        (state, copied), (_, failure) = checker.call(state, allocate, [allocator, count_value], 'alloc', 'root')
        self.assertEqual(failure.exit_kind, 'error')
        storage, = copied.tokens
        copy = dataclasses.replace(column, fields=(*column.fields[:3], copied, copied), tokens=copied.tokens)
        moved = frozenset({Token('stack:other', (), (1, 1))})
        other_context = dataclasses.replace(allocator, tokens=moved,
                                            fields=(dataclasses.replace(allocator.fields[0], tokens=moved), allocator.fields[1]))
        released = ('none', 'other-constructor')
        for change in ('none', 'other-constructor', 'other-context', 'missing-provider', 'different-blob', 'overwritten-union',
                       'shortened', 'unknown-extent', 'aged'):
            with self.subTest(change=change):
                probe = clone_state(state)
                probe.kind['stack:other'] = 'stack'
                probe.reviewed_backings.add('stack:other')
                release = {'other-constructor': debug_allocator_handle('a' * 64), 'other-context': other_context}.get(change, allocator)
                value = copy
                if change == 'missing-provider':
                    del probe.allocation_providers[storage.region]
                elif change == 'different-blob':
                    value = dataclasses.replace(value, fields=(*value.fields[:4], Value()))
                elif change == 'overwritten-union':
                    value = aggregate(value.fields)
                elif change == 'unknown-extent':
                    del probe.allocation_lengths[storage.region]
                probe.env['0'] = value
                if change == 'aged':
                    rename_state(probe, storage.region, storage.region + '#summary')
                (_, selected), _ = checker.branch_states(probe, branch, branch.operands[0], 'probe')
                selected_union = selected.env['0']
                checker.unproven.clear()
                if selected_union.poison:
                    self.assertIn(change, ('different-blob', 'overwritten-union'))
                    continue
                payload = selected_union.fields[3]
                if change == 'shortened':
                    payload = dataclasses.replace(payload, length=1)
                outcomes = checker.call(selected, node, [release, payload], 'free', 'root')
                freed = [after for after, _ in outcomes if after.status]
                self.assertEqual(len(freed), int(change in released))
                self.assertEqual(bool(checker.unproven or checker.violations), change not in released)
                if change in released:
                    self.assertEqual(len(outcomes), 1)
                checker.violations.clear()


    def test_sqlite_column_default_arm_cannot_reenter_a_byte_payload_case(self):
        source = Instruction('0', 'arg', '', [], operands=(), result_type='root.Value')
        tag = Instruction('1', 'get_union_tag', '', [], operands=(Operand('ref', '0'),),
                          result_type='@typeInfo(root.Value).@"union".tag_type.?')
        split = Instruction('2', 'switch_br', '', [[], [], []], operands=(Operand('ref', '1'),),
                            switch_cases=(((3, 3),), ((4, 4),)))
        release = Instruction('3', 'switch_br', '', [[], []], operands=(Operand('ref', '1'),),
                              switch_cases=(((3, 3), (4, 4)),))
        checker = Checker({'root': [Function('root', [], [source, tag, split, release])]}, [], lambda _: '')
        checker.active = ['root']
        state = State(kind={'row': 'sqlite-row'})
        row = aggregate((Value(frozenset({Token('row', (), (1, 1))})),))
        [(state, column)] = checker.sqlite_effect(state, tag, 'root', 'sqlite-column', [row, Value(constant=0)])
        state.env['0'] = column
        text, blob, scalar = checker.branch_states(state, split, split.operands[0], 'root')
        for expected, (_, arm) in ((3, text), (4, blob)):
            selected = arm.env['0']
            self.assertEqual(selected.constant.members, ((expected, expected),))
            self.assertEqual(selected.tokens, column.fields[expected].tokens)
        other = scalar[1]
        self.assertEqual(other.env['0'].constant.members, ((0, 0), (1, 1), (2, 2)))
        self.assertFalse(other.env['0'].tokens)
        self.assertEqual([i for i, _ in checker.branch_states(other, release, release.operands[0], 'root')], [1])

    def test_text_sqlite_wrappers_require_a_verified_allocator(self):
        for name in ('root.Row.dupe', 'root.OwnedValue.deinit'):
            with self.subTest(name=name):
                ret = Instruction('1', 'ret', '@void_value', [])
                fn = Function(name, [], [ret])
                checker = Checker({name: [fn]}, ['root.'], lambda _: '', sqlite=True)
                checker.active = ['root']
                context = Value(frozenset({Token('stack:context', (), (1, 1))}))
                node = Instruction('0', 'call', name, [])
                checker.call(State(), node, [Value(), context], name, 'root')
                self.assertNotIn(name, checker.contract_instances)
                self.assertIn(name, checker.interpreted_instances)

    def test_sqlite_probe_signatures_select_reviewed_effects(self):
        cases = (
            (6554, ('root.OpenOptions',), 'error{Abort,Auth,Busy,Canceled,CantOpen,Constraint,Corrupt,DeadlineExceeded,Format,Full,Internal,Interrupted,InvalidPath,IoFailed,JournalModeRefused,Locked,Mismatch,Misuse,NoLargeFiles,NotADatabase,NotFound,OutOfMemory,Permission,Protocol,Range,ReadOnly,Schema,Sql,TooBig,Unexpected,UnsupportedMode}!root.Connection', 'sqlite-open'),
            (8816, ('*root.Connection',), 'error{StatementsOutstanding}!void', 'sqlite-close'),
            (10563, ('*root.Connection', '[]const u8'), 'error{Abort,Auth,Busy,Canceled,CantOpen,Constraint,Corrupt,DeadlineExceeded,EmptyStatement,Format,Full,Internal,Interrupted,IoFailed,Locked,Mismatch,Misuse,MultipleStatements,NoLargeFiles,NotADatabase,NotFound,OutOfMemory,Permission,Protocol,Range,ReadOnly,Schema,Sql,StatementTooLong,TooBig,Unexpected}!root.Statement', 'sqlite-prepare'),
            (17928, ('*root.Statement',), 'void', 'sqlite-finalize'),
            (18320, ('*const root.Statement', 'usize'), '?[]const u8', 'sqlite-parameter-name'),
            (20081, ('*root.Statement',), 'void', 'sqlite-reset'),
            (20388, ('*root.Statement',), 'error{Abort,Auth,Busy,Canceled,CantOpen,Constraint,Corrupt,DeadlineExceeded,Format,Full,Internal,Interrupted,IoFailed,Locked,Mismatch,Misuse,NoLargeFiles,NotADatabase,NotFound,OutOfMemory,Permission,Protocol,Range,ReadOnly,Schema,Sql,TooBig,Unexpected}!?root.Row', 'sqlite-step'),
            (21559, ('root.Row', 'usize'), 'error{Abort,Auth,Busy,Canceled,CantOpen,Constraint,Corrupt,DeadlineExceeded,Format,Full,Internal,Interrupted,IoFailed,Locked,Mismatch,Misuse,NoLargeFiles,NotADatabase,NotFound,OutOfMemory,Permission,Protocol,Range,ReadOnly,Schema,Sql,TooBig,Unexpected}!root.Value', 'sqlite-column'),
        )
        names = {6554: 'root.Connection.openMemory', 8816: 'root.Connection.close', 10563: 'root.Connection.prepare',
                 17928: 'root.Statement.finalize', 18320: 'root.Statement.parameterName', 20081: 'root.Statement.reset',
                 20388: 'root.Statement.step', 21559: 'root.Row.column'}
        for offset, parameters, result, effect in cases:
            with self.subTest(effect=effect):
                function = bound(Function(names[offset], [], [], f'dep/sqlite:root.zig::@{offset}', 'root.zig'),
                                 names[offset], f'fn ({", ".join(parameters)}) {result}')
                self.assertEqual(structured_contract(function, result, {})[1], effect)

    def test_sqlite_declarations_bind_by_exact_identity_alone(self):
        result = '?[]const u8'
        function = bound(Function('parameterName', [], [], 'dep/sqlite:root.zig::@18320', 'root.zig'),
                         'root.Statement.parameterName', 'fn (*const root.Statement, usize) ?[]const u8')
        self.assertEqual(structured_contract(function, result, {})[1], 'sqlite-parameter-name')
        for declaration in ('dep/other:root.zig::@18320', 'dep/sqlite:other.zig::@18320'):
            self.assertIsNone(structured_contract(dataclasses.replace(function, declaration=declaration), result, {}))
        for changed in identity_changes(function).values():
            self.assertIsNone(structured_contract(changed, result, {}))
        self.assertIsNone(structured_contract(function, '[]const u8', {}))
        mutable = dataclasses.replace(function.binding, signature='fn (*root.Statement, usize) ?[]const u8')
        self.assertIsNone(structured_contract(dataclasses.replace(function, binding=mutable), result, {}))

    def test_sqlite_open_requires_null_diagnostic_in_structured_options(self):
        checker = Checker({}, [], lambda _: '', sqlite=True)
        node = Instruction('1', 'call', '', [], operands=(), result_type='void')
        options = lambda diagnostic: Operand('aggregate', (
            Operand('constant', 2, 'root.Mode'), Operand('constant', 0, 'u31'),
            Operand('constant', 0, 'root.Journal'), Operand('aggregate', (), 'root.Limits'),
            diagnostic), 'root.OpenOptions')
        for diagnostic, supported in (
            (Operand('constant', None, '?*root.Diagnostic'), True),
            (Operand('static_address', 'root:pair.zig::@42', '*root.Diagnostic'), False),
            (Operand('undefined', None, '?*root.Diagnostic'), False),
            (Operand('ref', '0'), False),
        ):
            with self.subTest(diagnostic=diagnostic):
                state = State(env={'0': Value()})
                checker.unproven.clear()
                result = checker.sqlite_effect(state, node, 'main', 'sqlite-open',
                                               [checker.value(state, options(diagnostic))])
                self.assertEqual('sqlite-open-options' not in checker.unproven, supported)
                self.assertEqual(result[0][1].poison, not supported)

    def test_aggregate_store_preserves_initialized_and_undefined_fields(self):
        source = SourceLocation('pair.zig', 1, 1)
        literal = Operand('aggregate', (Operand('constant', 7, 'u8'),
                                       Operand('aggregate', (Operand('undefined', None, '*u8'),), 'Inner')), 'Outer')
        nodes = [Instruction('0', 'alloc', '', [], operands=(), source=source, result_type='*Outer'),
                 Instruction('1', 'store_safe', '', [], operands=(Operand('ref', '0'), literal), source=source)]
        checker = Checker({}, [], lambda _: '')
        state = State()
        for node in nodes:
            checker.instruction(state, node, 'main', 1)
        loaded = checker.memory_load(state, state.env['0'])
        self.assertEqual(loaded.fields[0].constant, 7)
        self.assertEqual(loaded.fields[1].fields[0].initialization, 'partial')
        checker.use(state, loaded.fields[1].fields[0])
        self.assertIn('unknown-provenance', checker.unproven)

    def test_field_left_out_of_an_undefined_aggregate_stays_uninitialized(self):
        source = SourceLocation('pair.zig', 1, 1)
        ref = lambda index: Operand('ref', str(index))
        def node(index, tag, operands=(), result_type=None):
            return Instruction(str(index), tag, '', [], operands=tuple(operands), source=source, result_type=result_type)
        def read_right(written: tuple[int, ...], whole: Operand) -> tuple[Value, Checker]:
            nodes = [node(0, 'alloc', (), '*Pair'), node(1, 'store_safe', (ref(0), whole))]
            for field in written:
                nodes += [node(10 + field, f'struct_field_ptr_index_{field}', (ref(0),), '*u8'),
                          node(20 + field, 'store_safe', (ref(10 + field), Operand('constant', field + 1, 'u8')))]
            nodes.append(node(30, 'struct_field_ptr_index_1', (ref(0),), '*u8'))
            checker = Checker({}, [], lambda _: '')
            state = State()
            for instruction in nodes:
                checker.instruction(state, instruction, 'main', 1)
            loaded = checker.memory_load(state, state.env['30'])
            checker.use(state, loaded)
            return loaded, checker
        undefined = Operand('undefined', None, 'Pair')
        loaded, checker = read_right((0,), undefined)
        self.assertEqual(loaded.initialization, 'partial')
        self.assertTrue(loaded.poison)
        self.assertIn('unknown-provenance', checker.unproven)
        loaded, checker = read_right((0, 1), undefined)
        self.assertEqual((loaded.constant, loaded.initialization, loaded.poison), (2, 'definite', False))
        self.assertEqual(checker.unproven, set())
        loaded, checker = read_right((), undefined)
        self.assertEqual(loaded.initialization, 'partial')
        self.assertIn('unknown-provenance', checker.unproven)
        known = Operand('aggregate', (Operand('constant', 5, 'u8'), Operand('constant', 6, 'u8')), 'Pair')
        loaded, checker = read_right((0,), known)
        self.assertEqual((loaded.constant, loaded.initialization), (6, 'definite'))
        self.assertEqual(checker.unproven, set())

    def test_callee_local_stored_in_caller_memory_is_a_stack_escape(self):
        ref = lambda index: Operand('ref', str(index))
        def node(index, tag, operands=(), result_type=None, line=1):
            return Instruction(str(index), tag, '', [], operands=tuple(operands), result_type=result_type,
                               source=SourceLocation('frame.zig', line, index + 1))
        def check(setter: list[Instruction]) -> dict:
            set_fn = Function('set', [], setter, 'root:frame.zig::set', 'frame.zig')
            main = Function('main', [], [
                node(0, 'alloc', (), '*u8', line=10), node(1, 'store_safe', (ref(0), Operand('constant', 0, 'u8')), line=10),
                node(2, 'alloc', (), '*Context', line=11), node(3, 'struct_field_ptr_index_0', (ref(2),), '**u8', line=11),
                node(4, 'store_safe', (ref(3), ref(0)), line=11),
                node(5, 'call', (Operand('function', 'set'), ref(2), ref(0)), 'void', line=12),
                node(6, 'struct_field_ptr_index_0', (ref(2),), '**u8', line=13), node(7, 'load', (ref(6),), '*u8', line=13),
                node(8, 'load', (ref(7),), 'u8', line=13), node(9, 'ret_safe', (Operand('constant', None, 'void'),), line=14)],
                'root:frame.zig::main', 'frame.zig')
            return Checker({'set': [set_fn], 'main': [main]}, [], lambda _: '').check('main')
        prefix = [node(0, 'arg', (), '*Context', line=2), node(1, 'arg', (), '*u8', line=2),
                  node(2, 'alloc', (), '*u8', line=3), node(3, 'store_safe', (ref(2), Operand('constant', 7, 'u8')), line=3),
                  node(4, 'struct_field_ptr_index_0', (ref(0),), '**u8', line=4)]
        ret = node(9, 'ret_safe', (Operand('constant', None, 'void'),), line=5)
        escaping = check(prefix + [node(5, 'store_safe', (ref(4), ref(2)), line=4), ret])
        self.assertEqual(escaping['verdict'], 'rejected')
        self.assertEqual(escaping['violations'], [('R3', (3, 3, 'frame.zig'), (5, 10, 'frame.zig'), (5, 10, 'frame.zig'))])
        self.assertEqual(check(prefix + [node(5, 'store_safe', (ref(4), ref(1)), line=4), ret])['verdict'], 'accepted')
        restored = check(prefix + [node(5, 'store_safe', (ref(4), ref(2)), line=4),
                                   node(6, 'store_safe', (ref(4), ref(1)), line=4), ret])
        self.assertEqual(restored['verdict'], 'accepted')

    def test_error_union_literal_preserves_exit_and_payload_provenance(self):
        checker = Checker({}, [], lambda _: '')
        state = State()
        error = checker.value(state, Operand('error_union_error', 'Shared', 'error{Shared}!void'))
        self.assertEqual(error.exit_kind, 'error')
        payload = Operand('static_address', 'root:pair.zig::@42', '*u8')
        success = checker.value(state, Operand('error_union_payload', (payload,), 'error{Shared}!*u8'))
        self.assertEqual(success.exit_kind, 'success')
        self.assertTrue(success.tokens)
        unknown = checker.value(state, Operand('error_union_payload', (Operand('unsupported', 'payload'),), 'error{Shared}!*u8'))
        self.assertTrue(unknown.poison)
        self.assertIn('unsupported-structured-operand', checker.unproven)

    def test_named_error_survives_forwarding_and_catch(self):
        location = SourceLocation('errors.zig', 1, 1)
        fault = 'error{Keep,Drop}'
        failure = fault + '!void'
        ref = Operand('ref', '0')
        keep = Operand('error', 'Keep', fault)

        def node(index, tag, operands=(), result_type='void'):
            return Instruction(str(index), tag, '', [], operands=tuple(operands), source=location, result_type=result_type)

        def function(name, body):
            return Function(name, [], body, 'root:errors.zig::' + name)

        leaf = function('leaf', [node(0, 'arg', result_type=fault),
                                 node(1, 'wrap_errunion_err', (ref,), failure),
                                 node(2, 'ret_safe', (Operand('ref', '1'),))])
        forward = function('forward', [node(0, 'arg', result_type=fault),
                                       node(1, 'call', (Operand('function', 'leaf'), ref), failure),
                                       node(2, 'ret_safe', (Operand('ref', '1'),))])
        for comparison, same, different in [('cmp_eq', True, False), ('cmp_neq', False, True)]:
            caller = function('caller', [node(0, 'arg', result_type=fault),
                                         node(1, 'call', (Operand('function', 'forward'), ref), failure),
                                         node(2, 'unwrap_errunion_err', (Operand('ref', '1'),), fault),
                                         node(3, comparison, (Operand('ref', '2'), keep), 'bool'),
                                         node(4, 'ret_safe', (Operand('ref', '3'),))])
            checker = Checker({f.name: [f] for f in (leaf, forward, caller)}, [], lambda _: '')
            for operand, expected in [(keep, same), (Operand('error', 'Drop', fault), different), (None, None)]:
                with self.subTest(comparison=comparison, operand=operand):
                    checker.active = [caller.name]
                    state = State()
                    argument = checker.value(state, operand) if operand else Value()
                    normal, errors = checker.function(caller, state, [argument], caller.name)
                    self.assertFalse(errors)
                    self.assertFalse(checker.unproven)
                    self.assertEqual([value.constant for _, value in normal], [expected])

    def test_unsupported_aggregate_leaf_is_unproven(self):
        source = SourceLocation('pair.zig', 1, 1)
        literal = Operand('aggregate', (Operand('unsupported', 'pointer'),), 'Outer')
        checker = Checker({}, [], lambda _: '')
        state = State()
        checker.instruction(state, Instruction('0', 'alloc', '', [], operands=(), source=source, result_type='*Outer'), 'main', 1)
        checker.instruction(state, Instruction('1', 'store_safe', '', [], operands=(Operand('ref', '0'), literal), source=source), 'main', 1)
        self.assertIn('unsupported-structured-operand', checker.unproven)

    def test_byte_slices_have_shared_static_provenance_and_bounded_lengths(self):
        checker = Checker({}, [], lambda _: '')
        state = State()
        first = checker.value(state, Operand('byte_slice', 8, '[]const u8'))
        other = checker.value(state, Operand('byte_slice', 3, '[]const u8'))
        empty = checker.value(state, Operand('byte_slice', 0, '[]const u8'))
        self.assertEqual((first.length, other.length, empty.length), (8, 3, 'zero'))
        self.assertEqual(next(iter(first.tokens)).region, next(iter(other.tokens)).region)
        checker.use(state, first)
        self.assertFalse(checker.unproven)
        checker.use(state, first, write=True)
        self.assertIn('immutable-storage-write', checker.unproven)
        checker.unproven.clear()
        checker.free(state, empty, Value(), 'many', (1, 1))
        self.assertFalse(checker.violations)
        checker.free(state, first, Value(), 'many', (1, 1))
        self.assertEqual({violation[0] for violation in checker.violations}, {'R2'})

    def test_sqlite_prepare_accepts_proven_literal_sql(self):
        checker = Checker({}, [], lambda _: '', sqlite=True)
        state = State(kind={'connection': 'sqlite-connection'})
        wrapper = Value(frozenset({Token('wrapper', (), (1, 1))}))
        handle = Value(frozenset({Token('connection', (), (1, 1))}))
        checker.memory_store(state, wrapper, aggregate((handle, Value(constant=False))))
        literal = checker.value(state, Operand('byte_slice', 40, '[]const u8'))
        node = Instruction('1', 'call', '', [])
        _, statement = checker.sqlite_effect(state, node, 'main', 'sqlite-prepare', [wrapper, literal])[0]
        self.assertFalse(checker.unproven)
        self.assertEqual(len(statement.fields), 2)
        self.assertEqual(state.kind[next(iter(statement.fields[1].tokens)).region], 'sqlite-statement')

    def test_static_address_has_lifetime_but_unknown_contents(self):
        checker = Checker({}, [], lambda _: '')
        state = State()
        pointer = checker.value(state, Operand('static_address', 'root:pair.zig::@42', '*u8'))
        checker.use(state, pointer)
        self.assertFalse(checker.unproven)
        checker.use(state, checker.memory_load(state, pointer))
        self.assertIn('unknown-provenance', checker.unproven)

        checker.free(state, pointer, pointer, 'one', state.loc)
        self.assertEqual({item[0] for item in checker.violations}, {'R2'})

    def test_generated_trace_bookkeeping_keeps_ordinary_memory_analysis(self):
        marker = 'error_trace_bookkeeping'
        ref = lambda index: Operand('ref', str(index))
        def run(marked, dangling=False):
            origin = marker if marked else None
            nodes = [
                Instruction('0', 'alloc', '', [], operands=(), origin=origin),
                Instruction('1', 'alloc', '', [], operands=(), origin=origin),
                Instruction('2', 'struct_field_ptr_index_1', '', [], operands=(ref(1),), result_type='*u8', origin=origin),
                Instruction('3', 'array_to_slice', '', [], operands=(ref(0),), origin=origin),
                Instruction('4', 'store', '', [], operands=(ref(2), ref(3)), origin=origin),
                Instruction('5', 'set_err_return_trace', '', [], operands=(ref(1),), origin=origin),
                Instruction('7', 'err_return_trace', '', [], operands=(), result_type='*lang.StackTrace', origin=origin),
                Instruction('6', 'ret', '', [], operands=(Operand('constant', None, 'void'),)),
            ]
            fn = Function('trace', [], nodes)
            checker = Checker({'trace': [fn]}, [], lambda _: '')
            if not dangling:
                return checker.check('trace')
            state = State()
            for node in nodes[:2]:
                checker.instruction(state, node, 'trace', 1)
            state.status[next(iter(state.env['1'].tokens)).region] = (1, 1)
            checker.instruction(state, nodes[5], 'trace', 1)
            return checker
        self.assertEqual(run(True)['verdict'], 'accepted')
        self.assertIn('missing-source', run(False)['unproven'])
        self.assertIn('unsupported:err_return_trace', run(False)['unproven'])
        self.assertTrue(run(True, dangling=True).violations)

    def check_parameter_allocator(self, operations: tuple[tuple[str, int], ...]):
        source = SourceLocation('helper.zig', 2, 5)

        def node(index, tag, operands=(), result_type=None):
            return Instruction(str(index), tag, '', [], operands=tuple(operands), source=source, result_type=result_type)

        body = [node(0, 'arg', result_type='mem.Allocator'), node(1, 'arg', result_type='mem.Allocator'),
                node(2, 'arg', result_type='*u8'),
                node(4, 'aggregate_init', (Operand('constant', None, 'type'), Operand('ref', '2'),
                                           Operand('constant', None, '*const mem.Allocator.VTable')), 'mem.Allocator'),
                node(5, 'alloc', result_type='*mem.Allocator'),
                node(6, 'store', (Operand('ref', '5'), Operand('ref', '0'))),
                node(7, 'load', (Operand('ref', '5'),), 'mem.Allocator'),
                node(8, 'struct_field_ptr_index_0', (Operand('ref', '5'),), '**anyopaque'),
                node(9, 'store', (Operand('ref', '8'), Operand('ref', '2'))),
                node(3, 'load', (Operand('ref', '5'),), 'mem.Allocator')]
        allocation = None
        for index, (operation, allocator) in enumerate(operations, start=10):
            if operation == 'create':
                body.append(node(index, 'call', (Operand('function', CREATE_ID), Operand('ref', str(allocator))),
                                 'error{OutOfMemory}!*u8'))
                failure = Instruction(str(index + 200), 'ret', '', [], operands=(Operand('constant', None, 'void'),), source=source)
                body.append(Instruction(str(index + 100), 'try', '', [[failure]], operands=(Operand('ref', str(index)),),
                                        source=source, result_type='*u8'))
                allocation = str(index + 100)
            else:
                target = allocation if operation == 'destroy-new' else '2'
                body.append(node(index, 'call', (Operand('function', DESTROY_ID), Operand('ref', str(allocator)),
                                                 Operand('ref', target)), 'void'))
        body.append(node(99, 'ret', (Operand('constant', None, 'void'),)))
        unsupported = node(9, 'unparsed', (Operand('unsupported', 'callee body'),))
        functions = {
            ROOT_ID: [Function(ROOT_ID, [], body, 'root:helper.zig::take', 'helper.zig')],
            CREATE_ID: [Function(CREATE_ID, [], create_body(), 'std:mem/Allocator.zig::@6009', 'mem/Allocator.zig', ALLOCATOR,
                                 target='x86_64-linux.5.10...7.2-musl')],
            DESTROY_ID: [Function(DESTROY_ID, [], destroy_body(), 'std:mem/Allocator.zig::@7141', 'mem/Allocator.zig', ALLOCATOR,
                                  target='x86_64-linux.5.10...7.2-musl')],
        }
        return Checker(functions, [], lambda _: '').check(ROOT_ID)

    def test_parameter_allocator_frees_through_the_interface_contract(self):
        result = self.check_parameter_allocator((('destroy', 0),))
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['contract_instances'], [])
        self.assertEqual(result['contracts'], ['std:mem/Allocator.zig::mem.Allocator.VTable'])
        self.assertIn(('free-capable', f'param:{ROOT_ID}:2', (), (f'param:{ROOT_ID}:0',)), result['requirements'])
        self.assertIn(('allocator-interface', f'param:{ROOT_ID}:0', (), ()), result['requirements'])

    def test_parameter_allocator_frees_its_own_allocation(self):
        result = self.check_parameter_allocator((('create', 0), ('destroy-new', 0)))
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['contracts'], ['std:mem/Allocator.zig::mem.Allocator.VTable'])
        self.assertEqual(result['requirements'], [('allocator-interface', f'param:{ROOT_ID}:0', (), ())])

    def test_parameter_allocator_double_free_is_rejected(self):
        result = self.check_parameter_allocator((('create', 0), ('destroy-new', 0), ('destroy-new', 0)))
        self.assertEqual(result['verdict'], 'rejected')

    def test_allocator_built_over_a_parameter_context_stays_unproven(self):
        result = self.check_parameter_allocator((('create', 4), ('destroy-new', 4)))
        self.assertEqual(result['verdict'], 'unproven')
        self.assertEqual(result['contract_instances'], [])
        self.assertNotIn('allocator-interface', [requirement[0] for requirement in result['requirements']])

    def test_copied_parameter_allocator_keeps_its_identity(self):
        result = self.check_parameter_allocator((('create', 7), ('destroy-new', 0)))
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['requirements'], [('allocator-interface', f'param:{ROOT_ID}:0', (), ())])

    def test_repointed_parameter_allocator_copy_stays_unproven(self):
        for operations in ((('create', 3), ('destroy-new', 3)), (('create', 0), ('destroy-new', 3)),
                           (('create', 3), ('destroy-new', 0))):
            with self.subTest(operations=operations):
                result = self.check_parameter_allocator(operations)
                self.assertEqual(result['verdict'], 'unproven')
                self.assertIn('unresolved-callee', result['unproven'])

    def test_parameter_allocator_identity_separates_parameters(self):
        result = self.check_parameter_allocator((('create', 0), ('destroy-new', 1)))
        self.assertNotEqual(result['verdict'], 'accepted')

    def test_shared_transfers_keep_cross_file_locations_and_trust(self):
        valid = self.check_allocation(stale=False)
        self.assertEqual(valid['verdict'], 'accepted')
        stale = self.check_allocation(stale=True)
        self.assertEqual(stale['verdict'], 'rejected')
        self.assertEqual(stale['violations'], [
            ('R1', (2, 5, 'pair.zig'), (9, 14, 'release.zig', 'inline at pair.zig:10:3-10:11, cleanup', 9, 22), (7, 5, 'pair.zig')),
        ])
        self.assertEqual(stale['contracts'], ['std:heap/debug_allocator.zig::@14227', 'std:mem/Allocator.zig::mem.Allocator.VTable'])
        self.assertEqual(stale['contract_instances'], ['1' * 64, '4' * 64])

    def test_inline_expansion_applies_teardown_once(self):
        for stale in (False, True):
            with self.subTest(stale=stale):
                flat = self.check_allocation(stale=stale)
                nested = self.check_allocation(stale=stale, inline_block=True)
                for key in ('verdict', 'violations', 'unproven', 'contract_instances', 'requirements'):
                    self.assertEqual(nested[key], flat[key], key)

    def test_liveness_preserves_a_stored_alias_after_free(self):
        self.assertEqual(self.check_allocation(stale=False, through_slot=True)['verdict'], 'accepted')
        stale = self.check_allocation(stale=True, through_slot=True)
        self.assertEqual(stale['verdict'], 'rejected')
        self.assertEqual(stale['violations'], [
            ('R1', (2, 5, 'pair.zig'), (9, 14, 'release.zig', 'inline at pair.zig:10:3-10:11, cleanup', 9, 22), (7, 5, 'pair.zig')),
        ])

    def test_liveness_preserves_later_argument_binding(self):
        source = SourceLocation('pair.zig', 2, 5)
        body = [
            Instruction('0', 'arg', '', [], operands=(), source=source, result_type='bool'),
            Instruction('1', 'arg', '', [], operands=(), source=source, result_type='*u8'),
            Instruction('2', 'load', '', [], operands=(Operand('ref', '1'),),
                        source=source, result_type='u8'),
            Instruction('3', 'ret', '', [], operands=(Operand('ref', '2'),), source=source),
        ]
        fn = Function('root-id', [], body, 'root:pair.zig::read', 'pair.zig')
        result = Checker({fn.name: [fn]}, [], lambda _: '').check(fn.name)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertIn(('live', 'param:root-id:1', (), ()), result['requirements'])

    def test_allocation_requires_the_reviewed_backing(self):
        for result in (self.check_allocation(stale=False, backing_digest='0' * 64),
                       self.check_allocation(stale=False, backing_table='root:other.zig::@406')):
            self.assertEqual(result['verdict'], 'unproven')
            self.assertIn('allocator-backing', result['unproven'])
            self.assertEqual(result['contracts'], ['std:heap/debug_allocator.zig::@14227', 'std:mem/Allocator.zig::mem.Allocator.VTable'])

    def test_edited_debug_allocator_definer_is_interpreted_without_trust(self):
        for change in ('declaration_sha256', 'source_digest'):
            with self.subTest(change=change):
                result = self.check_allocation(stale=False, definer_change=change)
                self.assertEqual(result['verdict'], 'unproven')
                self.assertIn('unresolved-callee', result['unproven'])
                self.assertNotIn('allocator-backing', result['unproven'])
                self.assertNotIn('std:heap/debug_allocator.zig::@14227', result['contracts'])
                self.assertEqual(result['contract_instances'], [])

    def test_destroy_of_another_size_leaves_the_allocation_live(self):
        result = self.check_allocation(stale=True, destroy_type='*u16')
        self.assertEqual(result['verdict'], 'unproven')
        self.assertEqual(result['unproven'], ['free-extent'])
        self.assertEqual(result['violations'], [])

    def test_ordered_effects_keep_the_reviewed_backing(self):
        for walked in (False, True):
            with self.subTest(walked=walked):
                result = self.check_allocation(stale=False, stack_free=True, walked=walked)
                self.assertEqual(result['verdict'], 'rejected')
                self.assertEqual(result['unproven'], [])
                self.assertEqual([violation[0] for violation in result['violations']], ['R2'])

    def test_wrappers_are_interpreted_whatever_their_declaration_digest(self):
        result = self.check_allocation(stale=False, declaration_digest='f' * 64)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['contract_instances'], ['1' * 64, '4' * 64])
