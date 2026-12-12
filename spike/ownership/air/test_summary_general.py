import dataclasses
import unittest

import checker as C
import summary as S
import summary_apply
import summary_infer as I
from checker import Checker
from parser import Function, Instruction, Operand, SourceLocation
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

    def test_a_poison_argument_is_a_shape_and_its_unknown_replays(self):
        reader = function('reader', arg(0, '*u8'), inst(1, 'load', (ref(0),), 'u8'), ret(2, ref(1)))
        root = function('root', inst(0, 'call', call('reader', Operand('undefined', None, '*u8')), 'u8'), ret(1))
        report, checker = self.compare({'reader': [reader], 'root': [root]})
        self.assertEqual(report['unproven'], ['unknown-provenance'])
        self.assertEqual(dict(checker.engine.applied), {'reader': 1})
        key, = [key for key in checker.engine.memo.entries if key.startswith('reader|')]
        entry = checker.engine.memo.entries[key]
        self.assertEqual((entry.unproven, {item.shape for item in entry.inputs}), (('unknown-provenance',), {'poison-partial'}))
        exit, = entry.summary.exits
        self.assertIn(S.Unproven('unknown-provenance', None), exit.effects.events)

    def test_an_unknown_raised_outside_a_read_makes_the_instance_opaque(self):
        caller = function('caller', inst(0, 'call', call('missing'), 'void'), ret(1))
        root = function('root', inst(0, 'call', call('caller'), 'void'), ret(1))
        report, checker = self.compare({'caller': [caller], 'root': [root]})
        self.assertIn('unresolved-callee', report['unproven'])
        entry = checker.engine.memo.entries['caller']
        self.assertEqual((type(entry), entry.reason, dict(checker.engine.applied)), (I.Opaque, 'unknown:unresolved-callee', {}))

    def test_an_unknown_on_an_exit_the_caller_prunes_falls_back(self):
        flag = function('flag', arg(0, 'bool'), arg(1, '*u8'),
                        inst(2, 'cond_br', (ref(0),), 'noreturn', ([inst(3, 'load', (ref(1),), 'u8'), ret(4)], [ret(5)])))
        root = function('root', inst(0, 'call', call('flag', Operand('constant', False, 'bool'), Operand('undefined', None, '*u8')),
                                     'void'), ret(1))
        report, checker = self.compare({'flag': [flag], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual((dict(checker.engine.applied), checker.engine.counts['fallback:guard']), ({}, 1))

    def test_shape_variants_per_instance_are_bounded(self):
        sink = function('sink', *(arg(index, '*u8') for index in range(4)), ret(4))
        patterns = [pattern for pattern in range(1, 16)][:summary_apply.SHAPE_VARIANTS + 1]
        calls = [inst(10 + index, 'call', call('sink', *(Operand('undefined', None, '*u8') if pattern >> bit & 1 else ref(0)
                                                          for bit in range(4))), 'void')
                 for index, pattern in enumerate(patterns)]
        root = function('root', inst(0, 'alloc', (), '*u8'), *calls, ret(40))
        report, checker = self.compare({'sink': [sink], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        self.assertEqual((checker.engine.applied['sink'], checker.engine.counts['fallback:shape-variants']),
                         (summary_apply.SHAPE_VARIANTS, 1))

    def test_inference_keeps_every_return_for_the_caller_to_select(self):
        def chain(value: int) -> list[Instruction]:
            if value == 6:
                return [ret(100, Operand('constant', value, 'u8'))]
            return [inst(10 * value + 1, 'cmp_eq', (ref(0), Operand('constant', value, 'u8')), 'bool'),
                    inst(10 * value + 2, 'cond_br', (ref(10 * value + 1),), 'noreturn',
                         ([ret(10 * value + 3, Operand('constant', value, 'u8'))], chain(value + 1)))]
        pick = function('pick', arg(0, 'u8'), *chain(1))
        root = function('root', arg(0, 'u8'), inst(1, 'call', call('pick', ref(0)), 'u8'), ret(2))
        report, checker = self.compare({'pick': [pick], 'root': [root]})
        entry = checker.engine.memo.entries['pick']
        self.assertIsInstance(entry, I.Inferred)
        self.assertEqual((len(entry.exits), dict(checker.engine.applied)), (6, {'pick': 1}))
        self.assertEqual(report['merges'], ['return:pick'])

    def test_stack_slots_renamed_by_a_loop_replay_as_fresh_regions(self):
        loop = inst(16, 'loop', (), 'void', ([inst(17, 'alloc', (), '*u8'), inst(19, 'load', (ref(1),), 'u8'),
            inst(18, 'block', (), 'void', ([inst(21, 'cmp_eq', (ref(19), Operand('constant', 3, 'u8')), 'bool'),
                inst(34, 'cond_br', (ref(21),), 'noreturn', ([inst(32, 'br', (ref(18),))], [inst(33, 'br', (ref(15),))]))],)),
            inst(37, 'repeat', (ref(16),), 'noreturn')],))
        scan = function('scan', arg(1, '*u8'), inst(15, 'block', (), 'void', ([loop],)), ret(40))
        root = function('root', inst(0, 'alloc', (), '*u8'), inst(1, 'call', call('scan', ref(0)), 'void'),
                        inst(2, 'call', call('scan', ref(0)), 'void'), ret(3))
        report, checker = self.compare({'scan': [scan], 'root': [root]})
        self.assertEqual(report['verdict'], 'accepted')
        entry = checker.engine.memo.entries['scan']
        self.assertIsInstance(entry, I.Inferred)
        self.assertTrue(any(isinstance(step, I.LoopSlotStep) for replay in entry.exits for step in replay.steps))
        self.assertEqual(set(checker.engine.applied), {'scan'})
        self.assertEqual(checker.engine.counts['applied'], checker.engine.applied['scan'])

    def test_a_callee_loop_renames_the_caller_slots_as_interpretation_does(self):
        loop = inst(16, 'loop', (), 'void', ([inst(19, 'load', (ref(1),), 'u8'),
            inst(18, 'block', (), 'void', ([inst(21, 'cmp_eq', (ref(19), Operand('constant', 3, 'u8')), 'bool'),
                inst(34, 'cond_br', (ref(21),), 'noreturn', ([inst(32, 'br', (ref(18),))], [inst(33, 'br', (ref(15),))]))],)),
            inst(37, 'repeat', (ref(16),), 'noreturn')],))
        scan = function('scan', arg(1, '*u8'), inst(15, 'block', (), 'void', ([loop],)), ret(40))
        root = function('root', inst(0, 'alloc', (), '*u8'), inst(1, 'call', call('scan', ref(0)), 'void'), ret(3))

        class Exits(Checker):
            def function(self, fn, state, args, frame):
                normal, errors = super().function(fn, state, args, frame)
                if frame == 'root':
                    self.generations = sorted({tuple(sorted(exit.generation.items())) for exit, _ in normal})
                return normal, errors
        found = {}
        for mode in ('off', 'general'):
            checker = Exits({**allocator_functions(), 'scan': [scan], 'root': [root]}, [], lambda _: '', summaries=mode)
            checker.check('root')
            found[mode] = checker.generations
        self.assertEqual(found['general'], found['off'])
        self.assertEqual(found['off'], [(('stack:root:0', 2),)])
        self.assertEqual(dict(checker.engine.applied), {'scan': 1})
        entry = checker.engine.memo.entries['scan']
        self.assertTrue(all(replay.looped for replay in entry.exits))
        self.assertEqual(entry.cleared, ('word_contents',))
        node = root.body[1]
        for words, fallbacks in (({}, 0), ({'stack:other#1': ((), (None,))}, 1)):
            state = C.State()
            state.kind['stack:root:0#1'] = 'stack'
            state.generation['stack:root:0'] = 1
            state.word_contents.update(words)
            outcome = checker.engine.apply(state, node, [C.Value(frozenset({C.Token('stack:root:0#1', (), None)}))], 'scan', 'root')
            self.assertEqual((outcome is None, checker.engine.counts['fallback:cleared']), (bool(fallbacks), fallbacks))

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
