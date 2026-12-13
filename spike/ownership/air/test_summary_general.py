import dataclasses
import unittest

import summary as S
import summary_infer as I
from summary_apply import integer_fields
from checker import Checker, NullPointer, State, Token, Value
from parser import FieldOrigin, Function, Instruction, Operand, SourceLocation
from test_container_bindings import ALLOCATOR, bound
from test_structured_checker import create_body, destroy_body

CREATE = 'c' * 64
DESTROY = 'd' * 64
PRINT = 'e' * 64
ALLOCATOR_TYPE = 'mem.Allocator'


def ref(number: int) -> Operand:
    return Operand('ref', str(number))


def call(function: str, *operands: Operand) -> tuple[Operand, ...]:
    return (Operand('function', function), *operands)


def inst(number: int, tag: str, operands: tuple[Operand, ...] = (), result_type: str = 'void',
         arms: tuple[list[Instruction], ...] = ()) -> Instruction:
    return Instruction(str(number), tag, '', [list(arm) for arm in arms], operands=tuple(operands), result_type=result_type,
                       source=SourceLocation('general.zig', number + 1, 1))


def arg(number: int, result_type: str) -> Instruction:
    return inst(number, 'arg', (), result_type)


def ret(number: int, value: Operand | None = None) -> Instruction:
    return inst(number, 'ret_safe', (value if value is not None else Operand('constant', None, 'void'),), 'noreturn')


def function(name: str, *body: Instruction) -> Function:
    return Function(name, [], list(body), declaration=f'root:general.zig::@{name}')


def allocator_functions() -> dict[str, list[Function]]:
    target = 'x86_64-linux.5.10...7.2-musl'
    create = Function(CREATE, [], create_body(), 'std:mem/Allocator.zig::@6009', 'mem/Allocator.zig', ALLOCATOR, target=target)
    destroy = Function(DESTROY, [], destroy_body(), 'std:mem/Allocator.zig::@7141', 'mem/Allocator.zig', ALLOCATOR, target=target)
    return {CREATE: [create], DESTROY: [destroy]}


def create(number: int, allocator: int) -> list[Instruction]:
    return [inst(number, 'call', call(CREATE, ref(allocator)), 'error{OutOfMemory}!*u8'),
            inst(number + 1, 'try', (ref(number),), '*u8', ([inst(number + 2, 'unreach', (), 'noreturn')],))]


def destroy(number: int, allocator: int, pointer: int) -> Instruction:
    return inst(number, 'call', call(DESTROY, ref(allocator), ref(pointer)), 'void')


def run(functions: dict[str, list[Function]], root: str, summaries: str, **options) -> tuple[dict, Checker]:
    checker = Checker({**allocator_functions(), **functions}, [], lambda _: '', summaries=summaries, **options)
    return checker.check(root), checker


def outcome(report: dict) -> tuple:
    return report['verdict'], report['violations'], report['unproven'], report['contracts'], report['requirements']


class GeneralSummaryTests(unittest.TestCase):
    def compare(self, functions: dict[str, list[Function]], root: str = 'root', **options) -> tuple[dict, Checker]:
        reference, _ = run(functions, root, 'off', **options)
        report, checker = run(functions, root, 'general', **options)
        self.assertEqual(outcome(report), outcome(reference))
        return report, checker

    def test_nested_break_carries_pointer_to_the_target_block(self):
        escape = inst(3, 'br', (ref(1), ref(0)), 'noreturn')
        inner = inst(2, 'block', (), 'noreturn', ([escape],))
        root = function('root', inst(0, 'alloc', (), '*u8'),
                        inst(1, 'block', (), '*u8', ([inner],)), ret(4, ref(1)))
        report, _ = self.compare({'root': [root]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual([event[0] for event in report['violations']], ['R3'])

    def test_nested_break_preserves_integer_zero_in_an_optional(self):
        jump = inst(4, 'br', (ref(2), ref(1)), 'noreturn')
        inner = inst(3, 'block', (), 'noreturn', ([jump],))
        root = function('root', inst(0, 'alloc', (), '*u8'),
                        inst(1, 'wrap_optional', (Operand('constant', 0, 'u32'),), '?u32'),
                        inst(2, 'block', (), '?u32', ([inner],)),
                        inst(5, 'is_non_null', (ref(2),), 'bool'),
                        inst(6, 'cond_br', (ref(5),), 'noreturn', ([ret(7)], [ret(8, ref(0))])))
        report, _ = self.compare({'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')

    def test_lazy_input_regions_name_paths_and_collapse_past_the_depth_limit(self):
        reader = function('reader', arg(0, '****u8'), inst(1, 'load', (ref(0),), '***u8'), inst(2, 'load', (ref(1),), '**u8'),
                          inst(3, 'load', (ref(2),), '*u8'), inst(4, 'load', (ref(3),), 'u8'), ret(5, ref(4)))
        root = function('root', inst(0, 'alloc', (), '****u8'), inst(1, 'call', call('reader', ref(0)), 'u8'), ret(2))
        _, checker = run({'reader': [reader], 'root': [root]}, 'root', 'general')
        entry = checker.engine.memo.entries['reader']
        self.assertIsInstance(entry, I.Opaque)
        self.assertEqual(entry.reason, 'family-input')
        shallow = function('shallow', arg(0, '**u8'), inst(1, 'load', (ref(0),), '*u8'), inst(2, 'load', (ref(1),), 'u8'), ret(3, ref(2)))
        _, checker = run({'shallow': [shallow], 'root': [root]}, 'root', 'general')
        checker.engine.entry('shallow')
        entry = checker.engine.memo.entries['shallow']
        self.assertIsInstance(entry, I.Inferred)
        deref = S.Path(S.Param(0), (S.Deref(),))
        self.assertEqual({(S.path_key(item.path), item.shape) for item in entry.inputs},
                         {(S.path_key(S.Path(S.Param(0))), 'token'), (S.path_key(deref), 'token'),
                          (S.path_key(S.Path(S.Param(0), (S.Deref(), S.Deref()))), 'scalar')})
        normal, = entry.exits
        self.assertEqual([type(step.event) for step in normal.steps], [S.Use, S.Use])

    def test_use_event_replays_a_read_of_freed_storage(self):
        reader = function('reader', arg(0, '*u8'), inst(1, 'load', (ref(0),), 'u8'), ret(2, ref(1)))
        root = function('root', arg(0, ALLOCATOR_TYPE), *create(1, 0), destroy(4, 0, 2),
                        inst(5, 'call', call('reader', ref(2)), 'u8'), ret(6))
        report, checker = self.compare({'reader': [reader], 'root': [root]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual(dict(checker.engine.applied), {CREATE: 1, DESTROY: 1, 'reader': 1})

    def test_free_event_replays_through_the_caller_allocator(self):
        release = function('release', arg(0, ALLOCATOR_TYPE), arg(1, '*u8'), destroy(2, 0, 1), ret(3))
        root = function('root', arg(0, ALLOCATOR_TYPE), *create(1, 0), inst(4, 'call', call('release', ref(0), ref(2)), 'void'),
                        inst(5, 'load', (ref(2),), 'u8'), ret(6))
        report, checker = self.compare({'release': [release], 'root': [root]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual(dict(checker.engine.applied), {CREATE: 1, 'release': 1})

    def test_store_event_writes_the_caller_cell(self):
        put = function('put', arg(0, '**u8'), arg(1, '*u8'), inst(2, 'store_safe', (ref(0), ref(1))), ret(3))
        root = function('root', arg(0, ALLOCATOR_TYPE), inst(1, 'alloc', (), '**u8'), *create(2, 0),
                        inst(5, 'call', call('put', ref(1), ref(3)), 'void'), destroy(6, 0, 3),
                        inst(7, 'load', (ref(1),), '*u8'), inst(8, 'load', (ref(7),), 'u8'), ret(9))
        report, checker = self.compare({'put': [put], 'root': [root]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual(dict(checker.engine.applied), {CREATE: 1, DESTROY: 1, 'put': 1})

    def test_alloc_event_names_the_region_as_body_interpretation_does(self):
        make = function('make', arg(0, ALLOCATOR_TYPE), inst(1, 'call', call(CREATE, ref(0)), 'error{OutOfMemory}!*u8'), ret(2, ref(1)))
        root = function('root', arg(0, ALLOCATOR_TYPE), inst(1, 'call', call('make', ref(0)), 'error{OutOfMemory}!*u8'),
                        inst(2, 'try', (ref(1),), '*u8', ([inst(3, 'unreach', (), 'noreturn')],)),
                        destroy(4, 0, 2), destroy(5, 0, 2), ret(6))
        report, checker = self.compare({'make': [make], 'root': [root]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual(report['violations'][0][0], 'R2')
        self.assertEqual(dict(checker.engine.applied), {DESTROY: 2, 'make': 1})
        entry = checker.engine.memo.entries['make']
        self.assertEqual({exit.kind for exit in entry.summary.exits}, {'normal', 'error'})

    def test_diag_event_replays_an_internal_violation(self):
        bad = function('bad', arg(0, ALLOCATOR_TYPE), *create(1, 0), destroy(4, 0, 2), inst(5, 'load', (ref(2),), 'u8'), ret(6))
        root = function('root', arg(0, ALLOCATOR_TYPE), inst(1, 'call', call('bad', ref(0)), 'void'), ret(2))
        report, checker = self.compare({'bad': [bad], 'root': [root]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual(dict(checker.engine.applied), {'bad': 1})
        normal, = checker.engine.memo.entries['bad'].exits
        self.assertIn(S.Diag, [type(step.event) for step in normal.steps if isinstance(step, I.EventStep)])

    def test_exhausted_inference_is_the_top_record(self):
        body = [arg(0, 'u8')] + [inst(number, 'add', (ref(0), Operand('constant', 1, 'u8')), 'u8') for number in range(1, 40)]
        long = function('long', *body, ret(40))
        root = function('root', arg(0, 'u8'), inst(1, 'call', call('long', ref(0)), 'void'), ret(2))
        report, checker = self.compare({'long': [long], 'root': [root]}, visit_budget=20)
        self.assertEqual(report['unproven'], ['budget:visits'])
        entry = checker.engine.memo.entries['long']
        self.assertTrue(all(exit.effects.events == (S.Unproven('budget:visits', None),) for exit in entry.summary.exits))
        self.assertLess(report['visits'], 20)

    def test_inference_is_charged_to_its_own_context(self):
        body = [arg(0, '*u8'), inst(1, 'load', (ref(0),), 'u8')]
        body += [inst(number, 'add', (ref(number - 1), Operand('constant', 1, 'u8')), 'u8') for number in range(2, 30)]
        many = function('many', *body, ret(30))
        root = function('root', inst(0, 'alloc', (), '*u8'), inst(1, 'call', call('many', ref(0)), 'void'),
                        inst(2, 'call', call('many', ref(0)), 'void'), ret(3))
        reference, _ = run({'many': [many], 'root': [root]}, 'root', 'off')
        report, checker = self.compare({'many': [many], 'root': [root]})
        self.assertEqual(dict(checker.engine.applied), {'many': 2})
        assert checker.engine is not None
        self.assertEqual(len(checker.engine.applied_contexts), 1)
        self.assertLess(report['visits'], 10)
        self.assertGreater(reference['visits'], 60)

    def test_trust_event_carries_callee_contracts(self):
        printer = bound(Function(PRINT, [], [], 'std:debug.zig::@13485', 'debug.zig'), 'debug.print', 'fn (struct { u8 }) void')
        log = function('log', arg(0, 'struct { u8 }'), inst(1, 'call', call(PRINT, ref(0)), 'void'), ret(2))
        root = function('root', inst(0, 'alloc', (), '*struct { u8 }'), inst(1, 'load', (ref(0),), 'struct { u8 }'),
                        inst(2, 'call', call('log', ref(1)), 'void'), ret(3))
        report, checker = self.compare({PRINT: [printer], 'log': [log], 'root': [root]})
        self.assertTrue(report['contracts'])
        self.assertEqual(dict(checker.engine.applied), {'log': 1})

    def test_concrete_inputs_fall_back_for_sensitivity(self):
        get = function('get', arg(0, '*bool'), inst(1, 'load', (ref(0),), 'bool'), ret(2, ref(1)))
        root = function('root', arg(0, ALLOCATOR_TYPE), inst(1, 'alloc', (), '*bool'),
                        inst(2, 'store_safe', (ref(1), Operand('constant', True, 'bool'))), *create(3, 0), destroy(6, 0, 4),
                        inst(7, 'call', call('get', ref(1)), 'bool'),
                        inst(8, 'cond_br', (ref(7),), 'noreturn', ([ret(9)], [inst(10, 'load', (ref(4),), 'u8'), ret(11)])))
        report, checker = self.compare({'get': [get], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual(checker.engine.counts['fallback:sensitivity'], 1)

    def test_aliased_actuals_fall_back(self):
        swap = function('swap', arg(0, '*bool'), arg(1, '*bool'), inst(2, 'store_safe', (ref(0), Operand('constant', True, 'bool'))),
                        inst(3, 'load', (ref(1),), 'bool'), ret(4, ref(3)))
        root = function('root', arg(0, ALLOCATOR_TYPE), inst(1, 'alloc', (), '*bool'), *create(2, 0), destroy(5, 0, 3),
                        inst(6, 'call', call('swap', ref(1), ref(1)), 'bool'),
                        inst(7, 'cond_br', (ref(6),), 'noreturn', ([ret(8)], [inst(9, 'load', (ref(3),), 'u8'), ret(10)])))
        report, checker = self.compare({'swap': [swap], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual(checker.engine.counts['fallback:alias'], 1)

    def test_long_event_lists_collapse_to_a_footprint(self):
        reads = [inst(number, 'load', (ref(2),), 'u8') for number in range(3, 3 + 70)]
        sweep = function('sweep', arg(0, ALLOCATOR_TYPE), arg(1, '*u8'), arg(2, '*u8'), *reads, destroy(80, 0, 1), ret(81))
        root = function('root', arg(0, ALLOCATOR_TYPE), *create(1, 0), *create(4, 0),
                        inst(7, 'call', call('sweep', ref(0), ref(2), ref(5)), 'void'), ret(9))
        report, checker = self.compare({'sweep': [sweep], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        exit, = checker.engine.memo.entries['sweep'].summary.exits
        self.assertIsInstance(exit.effects, S.Footprint)
        self.assertEqual(dict(checker.engine.applied), {CREATE: 2, 'sweep': 1})

    def test_loop_footprints_fall_back_when_a_free_overlaps_a_use(self):
        loop = inst(16, 'loop', (), 'void', ([inst(17, 'load', (ref(2),), 'u8'),
            inst(18, 'block', (), 'void', ([inst(21, 'cmp_eq', (ref(17), Operand('constant', 3, 'u8')), 'bool'),
                inst(34, 'cond_br', (ref(21),), 'noreturn', ([inst(32, 'br', (ref(18),))], [inst(33, 'br', (ref(15),))]))],)),
            inst(37, 'repeat', (ref(16),), 'noreturn')],))
        sweep = function('sweep', arg(0, ALLOCATOR_TYPE), arg(1, '*u8'), arg(2, '*u8'), inst(15, 'block', (), 'void', ([loop],)),
                         destroy(40, 0, 1), ret(41))
        root = function('root', arg(0, ALLOCATOR_TYPE), *create(1, 0), *create(4, 0),
                        inst(7, 'call', call('sweep', ref(0), ref(2), ref(5)), 'void'),
                        inst(8, 'call', call('sweep', ref(0), ref(5), ref(5)), 'void'), ret(9))
        report, checker = self.compare({'sweep': [sweep], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        exit, = checker.engine.memo.entries['sweep'].summary.exits
        self.assertIsInstance(exit.effects, S.Footprint)
        self.assertEqual((dict(checker.engine.applied), checker.engine.counts['fallback:footprint']), ({CREATE: 2, DESTROY: 1, 'sweep': 1}, 1))

    def test_bool_parameter_branches_become_guards(self):
        pick = function('pick', arg(0, ALLOCATOR_TYPE), arg(1, '*u8'), arg(2, 'bool'),
                        inst(3, 'cond_br', (ref(2),), 'noreturn', ([destroy(4, 0, 1), inst(5, 'unreach', (), 'noreturn')], [ret(6)])))
        root = function('root', arg(0, ALLOCATOR_TYPE), *create(1, 0),
                        inst(4, 'call', call('pick', ref(0), ref(2), Operand('constant', False, 'bool')), 'void'),
                        inst(5, 'load', (ref(2),), 'u8'), ret(6))
        report, checker = self.compare({'pick': [pick], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual(dict(checker.engine.applied), {CREATE: 1, 'pick': 1})
        exits = checker.engine.memo.entries['pick'].summary.exits
        self.assertEqual({(exit.kind, len(exit.guard)) for exit in exits}, {('normal', 1), ('noreturn', 1)})

    def test_each_exit_alternative_replays_on_its_own_state(self):
        pick = function('pick', arg(0, ALLOCATOR_TYPE), arg(1, '*u8'), arg(2, '*u8'), inst(3, 'load', (ref(2),), 'u8'),
                        inst(8, 'cmp_eq', (ref(3), Operand('constant', 3, 'u8')), 'bool'),
                        inst(4, 'cond_br', (ref(8),), 'noreturn', ([destroy(5, 0, 1), ret(6)], [ret(7)])))
        root = function('root', arg(0, ALLOCATOR_TYPE), inst(1, 'alloc', (), '*u8'), *create(2, 0),
                        inst(5, 'call', call('pick', ref(0), ref(3), ref(1)), 'void'), inst(6, 'load', (ref(3),), 'u8'), ret(7))
        report, checker = self.compare({'pick': [pick], 'root': [root]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual(dict(checker.engine.applied), {CREATE: 1, 'pick': 1})
        entry = checker.engine.memo.entries['pick']
        self.assertEqual(len(entry.exits), 2)
        exit, = entry.summary.exits
        self.assertEqual([event.certainty for event in exit.effects.events if isinstance(event, S.Free)], ['may'])

    def test_opaque_and_recursive_callees_fall_back(self):
        loop = function('loop', arg(0, '*u8'), inst(1, 'call', call('loop', ref(0)), 'void'), ret(2))
        root = function('root', inst(0, 'alloc', (), '*u8'), inst(1, 'call', call('loop', ref(0)), 'void'), ret(2))
        report, checker = self.compare({'loop': [loop], 'root': [root]})
        self.assertEqual(report['unproven'], ['recursive-summary'])
        self.assertEqual(checker.engine.counts['fallback:opaque:unknown:recursive-summary'], 1)
        self.assertEqual(checker.engine.memo.entries['loop'], I.Opaque('unknown:recursive-summary'))

    def test_nested_fallbacks_past_depth_two_are_unproven_in_inference(self):
        def forward(name: str, target: str) -> Function:
            return function(name, arg(0, '*bool'), inst(1, 'call', call(target, ref(0)), 'bool'), ret(2, ref(1)))
        leaf = function('leaf', arg(0, '*bool'), inst(1, 'load', (ref(0),), 'bool'), ret(2, ref(1)))
        top = function('top', inst(0, 'alloc', (), '*bool'), inst(1, 'store_safe', (ref(0), Operand('constant', True, 'bool'))),
                       inst(2, 'call', call('f1', ref(0)), 'bool'), ret(3, ref(2)))
        root = function('root', inst(0, 'call', call('top'), 'bool'), ret(1))
        functions = {'leaf': [leaf], 'f1': [forward('f1', 'f2')], 'f2': [forward('f2', 'leaf')], 'top': [top], 'root': [root]}
        report, checker = self.compare(functions)
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual(checker.engine.memo.entries['top'], I.Opaque('unknown:summary-context:sensitivity'))


    def test_inference_nesting_is_bounded(self):
        chain = {f'f{index}': [function(f'f{index}', arg(0, '*u8'), inst(1, 'call', call(f'f{index + 1}', ref(0)), 'void'), ret(2))]
                 for index in range(12)}
        chain['f12'] = [function('f12', arg(0, '*u8'), inst(1, 'load', (ref(0),), 'u8'), ret(2))]
        root = function('root', inst(0, 'alloc', (), '*u8'), inst(1, 'call', call('f0', ref(0)), 'void'), ret(2))
        report, checker = self.compare(chain | {'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual(checker.engine.memo.entries['f7'], I.Opaque('unknown:summary-context:inference-depth'))
        self.assertIsInstance(checker.engine.memo.entries['f12'], I.Inferred)


    def test_region_facts_make_a_token_input_concrete(self):
        import summary_apply
        from checker import State
        region = 'heap:x#1'
        facts = {'kind': {'kind': {region: 'heap'}}, 'owner': {'owner': {region: frozenset({'param:root:0'})}},
                 'allocation_providers': {'allocation_providers': {region: None}}, 'reviewed_backings': {'reviewed_backings': {region}},
                 'extent': {'extent': {region: 'one'}}, 'allocation_lengths': {'allocation_lengths': {region: 4}},
                 'maps': {'maps': {frozenset({(region, ())}): summary_apply.C.MapSummary()}},
                 'lists': {'lists': {frozenset({(region, ())}): (0, 0)}},
                 'list_storage': {'list_storage': {frozenset({('heap:y#1', ())}): region}},
                 'arena_slots': {'arena_slots': {'arena:a': (region, ())}}, 'byte_contents': {'byte_contents': {(region, 0): b'a'}},
                 'word_contents': {'word_contents': {region: ((), (1,))}}, 'byte_regions': {'byte_regions': {region}},
                 'ambiguous_arenas': {'ambiguous_arenas': {region}}, 'status': {'status': {region: (1, 1)}},
                 'uncertain': {'uncertain': {region}}, 'suspended': {'suspended': {summary_apply.C.Token(region, (), (1, 1)): ('definite', (1, 1))}}}
        self.assertEqual(set(facts), set(summary_apply.K.TABLE_KINDS))
        for name, fields in facts.items():
            with self.subTest(table=name):
                self.assertFalse(summary_apply.table_concrete(State(kind={region: 'param'}), name, region, 'param', frozenset()))
                self.assertTrue(summary_apply.table_concrete(State(**({'kind': {region: 'param'}} | fields)), name, region, 'param',
                                                             frozenset()))
        self.assertFalse(summary_apply.table_concrete(State(byte_regions={region}), 'byte_regions', region, 'param', frozenset({region})))
        self.assertFalse(summary_apply.table_concrete(State(kind={region: 'heap'}), 'kind', region, 'heap', frozenset()))

    def test_a_literal_argument_falls_back_and_keeps_the_folded_result(self):
        inc = function('inc', arg(0, 'u8'), inst(1, 'add', (ref(0), Operand('constant', 1, 'u8')), 'u8'), ret(2, ref(1)))
        root = function('root', arg(0, ALLOCATOR_TYPE), arg(1, 'u8'), *create(2, 0), destroy(5, 0, 3),
                        inst(6, 'call', call('inc', Operand('constant', 3, 'u8')), 'u8'),
                        inst(7, 'cmp_eq', (ref(6), Operand('constant', 4, 'u8')), 'bool'),
                        inst(8, 'cond_br', (ref(7),), 'noreturn', ([inst(9, 'call', call('inc', ref(1)), 'u8'), ret(10)],
                                                                   [inst(11, 'load', (ref(3),), 'u8'), ret(12)])))
        report, checker = self.compare({'inc': [inc], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual(dict(checker.engine.applied), {CREATE: 1, DESTROY: 1, 'inc': 1})
        self.assertEqual(checker.engine.counts['fallback:sensitivity'], 1)
        self.assertIn(S.Sensitivity('constant', S.Path(S.Param(0))), checker.engine.memo.entries['inc'].summary.sensitivity)

    def test_repeated_integer_calls_keep_specialized_results_separate(self):
        inc = function('inc', arg(0, 'u8'), inst(1, 'add', (ref(0), Operand('constant', 1, 'u8')), 'u8'), ret(2, ref(1)))
        calls = [inst(index, 'call', call('inc', Operand('constant', value, 'u8')), 'u8')
                 for index, value in enumerate((0, 7, 0, 7, 0, 7), 1)]
        root = function('root', inst(0, 'alloc', (), '*u8'), *calls,
                        inst(7, 'cmp_eq', (ref(6), Operand('constant', 8, 'u8')), 'bool'),
                        inst(8, 'cond_br', (ref(7),), 'noreturn', ([ret(9)], [ret(10, ref(0))])))
        report, checker = self.compare({'root': [root], 'inc': [inc]})
        self.assertEqual(report['verdict'], 'accepted')
        assert checker.engine is not None
        self.assertEqual(checker.engine.applied['inc'], 4)
        self.assertEqual(len(checker.engine.applied_contexts), 2)
        self.assertEqual(checker.engine.counts['fallback:sensitivity'], 2)

    def test_specialization_does_not_reuse_a_guard_for_another_integer(self):
        read = function('read', arg(0, 'u8'), arg(1, '*u8'),
                        inst(2, 'cmp_eq', (ref(0), Operand('constant', 0, 'u8')), 'bool'),
                        inst(3, 'cond_br', (ref(2),), 'noreturn',
                             ([ret(4)], [inst(5, 'load', (ref(1),), 'u8'), ret(6)])))
        uses = [inst(i, 'call', call('read', Operand('constant', flag, 'u8'), ref(2)))
                for i, flag in enumerate((0, 0, 0, 1, 1), 5)]
        root = function('root', arg(0, ALLOCATOR_TYPE), *create(1, 0), destroy(4, 0, 2), *uses, ret(10))
        report, checker = self.compare({'root': [root], 'read': [read]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual({event[0] for event in report['violations']}, {'R1'})
        assert checker.engine is not None
        self.assertGreaterEqual(checker.engine.applied['read'], 2)

    def test_aggregate_fields_select_distinct_ordered_stores(self):
        def bounds(low, high):
            return Operand('aggregate', (Operand('constant', low, 'u32'), Operand('constant', high, 'u32')), 'Bounds')

        assign = function('assign', arg(0, 'Bounds'), arg(1, '*u32'), inst(2, 'alloc', (), '*Bounds'),
                          inst(3, 'store_safe', (ref(2), ref(0))),
                          inst(4, 'struct_field_ptr_index_1', (ref(2),), '*u32'), inst(5, 'load', (ref(4),), 'u32'),
                          inst(6, 'store_safe', (ref(1), ref(5))), ret(7))
        stores = [inst(i, 'call', call('assign', bounds(3, high), ref(0))) for i, high in enumerate((7, 9, 7, 9, 7), 1)]
        root = function('root', inst(0, 'alloc', (), '*u32'), *stores, inst(6, 'load', (ref(0),), 'u32'),
                        inst(7, 'cmp_eq', (ref(6), Operand('constant', 7, 'u32')), 'bool'),
                        inst(8, 'cond_br', (ref(7),), 'noreturn', ([ret(9)], [ret(10, ref(0))])))
        report, checker = self.compare({'root': [root], 'assign': [assign]})
        self.assertEqual(report['verdict'], 'accepted')
        assert checker.engine is not None
        self.assertEqual(checker.engine.applied['assign'], 3)
        self.assertEqual(len(checker.engine.applied_contexts), 2)

    def test_one_use_aggregates_do_not_displace_repeated_scalar_contexts(self):
        noop = function('noop', arg(0, 'Pair'), ret(1))
        calls = [inst(i, 'call', call('noop', Operand('aggregate', (
            Operand('constant', i, 'u32'), Operand('constant', 0, 'u32')), 'Pair'))) for i in range(1, 21)]
        root = function('root', *calls, ret(21))
        _, checker = self.compare({'root': [root], 'noop': [noop]})
        assert checker.engine is not None
        self.assertFalse(checker.engine.integer_calls)
        self.assertEqual(checker.engine.counts['fallback:shape'], 20)

    def test_aggregate_guard_preserves_the_read_of_a_freed_pointer(self):
        read = function('read', arg(0, 'Bounds'), arg(1, '*u8'), inst(2, 'alloc', (), '*Bounds'),
                        inst(3, 'store_safe', (ref(2), ref(0))),
                        inst(4, 'struct_field_ptr_index_0', (ref(2),), '*u32'), inst(5, 'load', (ref(4),), 'u32'),
                        inst(6, 'cmp_eq', (ref(5), Operand('constant', 0, 'u32')), 'bool'),
                        inst(7, 'cond_br', (ref(6),), 'noreturn',
                             ([ret(8)], [inst(9, 'load', (ref(1),), 'u8'), ret(10)])))
        def invoke(index, low):
            bounds = Operand('aggregate', (Operand('constant', low, 'u32'), Operand('constant', 5, 'u32')), 'Bounds')
            return inst(index, 'call', call('read', bounds, ref(2)))

        root = function('root', arg(0, ALLOCATOR_TYPE), *create(1, 0), invoke(4, 1), invoke(5, 0),
                        destroy(6, 0, 2), invoke(7, 0), invoke(8, 1), ret(9))
        report, checker = self.compare({'root': [root], 'read': [read]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual({event[0] for event in report['violations']}, {'R1'})
        assert checker.engine is not None
        self.assertEqual(checker.engine.applied['read'], 2)

    def test_aggregate_context_excludes_pointers_and_incomplete_fields(self):
        pointer = Value(frozenset({Token('heap:a', (), (1, 1))}))
        for field in (pointer, Value(constant=True), Value(poison=True, constant=3),
                      Value(constant=1, initialization='partial'), Value(fields=(Value(constant=0),))):
            self.assertIsNone(integer_fields(Value(fields=(field,))))
        origin = ('heap:a', (('field', 0),))
        self.assertNotEqual(integer_fields(Value(fields=(Value(constant=3),))),
                            integer_fields(Value(fields=(Value(constant=3, origin=origin),))))

    def test_single_exit_keeps_distinct_siblings_and_their_lifetimes(self):
        root = function('root', arg(0, '*u32'), arg(1, '*u32'),
                        inst(2, 'block', (), 'void', ([
                            inst(3, 'loop', (), 'noreturn', ([inst(4, 'br', (ref(2),), 'noreturn')],))],)),
                        inst(5, 'load', (ref(1),), 'u32'), inst(6, 'load', (ref(0),), 'u32'), ret(7))
        checker = Checker({'root': [root]}, [], lambda _: '')
        checker.active = ['root']
        regions = [f'heap:a#{n}' for n in range(1, 5)]
        state = State(kind={name: 'heap' for name in regions}, generation={'heap:a': 4},
                      status={regions[0]: (12, 1)}, word_contents={regions[1]: ((('field', 2),), (1, 2))})
        args = [Value(frozenset({Token(region, (), (index + 1, 1))})) for index, region in enumerate(regions[:2])]
        normal, _ = checker.function(root, state, args, 'root')
        self.assertEqual([(rule, at) for rule, at, _, _ in checker.violations], [('R1', (1, 1))])
        self.assertFalse(checker.unproven)
        self.assertIn(regions[1], normal[0][0].word_contents)

    def indexed_loop(self, capacity=4, *, stale=False, offset=0, guard_extra=False):
        def integer(value):
            return Operand('constant', value, 'usize')

        def leave(number, target):
            return inst(number, 'br', (ref(target), Operand('constant', None, 'void')), 'noreturn')

        failure = [inst(25, 'ret_safe', (ref(4),), 'noreturn')]
        guard = inst(14, 'block', (), 'void', ([
            inst(15, 'cond_br', (ref(13),), 'noreturn',
                 (([inst(26, 'load', (ref(2),), 'u8')] if guard_extra else []) + [leave(16, 14)], failure))],))
        body = [inst(12, 'add_safe', (ref(7), integer(offset)), 'usize'),
                inst(13, 'cmp_lt', (ref(12), integer(capacity)), 'bool'), guard,
                inst(17, 'ptr_elem_ptr', (ref(2), ref(12)), '*u8'),
                inst(18, 'store_safe', (ref(17), Operand('constant', 8, 'u8'))), leave(19, 8)]
        loop = inst(6, 'loop', (), 'noreturn', ([
            inst(7, 'load', (ref(4),), 'usize'),
            inst(8, 'block', (), 'void', ([
                inst(9, 'bit_cast', (ref(7),), 'u64'),
                inst(10, 'cmp_lt', (ref(9), Operand('constant', 4, 'u64')), 'bool'),
                inst(11, 'cond_br', (ref(10),), 'noreturn', (body, [leave(20, 5)]))],)),
            inst(21, 'add', (ref(7), integer(1)), 'usize'),
            inst(22, 'store_safe', (ref(4), ref(21))), inst(23, 'repeat', (ref(6),), 'noreturn')],))
        root = function('root', arg(0, ALLOCATOR_TYPE), *create(1, 0), inst(4, 'alloc', (), '*usize'),
                        inst(27, 'store_safe', (ref(4), integer(0))), *([destroy(28, 0, 2)] if stale else []),
                        inst(5, 'block', (), 'void', ([loop],)), inst(29, 'load', (ref(4),), 'usize'),
                        inst(30, 'cmp_eq', (ref(29), integer(4)), 'bool'),
                        inst(31, 'cond_br', (ref(30),), 'noreturn', ([ret(32)], [ret(33, ref(4))])))
        return {'root': [root]}

    def test_indexed_updates_keep_writes_and_counter(self):
        for strict in (False, True):
            functions = self.indexed_loop()
            report, checker = self.compare(functions, strict=strict)
            self.assertEqual(report['verdict'], 'accepted')
            self.assertEqual(checker.indexed_applications, 4)
            self.assertEqual(checker.indexed_fallbacks, 1)
            reference, _ = run(functions, 'root', 'off', strict=strict)
            self.assertLess(report['visits'], reference['visits'])
            stale, checker = self.compare(self.indexed_loop(stale=True), strict=strict)
            self.assertEqual(checker.indexed_applications, 4)
            self.assertEqual({event[0] for event in stale['violations']}, {'R1'})

    def test_indexed_updates_require_proven_guards(self):
        report, checker = self.compare(self.indexed_loop(offset=1))
        self.assertEqual(checker.indexed_applications, 0)
        self.assertEqual({event[0] for event in report['violations']}, {'R3'})
        report, checker = self.compare(self.indexed_loop(stale=True, guard_extra=True))
        self.assertEqual(checker.indexed_applications, 0)
        self.assertEqual({event[0] for event in report['violations']}, {'R1'})

    def range_copy_helper(self, *, use_field_parent: bool = False):
        def integer(value):
            return Operand('constant', value, 'usize')

        def leave(number, target):
            return inst(number, 'br', (ref(target), Operand('constant', None, 'void')), 'noreturn')

        origin = FieldOrigin('Node', 0)
        guard_dst = inst(14, 'block', (), 'void', ([
            inst(15, 'cond_br', (ref(13),), 'noreturn', ([leave(16, 14)], [inst(25, 'ret_safe', (), 'noreturn')]))],))
        guard_src = inst(34, 'block', (), 'void', ([
            inst(35, 'cond_br', (ref(33),), 'noreturn', ([leave(36, 34)], [inst(37, 'ret_safe', (), 'noreturn')]))],))
        if use_field_parent:
            load_steps = [
                inst(38, 'ptr_elem_ptr', (ref(1), ref(7)), '**Header'),
                inst(39, 'load', (ref(38),), '*Header'),
                inst(42, 'call', call('parent_val', ref(39)), 'u8'),
                inst(18, 'store_safe', (ref(17), ref(42))),
            ]
        else:
            load_steps = [
                inst(38, 'ptr_elem_ptr', (ref(1), ref(7)), '**u8'),
                inst(39, 'load', (ref(38),), '*u8'),
                inst(42, 'load', (ref(39),), 'u8'),
                inst(18, 'store_safe', (ref(17), ref(42))),
            ]
        body = [
            inst(13, 'cmp_lt', (ref(7), integer(4)), 'bool'), guard_dst,
            inst(17, 'ptr_elem_ptr', (ref(0), ref(7)), '*u8'),
            inst(33, 'cmp_lt', (ref(7), integer(4)), 'bool'), guard_src,
            *load_steps,
            leave(19, 8),
        ]
        loop = inst(6, 'loop', (), 'noreturn', ([
            inst(7, 'load', (ref(4),), 'usize'),
            inst(8, 'block', (), 'void', ([
                inst(9, 'bit_cast', (ref(7),), 'u64'),
                inst(30, 'bit_cast', (ref(2),), 'u64'),
                inst(10, 'cmp_lt', (ref(9), ref(30)), 'bool'),
                inst(11, 'cond_br', (ref(10),), 'noreturn', (body, [leave(20, 5)]))],)),
            inst(21, 'add', (ref(7), integer(1)), 'usize'),
            inst(22, 'store_safe', (ref(4), ref(21))),
            inst(23, 'repeat', (ref(6),), 'noreturn')],))
        src_type = '*[4]*Header' if use_field_parent else '*[4]*u8'
        return function('fill', arg(0, '*[4]u8'), arg(1, src_type), arg(2, 'usize'),
                        inst(4, 'alloc', (), '*usize'),
                        inst(27, 'store_safe', (ref(4), integer(0))),
                        inst(5, 'block', (), 'void', ([loop],)),
                        ret(29))

    def test_range_write_summary_reuses_prefix_and_invalidates_on_change_or_free(self):
        def integer(value):
            return Operand('constant', value, 'usize')

        def build_program(*, free_child: bool = False, mutate_child: bool = False):
            fill = self.range_copy_helper()
            nodes = [
                arg(0, ALLOCATOR_TYPE),
                inst(1, 'alloc', (), '*[4]u8'),
                inst(2, 'alloc', (), '*[4]*u8'),
                *create(3, 0),
                inst(6, 'store_safe', (ref(4), Operand('constant', 11, 'u8'))),
                *create(7, 0),
                inst(10, 'store_safe', (ref(8), Operand('constant', 22, 'u8'))),
                *create(11, 0),
                inst(14, 'store_safe', (ref(12), Operand('constant', 33, 'u8'))),
                inst(15, 'ptr_elem_ptr', (ref(2), integer(0)), '**u8'),
                inst(16, 'store_safe', (ref(15), ref(4))),
                inst(17, 'ptr_elem_ptr', (ref(2), integer(1)), '**u8'),
                inst(18, 'store_safe', (ref(17), ref(8))),
                inst(19, 'ptr_elem_ptr', (ref(2), integer(2)), '**u8'),
                inst(20, 'store_safe', (ref(19), ref(12))),
                inst(21, 'call', call('fill', ref(1), ref(2), integer(2))),
                inst(22, 'call', call('fill', ref(1), ref(2), integer(3))),
            ]
            if mutate_child:
                nodes.append(inst(23, 'store_safe', (ref(8), Operand('constant', 99, 'u8'))))
            if free_child:
                nodes.append(destroy(24, 0, 8))
            nodes.append(inst(25, 'call', call('fill', ref(1), ref(2), integer(3))))
            if mutate_child:
                nodes.extend([
                    inst(26, 'ptr_elem_ptr', (ref(1), integer(1)), '*u8'),
                    inst(27, 'load', (ref(26),), 'u8'),
                    inst(28, 'cmp_eq', (ref(27), Operand('constant', 99, 'u8')), 'bool'),
                    inst(29, 'cond_br', (ref(28),), 'noreturn', ([ret(30)], [ret(31, ref(1))])),
                ])
            else:
                nodes.append(ret(30))
            return {'fill': [fill], 'root': [function('root', *nodes)]}

        for strict in (False, True):
            clean = build_program()
            report, checker = self.compare(clean, strict=strict)
            self.assertEqual(report['verdict'], 'accepted')
            self.assertEqual(checker.range_applications, 2)
            self.assertEqual(checker.range_replayed_steps, 5)
            reference, _ = run(clean, 'root', 'off', strict=strict)
            self.assertLess(report['visits'], reference['visits'])

            changed, checker = self.compare(build_program(mutate_child=True), strict=strict)
            self.assertEqual(changed['verdict'], 'accepted')
            self.assertEqual(checker.range_applications, 2)
            self.assertEqual(checker.range_replayed_steps, 3)

            freed, checker = self.compare(build_program(free_child=True), strict=strict)
            self.assertEqual(freed['verdict'], 'rejected')
            self.assertEqual({event[0] for event in freed['violations']}, {'R1'})
            self.assertEqual(checker.range_replayed_steps, 3)

    def test_range_write_summary_checks_field_parent_provenance(self):
        def integer(value):
            return Operand('constant', value, 'usize')

        origin = FieldOrigin('Node', 0)
        parent_val = function(
            'parent_val',
            arg(0, '*Header'),
            dataclasses.replace(inst(1, 'field_parent_ptr', (ref(0),), '*Node'), field_origin=origin),
            inst(2, 'struct_field_ptr_index_1', (ref(1),), '*u8'),
            inst(3, 'load', (ref(2),), 'u8'),
            ret(4, ref(3)),
        )
        fill = self.range_copy_helper(use_field_parent=True)
        root = function(
            'root',
            arg(0, ALLOCATOR_TYPE),
            arg(1, '*Header'),
            inst(2, 'alloc', (), '*[4]u8'),
            inst(3, 'alloc', (), '*[4]*Header'),
            inst(4, 'alloc', (), '*Node'),
            dataclasses.replace(inst(5, 'struct_field_ptr_index_0', (ref(4),), '*Header'), field_origin=origin),
            inst(6, 'struct_field_ptr_index_1', (ref(4),), '*u8'),
            inst(7, 'store_safe', (ref(6), Operand('constant', 7, 'u8'))),
            inst(8, 'ptr_elem_ptr', (ref(3), integer(0)), '**Header'),
            inst(9, 'store_safe', (ref(8), ref(5))),
            inst(10, 'call', call('fill', ref(2), ref(3), integer(1))),
            inst(11, 'call', call('fill', ref(2), ref(3), integer(1))),
            inst(12, 'store_safe', (ref(8), ref(1))),
            inst(13, 'call', call('fill', ref(2), ref(3), integer(1))),
            ret(14),
        )
        report, checker = self.compare({'parent_val': [parent_val], 'fill': [fill], 'root': [root]})
        self.assertEqual(report['verdict'], 'unproven')
        self.assertIn('field-parent-provenance', report['unproven'])
        self.assertEqual(checker.range_applications, 1)
        self.assertEqual(checker.range_replayed_steps, 1)

    def test_copy_of_disjoint_array_slices_preserves_scalar_fields(self):
        def copy(offset: int, *, stale: bool = False, overlap: bool = False, wildcard: bool = False) -> bool:
            source = 'heap:old'
            destination = source if overlap else 'heap:new'
            prefix = (('field', 1),)
            state = State(kind={source: 'heap', destination: 'heap'})
            if stale:
                state.status[source] = (4, 1)
            for index in range(4):
                state.memory[source, prefix + (('elem', index), ('field', 0))] = Value(constant=index)
            if wildcard:
                state.memory[source, prefix + (('elem', '?'), ('field', 0))] = Value()
            transfer = inst(12, 'memcpy', (ref(6), ref(11)))
            root = function('root', arg(0, '*Container'), arg(1, '*Container'), arg(2, 'usize'),
                            inst(3, 'struct_field_ptr_index_1', (ref(0),), '*[4]Entry'),
                            inst(4, 'ptr_cast', (ref(3),), '[*]Entry'),
                            inst(5, 'ptr_add', (ref(4), Operand('constant', 0, 'usize')), '[*]Entry'),
                            inst(6, 'slice', (ref(5), Operand('constant', 2, 'usize')), '[]Entry'),
                            inst(7, 'struct_field_ptr_index_1', (ref(1),), '*[4]Entry'),
                            inst(8, 'ptr_cast', (ref(7),), '[*]Entry'),
                            inst(9, 'ptr_add', (ref(8), ref(2)), '[*]Entry'),
                            inst(10, 'slice', (ref(9), Operand('constant', 2, 'usize')), '[]Entry'),
                            inst(11, 'slice_ptr', (ref(10),), '[*]Entry'), transfer, ret(13))
            checker = Checker({'root': [root]}, [], lambda _: '')
            checker.active = ['root']
            state.env['2'] = Value(constant=offset)
            dst = Value(frozenset({Token(destination, prefix, (1, 1))}), length=2)
            src = Value(frozenset({Token(source, prefix + (('elem', '?'),), (2, 1))}), length=2)
            copied = checker.copy_array_fields(state, transfer, dst, src)
            if copied:
                self.assertEqual([state.memory[destination, prefix + (('elem', i), ('field', 0))].constant
                                  for i in range(2)], [2, 3])
            return copied

        self.assertTrue(copy(2))
        self.assertFalse(copy(3))
        self.assertFalse(copy(2, stale=True))
        self.assertFalse(copy(2, overlap=True))
        self.assertFalse(copy(2, wildcard=True))

    def test_recursive_heap_walk_follows_children_and_stops_on_cycles(self):
        visit = function('visit', arg(0, '*Node'), inst(1, 'load', (ref(0),), '?*Node'),
                         inst(2, 'is_non_null', (ref(1),), 'bool'),
                         inst(3, 'cond_br', (ref(2),), 'noreturn', ([
                             inst(4, 'optional_payload', (ref(1),), '*Node'),
                             inst(5, 'call', call('visit', ref(4))), ret(6)], [ret(7)])))
        root = function('root', arg(0, '*Node'), inst(1, 'call', call('visit', ref(0))), ret(2))

        def walk(cycle: bool) -> Checker:
            checker = Checker({'root': [root], 'visit': [visit]}, [], lambda _: '')
            checker.active = ['root']
            first = Value(frozenset({Token('heap:a', (), (1, 1))}))
            second = Value(frozenset({Token('heap:b', (), (2, 1))}))
            state = State(kind={'heap:a': 'heap', 'heap:b': 'heap'})
            state.memory['heap:a', ()] = second
            state.memory['heap:b', ()] = first if cycle else Value(constant=NullPointer('?*Node'))
            checker.function(root, state, [first], 'root')
            return checker

        self.assertFalse(walk(False).unproven)
        self.assertIn('recursive-summary', walk(True).unproven)

    def test_a_known_slice_length_falls_back(self):
        size = function('size', arg(0, '[]u8'), inst(1, 'slice_len', (ref(0),), 'usize'), ret(2, ref(1)))
        root = function('root', arg(0, ALLOCATOR_TYPE), arg(1, '[]u8'), *create(2, 0), destroy(5, 0, 3),
                        inst(6, 'alloc', (), '*[4]u8'), inst(7, 'ptr_cast', (ref(6),), '[*]u8'),
                        inst(15, 'slice', (ref(7), Operand('constant', 4, 'usize')), '[]u8'),
                        inst(8, 'call', call('size', ref(15)), 'usize'),
                        inst(9, 'cmp_eq', (ref(8), Operand('constant', 4, 'usize')), 'bool'),
                        inst(10, 'cond_br', (ref(9),), 'noreturn', ([inst(11, 'call', call('size', ref(1)), 'usize'), ret(12)],
                                                                    [inst(13, 'load', (ref(3),), 'u8'), ret(14)])))
        report, checker = self.compare({'size': [size], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual(dict(checker.engine.applied), {CREATE: 1, DESTROY: 1, 'size': 1})
        self.assertEqual(checker.engine.counts['fallback:sensitivity'], 1)
        self.assertIn(S.Sensitivity('length', S.Path(S.Param(0))), checker.engine.memo.entries['size'].summary.sensitivity)

    def test_a_region_kind_the_callee_reads_falls_back(self):
        view = function('view', arg(0, '*u8'), inst(1, 'ptr_cast', (ref(0),), '[*]u8'), inst(2, 'ptr_cast', (ref(1),), '*[1]u8'),
                        inst(3, 'array_to_slice', (ref(2),), '[]u8'), inst(4, 'slice_len', (ref(3),), 'usize'), ret(5, ref(4)))
        root = function('root', arg(0, ALLOCATOR_TYPE), arg(1, '*u8'), *create(2, 0), destroy(5, 0, 3),
                        inst(6, 'call', call('view', Operand('static_address', 'g')), 'usize'),
                        inst(7, 'cmp_eq', (ref(6), Operand('constant', 1, 'usize')), 'bool'),
                        inst(8, 'cond_br', (ref(7),), 'noreturn', ([inst(9, 'call', call('view', ref(1)), 'usize'), ret(10)],
                                                                   [inst(11, 'load', (ref(3),), 'u8'), ret(12)])))
        report, checker = self.compare({'view': [view], 'root': [root]})
        self.assertEqual(report['verdict'], 'rejected')
        self.assertEqual(dict(checker.engine.applied), {CREATE: 1, DESTROY: 1, 'view': 1})
        self.assertEqual(checker.engine.counts['fallback:sensitivity'], 1)
        entry = checker.engine.memo.entries['view']
        self.assertIn(S.Sensitivity('provider', S.Path(S.Param(0), (S.Deref(),))), entry.summary.sensitivity)
    def test_each_fact_table_read_is_a_consult_of_its_kind(self):
        from checker import Token
        import summary_consult as K
        probe = function('probe', arg(0, '*u8'), ret(1))
        checker = Checker({'probe': [probe]}, [], lambda _: '', summaries='general')
        keys = {'maps': lambda region: frozenset({(region, ())}), 'lists': lambda region: frozenset({(region, ())}),
                'list_storage': lambda region: frozenset({(region, ())}), 'byte_contents': lambda region: (region, 0),
                'suspended': lambda region: Token(region, (), (1, 1))}
        pointee = S.Path(S.Param(0), (S.Deref(),))
        for name, kind in K.TABLE_KINDS.items():
            with self.subTest(table=name):
                recorder = I.Recorder(checker, probe, I.Context())
                state, _ = recorder.entry()
                region, = recorder.regions
                self.assertNotIn(S.Sensitivity(kind, pointee), I.consulted(recorder, set(), []).sensitivity)
                _ = keys.get(name, lambda region: region)(region) in getattr(state, name)
                self.assertIn(S.Sensitivity(kind, pointee), I.consulted(recorder, set(), []).sensitivity)


if __name__ == '__main__':
    unittest.main()
