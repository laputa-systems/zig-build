import unittest

from checker import Checker, CheckResult, Frame, MapSummary, State, Token, Value, aggregate, canonical, merge_states, state_signature, union
from parser import Function, Instruction, Operand, parse_body

ALLOCATOR = {name: [Function(name, [])] for name in ('mem.Allocator.create__func_1', 'mem.Allocator.destroy__func_2', 'mem.Allocator.free__func_3', 'mem.Allocator.alloc__func_4')}
LIST = 'array_list.Aligned(*u8,null)'
LIST_FUNCTIONS = dict(ALLOCATOR, **{LIST + '.' + name: [Function(LIST + '.' + name, [])] for name in ('append', 'pop', 'deinit')})
SWISS = 'swiss.map.Custom(hash_map.StringContext,[]const u8,u32)'
SWISS_FUNCTIONS = dict(ALLOCATOR, **{SWISS + '.' + name: [Function(SWISS + '.' + name, [])] for name in ('get', 'put', 'deinit')})

class CheckerTests(unittest.TestCase):
    def test_branch_selection_rechecks_changed_value_provenance(self):
        checker = Checker({}, [], lambda _: '')
        left = State(env={'0': Value()})
        right = State(env={'0': Value()})
        self.assertEqual(len(checker.select([left, right], 'before')), 1)
        right.env['0'].poison = True
        self.assertEqual(len(checker.select([left, right], 'after')), 2)

    def check(self, lines: str, strict: bool = False, functions: dict[str, list[Function]] | None = None, *, alternatives: int = 4) -> CheckResult:
        body = [line for line in lines.splitlines() if line]
        function = Function('example.main', body)
        all_functions = {'example.main': [function]}
        if functions:
            all_functions.update(functions)
        checker = Checker(all_functions, ['example.'], lambda _: 'fn main() void {}', strict, alternatives=alternatives)
        return checker.check('example.main')

    def test_loop_exit_keeps_lifetime_effects_after_backedge_fixpoint(self):
        prefix = """
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = load(bool, <*bool, &example.flag>)
"""
        destroy = "        %8!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])\n"
        for bound in (1, 2, 4, 8):
            for invalid in (False, True):
                for repeat in (False, True):
                    for nested in (False, True):
                        with self.subTest(bound=bound, invalid=invalid, repeat=repeat, nested=nested):
                            exit_arm = (destroy if invalid else '') + "        %9!= br(%3, @.void_value)\n"
                            stay_arm = ("        %10!= repeat(%4)\n" if repeat else
                                        "        %10!= unreach()\n")
                            if nested:
                                exit_arm = "        %11!= block(void, {\n" + ''.join(
                                    '  ' + line for line in exit_arm.splitlines(keepends=True)
                                ) + "        })\n"
                            body = prefix + """
  %3!= block(void, {
    %4!= loop(void, {
      %5!= cond_br(%2, {
""" + exit_arm + "      }, {\n" + stay_arm + """      })
    })
  })
  %12 = load(u8, %1)
  %13!= ret_safe(@.void_value)
"""
                            result = self.check(body, functions=ALLOCATOR, alternatives=bound)
                            self.assertEqual(result['verdict'], 'rejected' if invalid else 'accepted')

    def test_forced_memory_join_keeps_uninitialized_alternative(self):
        for bound in (1, 2, 4, 8):
            for reverse in (False, True):
                for complete in (False, True):
                    with self.subTest(bound=bound, reverse=reverse, complete=complete):
                        arms = list(range(5))
                        if reverse:
                            arms.reverse()
                        body = "  %0 = alloc(**u8)\n  %1 = load(usize, <*usize, &example.selector>)\n"
                        body += "  %2!= block(void, {\n    %3!= switch_br(%1, "
                        cases = []
                        for index, arm in enumerate(arms):
                            case = "else" if index == 4 else f"[<usize, {index}>]"
                            block = case + " => {\n"
                            if arm < 4 or complete:
                                block += f"      %{10 + arm} = alloc(*u8)\n"
                                block += f"      %{20 + arm}!= store(%0, %{10 + arm})\n"
                            block += f"      %{30 + arm}!= br(%2, @.void_value)\n"
                            cases.append(block)
                        body += "    }, ".join(cases) + "    })\n  })\n"
                        body += "  %40 = load(*u8, %0)\n  %41 = load(u8, %40)\n  %42!= ret_safe(@.void_value)\n"
                        result = self.check(body, alternatives=bound)
                        self.assertEqual(result['verdict'], 'accepted' if complete else 'unproven')

    def test_fallible_allocation_keeps_error_handlers_reachable(self):
        prefix = """
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %3 = call(<fn (*mem.Allocator) error{OutOfMemory}!*u8, (function 'mem.Allocator.create__func_1')>, [%0])
"""
        for form in ('try', 'is_err', 'is_non_err'):
            for invalid in (False, True):
                with self.subTest(form=form, invalid=invalid):
                    error_arm = "    %7 = load(u8, %1)\n" if invalid else ''
                    error_arm += "    %8!= ret_safe(@.void_value)\n"
                    success_arm = "    %9!= ret_safe(@.void_value)\n"
                    if form == 'try':
                        branch = "  %4 = try(%3, {\n" + error_arm + "  })\n" + success_arm.replace('    ', '  ')
                    else:
                        arms = (error_arm, success_arm) if form == 'is_err' else (success_arm, error_arm)
                        branch = f"  %4 = {form}(%3)\n  %5!= cond_br(%4, {{\n" + "  }, {\n".join(arms) + "  })\n"
                    result = self.check(prefix + branch, functions=ALLOCATOR)
                    self.assertEqual(result['verdict'], 'rejected' if invalid else 'accepted')

    def test_unsigned_air_arithmetic_boundaries(self):
        for tag, numbers, result_type, expected in (
            ('clz', [0], 'u4', 8), ('clz', [128], 'u4', 0), ('clz', [None], 'u4', None),
            ('clz', [0], 'u3', None), ('shl', [129, 1], 'u8', 2), ('shl', [1, 8], 'u8', None),
            ('shr', [128, 7], 'u8', 1), ('shr', [128, 8], 'u8', None),
            ('div_trunc', [255, 2], 'u8', 127), ('div_trunc', [2, 0], 'u8', None),
            ('mul_safe', [16, 16], 'u8', None), ('mul_safe', [15, 17], 'u8', 255),
        ):
            with self.subTest(tag=tag, numbers=numbers):
                state = State(env={str(i): Value(constant=n) for i, n in enumerate(numbers)})
                args = [Instruction(str(i), 'arg', '', [], operands=(), result_type='u8') for i in range(len(numbers))]
                operands = tuple(Operand('ref', arg.number) for arg in args)
                op = Instruction('2', tag, '', [], operands=operands, result_type=result_type)
                fn = Function('integer', [], [*args, op])
                checker = Checker({fn.name: [fn]}, [], lambda _: '')
                checker.active = [fn.name]
                checker.instruction(state, op, fn.name, 1)
                self.assertEqual(state.env['2'].constant, expected)

    def test_scalar_folding_cannot_prune_zig_integer_outcomes(self):
        for calculation, expected in (
            ('trunc(u8, <u16, 256>)', 0),
            ('div_trunc(<i16, -3>, <i16, 2>)', -1),
            ('rem(<i16, -3>, <i16, 2>)', -1),
        ):
            for invalid in (False, True):
                with self.subTest(calculation=calculation, invalid=invalid):
                    read = "    %6 = load(u8, %1)\n" if invalid else ''
                    result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %3 = {calculation}
  %4 = cmp_eq(%3, {expected})
  %5!= cond_br(%4, {{
{read}    %7!= ret_safe(@.void_value)
  }}, {{
    %8!= ret_safe(@.void_value)
  }})
""", functions=ALLOCATOR)
                    self.assertEqual(result['verdict'], 'rejected' if invalid else 'accepted')

    def test_list_deinit_preserves_free_obligations(self):
        for repeat in (False, True):
            for wrong_allocator in (False, True):
                with self.subTest(repeat=repeat, wrong_allocator=wrong_allocator):
                    handle = '%6' if wrong_allocator else '%0'
                    again = f"  %8!= call(<fn (*{LIST}, *mem.Allocator) void, (function '{LIST}.deinit')>, [%1, %0])\n" if repeat else ''
                    result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*{LIST})
  %2!= store(%1, <{LIST}, .{{ .items = &.{{}}[0..0], .capacity = 0 }}>)
  %3 = alloc(*u8)
  %4!= call(<fn (*{LIST}, *mem.Allocator, *u8) void, (function '{LIST}.append')>, [%1, %0, %3])
  %6 = alloc(*mem.Allocator)
  %7!= call(<fn (*{LIST}, *mem.Allocator) void, (function '{LIST}.deinit')>, [%1, {handle}])
{again}  %9!= ret_safe(@.void_value)
""", functions=LIST_FUNCTIONS)
                    self.assertEqual(result['verdict'], 'rejected' if repeat or wrong_allocator else 'accepted')

    def test_free_checks_one_allocation_base_with_multiple_origins(self):
        checker = Checker({}, [], lambda _: '')
        allocation = Value(frozenset({Token('heap:items', (), (1, 1)), Token('heap:items', (), (2, 1))}))
        allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        state = State(kind={'heap:items': 'heap'}, owner={'heap:items': frozenset({'stack:allocator'})},
                      extent={'heap:items': 'many'})
        checker.free(state, allocation, allocator, 'many', (3, 1))
        self.assertEqual(state.status, {'heap:items': (3, 1)})
        self.assertFalse(checker.violations)
        self.assertFalse(checker.unproven)

    def test_zero_or_one_loop_iterations_match_unrolled_lifetime_effects(self):
        prefix = """
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
"""
        for bound in (1, 2, 4, 8):
            for enters in (False, True):
                with self.subTest(bound=bound, enters=enters):
                    condition = '@.bool_true' if enters else '@.bool_false'
                    destroy = "        %6!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])\n"
                    loop = f"""
  %2!= block(void, {{
    %3!= loop(void, {{
      %4!= cond_br({condition}, {{
{destroy}        %7!= br(%2, @.void_value)
      }}, {{
        %8!= br(%2, @.void_value)
      }})
    }})
  }})
"""
                    unrolled = destroy.replace('        ', '  ') if enters else ''
                    suffix = "  %9 = load(u8, %1)\n  %10!= ret_safe(@.void_value)\n"
                    for body in (loop, unrolled):
                        result = self.check(prefix + body + suffix, functions=ALLOCATOR, alternatives=bound)
                        self.assertEqual(result['verdict'], 'rejected' if enters else 'accepted')
                        self.assertEqual({violation[0] for violation in result['violations']}, {'R1'} if enters else set())

    def test_failure_preserves_list_and_swiss_memory(self):
        allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
        container = Value(frozenset({Token('stack:container', (), (1, 1))}))
        pointer = Value(frozenset({Token('global:element', (), (1, 1))}))
        for name, functions, args, initial in (
            (LIST + '.append', LIST_FUNCTIONS, [container, allocator, pointer],
             aggregate((Value(length='zero'), Value(constant=0)))),
            (SWISS + '.put', SWISS_FUNCTIONS, [container, allocator, pointer, Value(constant=3)], Value()),
        ):
            with self.subTest(name=name):
                checker = Checker(functions, [], lambda _: '')
                state = State(kind={'stack:allocator': 'stack', 'stack:container': 'stack', 'global:element': 'global'})
                checker.memory_store(state, container, initial)
                signature = state_signature(state)
                node = Instruction('7', 'call', f"<fn (*u8) error{{OutOfMemory}}!void, (function '{name}')>, [%0])", [])
                success, error = checker.call(state, node, args, name, 'main')
                self.assertEqual(error[1].exit_kind, 'error')
                self.assertEqual(state_signature(error[0]), signature)
                self.assertEqual(success[1].exit_kind, 'success')
                self.assertNotEqual(state_signature(success[0]), signature)
                self.assertFalse(checker.unproven)

    def test_error_alternative_preserves_intervening_cleanup(self):
        body = """
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = call(<fn (*mem.Allocator) error{OutOfMemory}!*u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %4 = is_err(%2)
  %5!= cond_br(%4, {
    %6 = load(u8, %1)
    %7!= ret_safe(@.void_value)
  }, {
    %8!= ret_safe(@.void_value)
  })
"""
        result = self.check(body, functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual({violation[0] for violation in result['violations']}, {'R1'})

    def test_sqlite_row_invalidation_is_shared_by_statement_aliases(self):
        step_name = 'root.Statement.step'
        checker = Checker({step_name: [Function(step_name, [])]}, [], lambda _: '', sqlite=True)
        statement = Token('statement', (), (1, 1))
        first_row = Token('first-row', (), (3, 1))
        connection = Value(frozenset({Token('connection-wrapper', (), (1, 1))}))
        state = State(
            kind={'statement': 'sqlite-statement', 'other-statement': 'sqlite-statement',
                  'first-row': 'sqlite-row', 'other-row': 'sqlite-row'},
            owner={'first-row': frozenset({'statement'}), 'other-row': frozenset({'other-statement'})},
        )
        original = Value(frozenset({Token('original', (), (1, 1))}))
        alias = Value(frozenset({Token('alias', (), (5, 1))}))
        checker.memory_store(state, original, aggregate((connection, Value(frozenset({statement})))))
        checker.memory_store(state, alias, checker.memory_load(state, original))

        column = Instruction('1', 'call', '', [])
        row = aggregate((Value(frozenset({first_row})),))
        _, value = checker.sqlite_effect(state, column, 'main', 'sqlite-column', [row, Value(constant=0)])[0]
        self.assertEqual(value.fields[3].tokens, value.fields[4].tokens)
        self.assertEqual({token.region for token in value.fields[4].tokens}, {'first-row'})
        state.env['10'] = value.fields[4]

        step = Instruction('2', 'call', '', [])
        state.loc = (6, 5)
        done, current, error = checker.call(state, step, [alias], step_name, 'main')
        for outcome, result in (done, current, error):
            self.assertEqual(outcome.status, {'first-row': (6, 5)})
            outcome.env['2'] = result
            checker.instruction(outcome, Instruction('3', 'is_non_err', '%2)', []), 'main', 1)
            self.assertIs(outcome.env['3'].constant, result.exit_kind == 'success')
        stale_read = Instruction('5', 'slice_elem_val', '%10, @.zero_usize)', [])
        checker.instruction(error[0], Instruction('4', 'cond_br', '%3, {', [[], [stale_read]]), 'main', 1)
        self.assertIn(('R1', (0, 0), (6, 5), (6, 5)), checker.violations)
        self.assertIs(done[1].constant, False)
        replacement = next(iter(current[1].tokens)).region
        self.assertNotIn(replacement, error[0].kind)

        reset = Instruction('3', 'call', '', [])
        state.loc = (7, 5)
        checker.sqlite_effect(state, reset, 'main', 'sqlite-reset', [original])
        self.assertEqual(state.status, {'first-row': (6, 5), replacement: (7, 5)})
        self.assertFalse(checker.unproven)


    def test_sqlite_close_requires_definite_finalization_after_a_merge(self):
        checker = Checker({}, [], lambda _: '')
        db = Value(frozenset({Token('connection-wrapper', (), (1, 1))}))
        handle = Value(frozenset({Token('connection', (), (1, 1))}))
        state = State(
            kind={'connection': 'sqlite-connection', 'statement': 'sqlite-statement'},
            owner={'statement': frozenset({'connection'})},
            status={'statement': (3, 1)},
            uncertain={'statement'},
            merges=frozenset({'return:exercise'}),
            loc=(4, 1),
        )
        checker.memory_store(state, db, aggregate((handle, Value(constant=False))))
        close = Instruction('1', 'call', '', [])
        checker.sqlite_effect(state, close, 'main', 'sqlite-close', [db])
        self.assertIn('sqlite-outstanding-statements', checker.unproven)
        self.assertNotIn('connection', state.status)

        checker.unproven.clear()
        state.uncertain.clear()
        checker.sqlite_effect(state, close, 'main', 'sqlite-close', [db])
        self.assertFalse(checker.unproven)
        self.assertEqual(state.status['connection'], (4, 1))


    def test_sqlite_busy_close_keeps_connection_and_statement_live(self):
        name = 'root.Connection.close'
        checker = Checker({name: [Function(name, [])]}, [], lambda _: '', sqlite=True)
        wrapper = Value(frozenset({Token('connection-wrapper', (), (1, 1))}))
        handle = Value(frozenset({Token('connection', (), (1, 1))}))
        state = State(kind={'connection': 'sqlite-connection', 'statement': 'sqlite-statement'},
                      owner={'statement': frozenset({'connection'})})
        checker.memory_store(state, wrapper, aggregate((handle, Value(constant=False))))
        before = state_signature(state)
        node = Instruction('1', 'call', '', [])
        [(after, result)] = checker.call(state, node, [wrapper], name, 'main')
        self.assertEqual(result.exit_kind, 'error')
        self.assertEqual(state_signature(after), before)
        self.assertFalse(checker.unproven)

    def test_ret_load_reads_return_slot(self):
        result = self.check('''
  %0 = ret_ptr(*u8)
  %1!= store(%0, <u8, 4>)
  %2!= ret_load(%0!)
''')
        self.assertEqual(result['verdict'], 'accepted')

    def test_returned_pointer_to_stack_is_rejected(self):
        result = self.check('''
  %0 = ret_ptr(**u8)
  %1 = alloc(*u8)
  %2!= store(%0, %1!)
  %3!= ret_load(%0!)
''')
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual(result['violations'][0][0], 'R3')

    def test_unresolved_pointer_load_is_unproven(self):
        result = self.check("""
  %0 = load(u8, <*u8, @ptrFromInt(42)>)
  %1!= ret_safe(@.void_value)
""")
        self.assertEqual(result['verdict'], 'unproven')
        self.assertIn('unknown-provenance', result['unproven'])

    def test_unknown_instruction_is_unproven(self):
        result = self.check('''
  %0 = mystery_tag(@.void_value)
  %1!= ret_safe(@.void_value)
''')
        self.assertEqual(result['verdict'], 'unproven')
        self.assertIn('unsupported:mystery_tag', result['unproven'])

    def test_missing_library_effect_is_unproven(self):
        functions = {'library.touch': [Function('library.touch', ['  %0!= ret_safe(@.void_value)'])]}
        result = self.check("""
  %0!= call(<fn () void, (function 'library.touch')>, [])
  %1!= ret_safe(@.void_value)
""", functions=functions)
        self.assertEqual(result['verdict'], 'unproven')
        self.assertEqual(result['missing'], ['library.touch'])

    def test_pointer_reload_preserves_invalidation(self):
        names = ['mem.Allocator.create__func_1', 'mem.Allocator.destroy__func_2']
        functions = {name: [Function(name, [])] for name in names}
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = alloc(**u8)
  %3!= store(%2, %1)
  %4 = load(*u8, %2)
  %5!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %6 = load(u8, %4)
  %7!= ret_safe(@.void_value)
""", functions=functions)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual(result['violations'][0][0], 'R1')

    def test_load_after_conditional_store_is_unproven(self):
        body = """
  %0 = alloc(**u8)
  %1 = alloc(*u8)
  %2!= block(void, {
    %90 = load(bool, <*bool, &example.flag>)
    %3!= cond_br(%90, {
      %4!= store(%0, %1)
      %5!= br(%2, @.void_value)
    }, {
      %6!= br(%2, @.void_value)
    })
  })
  %7 = load(*u8, %0)
  %8 = load(u8, %7)
  %9!= ret_safe(@.void_value)
"""
        for bound in (1, 2, 4, 8):
            with self.subTest(bound=bound):
                result = self.check(body, alternatives=bound)
                self.assertEqual(result['verdict'], 'unproven')
                self.assertIn('unknown-provenance', result['unproven'])

    def test_strict_mode_rejects_overlapping_borrows(self):
        body = """
  %0 = alloc(*example.Pair)
  %1 = struct_field_ptr_index_0(*u8, %0)
  %2 = struct_field_ptr_index_0(*u8, %0)
  %3!= store(%1, @.zero_u8)
  %4 = load(u8, %2)
  %5!= ret_safe(@.void_value)
"""
        self.assertEqual(self.check(body, strict=True)['verdict'], 'rejected')
        self.assertEqual(self.check(body, strict=False)['verdict'], 'accepted')

    def test_ambiguous_callee_is_unproven(self):
        functions = {'example.f': [Function('example.f', []), Function('example.f', [])]}
        result = self.check('''
  %0!= call(<fn () void, (function 'example.f')>, [])
  %1!= ret_safe(@.void_value)
''', functions=functions)
        self.assertEqual(result['verdict'], 'unproven')
        self.assertIn('unresolved-callee', result['unproven'])

    def test_qualified_name_with_nested_quotes_resolves(self):
        name = "example.Wrapper((function 'example.inner')).f"
        functions = {name: [Function(name, ['  %0!= ret_safe(@.void_value)'])]}
        result = self.check("""
  %0!= call(<fn () void, (function 'example.Wrapper((function 'example.inner')).f')>, [])
  %1!= ret_safe(@.void_value)
""", functions=functions)
        self.assertEqual(result['verdict'], 'accepted')

    def test_noreturn_callee_effects_are_checked(self):
        helper = """
  %0 = arg(*u8, "p")
  %1 = load(u8, %0)
  %2!= trap()
"""
        for ret in ('noreturn', 'void'):
            with self.subTest(ret=ret):
                functions = dict(ALLOCATOR, **{'example.fail': [Function('example.fail', helper.strip('\n').splitlines())]})
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %3!= call(<fn (*u8) {ret}, (function 'example.fail')>, [%1])
  %4!= ret_safe(@.void_value)
""", functions=functions)
                self.assertEqual(result['verdict'], 'rejected')
                self.assertEqual([v[0] for v in result['violations']], ['R1'])

    def test_noreturn_callee_ends_the_caller_path(self):
        functions = dict(ALLOCATOR, **{'example.fail': [Function('example.fail', ['  %0!= trap()'])]})
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %3!= call(<fn () noreturn, (function 'example.fail')>, [])
  %4 = load(u8, %1)
  %5!= ret_safe(@.void_value)
""", functions=functions)
        self.assertEqual(result['verdict'], 'accepted')

    def test_callee_predicate_facts_do_not_inherit_caller_refs(self):
        for inner_ref in ('90', '91'):
            with self.subTest(inner_ref=inner_ref):
                helper = [
                    '  %2 = arg(*u8, "p")',
                    f'  %{inner_ref} = load(bool, <*bool, &example.inner>)',
                    f'  %92!= cond_br(%{inner_ref}, {{',
                    '    %93!= ret_safe(@.void_value)',
                    '  }, {',
                    '    %94 = load(u8, %2)',
                    '    %95!= ret_safe(@.void_value)',
                    '  })',
                ]
                functions = dict(ALLOCATOR, **{'example.helper': [Function('example.helper', helper)]})
                result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %90 = load(bool, <*bool, &example.outer>)
  %3!= cond_br(%90, {
    %4!= call(<fn (*u8) void, (function 'example.helper')>, [%1])
    %5!= ret_safe(@.void_value)
  }, {
    %6!= ret_safe(@.void_value)
  })
""", functions=functions)
                self.assertEqual(result['verdict'], 'rejected')
                self.assertEqual([v[0] for v in result['violations']], ['R1'])

    def test_destroying_an_interior_field_pointer_is_rejected(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *example.Pair, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = struct_field_ptr_index_1(*u8, %1)
  %3!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %2])
  %4!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual([v[0] for v in result['violations']], ['R2'])

    def test_destroying_the_allocation_base_is_accepted(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *example.Pair, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = struct_field_ptr_index_1(*u8, %1)
  %3!= store(%2, @.zero_u8)
  %4!= call(<fn (*mem.Allocator, *example.Pair) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %5!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'accepted')

    def test_free_with_the_wrong_extent_is_unproven(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %1])
  %3!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'unproven')
        self.assertEqual(result['unproven'], ['free-extent'])

    def test_freeing_an_empty_slice_constant_has_no_effect(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*[]u8)
  %2!= store(%1, <[]u8, &.{}[0..0]>)
  %3 = load([]u8, %1)
  %4!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %3])
  %5!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %3])
  %6!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'accepted')

    def test_maybe_empty_slice_still_frees_its_allocation(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0])
  %2 = alloc(*[]u8)
  %3!= store(%2, <[]u8, &.{}[0..0]>)
  %4!= block(void, {
    %90 = load(bool, <*bool, &example.flag>)
    %5!= cond_br(%90, {
      %6!= store(%2, %1)
      %7!= br(%4, @.void_value)
    }, {
      %8!= br(%4, @.void_value)
    })
  })
  %9 = load([]u8, %2)
  %10!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %9])
  %11 = slice_ptr([*]u8, %1)
  %12 = load(u8, %11)
  %13!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual([v[0] for v in result['violations']], ['R1'])

    def test_replacing_a_buffer_in_a_loop_tracks_each_generation(self):
        cases = {'': 'accepted', '    %20 = slice_ptr([*]u8, %5)\n    %21 = load(u8, %20)\n': 'rejected'}
        for stale, verdict in cases.items():
            with self.subTest(stale=bool(stale)):
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*[]u8)
  %2!= store(%1, <[]u8, &.{{}}[0..0]>)
  %3!= loop(void, {{
    %4 = call(<fn (*mem.Allocator) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0])
    %5 = load([]u8, %1)
    %6!= store(%1, %4)
    %7!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %5])
{stale}    %8!= repeat(%3)
  }})
  %9 = load([]u8, %1)
  %10!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %9])
  %11!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
                self.assertEqual(result['verdict'], verdict)
                if verdict == 'accepted':
                    self.assertEqual(result['unproven'], [])
                else:
                    self.assertEqual({v[0] for v in result['violations']}, {'R1'})

    def test_exit_merge_keeps_a_buffer_freed_only_after_replacement_live(self):
        grow = """
  %0 = arg(*mem.Allocator, "gpa")
  %1 = arg(*[]u8, "slot")
  %90 = load(bool, <*bool, &example.flag>)
  %2!= cond_br(%90, {
    %3!= ret_safe(@.void_value)
  }, {
    %4 = call(<fn (*mem.Allocator) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0])
    %5 = load([]u8, %1)
    %6!= store(%1, %4)
    %7!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %5])
    %8!= ret_safe(@.void_value)
  })
"""
        replace = """
  %0 = arg(*mem.Allocator, "gpa")
  %1 = arg(*[]u8, "slot")
  %2 = alloc(*[]u8)
  %3 = call(<fn (*mem.Allocator) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0])
  %4 = load([]u8, %1)
  %5!= store(%2, %4)
  %6!= store(%1, %3)
  %7 = load([]u8, %2)
  %8!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %7])
  %9 = alloc(*[]u8)
  %10!= store(%9, %3)
  %11!= ret_safe(@.void_value)
"""
        nested = """
  %0 = arg(*mem.Allocator, "gpa")
  %1 = arg(*[]u8, "slot")
  %90 = load(bool, <*bool, &example.flag>)
  %2!= cond_br(%90, {
    %3!= ret_safe(@.void_value)
  }, {
    %4!= call(<fn (*mem.Allocator, *[]u8) void, (function 'example.replace')>, [%0, %1])
    %5!= ret_safe(@.void_value)
  })
"""
        functions = dict(ALLOCATOR, **{'example.grow': [Function('example.grow', grow.strip('\n').splitlines())],
                                        'example.nested': [Function('example.nested', nested.strip('\n').splitlines())],
                                        'example.replace': [Function('example.replace', replace.strip('\n').splitlines())]})
        cases = (('replace', '%10', '', 'accepted'), ('grow', '%10', '', 'accepted'), ('grow', '%2', '', 'rejected'), ('nested', '%10', '', 'accepted'), ('nested', '%2', '', 'rejected'),
                 ('grow', '%10', '  %20 = alloc(**u8)\n  %21!= store(%20, <*u8, @ptrFromInt(42)>)\n', 'accepted'))
        for callee, leak, unknown, verdict in cases:
            with self.subTest(callee=callee, freed=leak, unknown=bool(unknown)):
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*[]u8)
  %2 = call(<fn (*mem.Allocator) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0])
  %3!= store(%1, {'%2!' if leak == '%10' else '%2'})
{unknown}  %4!= call(<fn (*mem.Allocator, *[]u8) void, (function 'example.{callee}')>, [%0, %1])
  %5!= call(<fn (*mem.Allocator, *[]u8) void, (function 'example.nested')>, [%0, %1])
  %10 = load([]u8, %1)
  %11!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, {leak}])
  %12!= ret_safe(@.void_value)
""", functions=functions)
                self.assertEqual(result['verdict'], verdict)
                if verdict == 'accepted':
                    self.assertEqual(result['unproven'], [])

    def test_constant_aggregate_fields_keep_empty_slices_empty(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*example.Map)
  %2!= store(%1, <example.Map, .{ .buf = &.{}[0..0], .len = 0 }>)
  %3 = load(example.Map, %1)
  %4 = struct_field_val(%3, 0)
  %5!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %4])
  %6!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %4])
  %7!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'accepted')

    def test_constant_allocator_handle_is_identified_by_its_pointer(self):
        handle = '<mem.Allocator, .{ .ptr = @as(*anyopaque, @ptrCast(&example.instance)), .vtable = &example.vtable }>'
        result = self.check(f"""
  %0 = call(<fn (mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [{handle}])
  %1!= call(<fn (mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [{handle}, %0])
  %2 = load(u8, %0)
  %3!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual([v[0] for v in result['violations']], ['R1'])
        self.assertEqual(result['unproven'], [])

    def test_whole_reload_sees_a_replaced_field(self):
        cases = {'second': 'rejected', 'first': 'accepted'}
        for freed, verdict in cases.items():
            with self.subTest(freed=freed):
                pointer = '%1' if freed == 'first' else '%2'
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3 = alloc(*example.Holder)
  %4 = aggregate_init(example.Holder, [%1])
  %5!= store(%3, %4)
  %6 = struct_field_ptr_index_0(**u8, %3)
  %7!= store(%6, %2)
  %8!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, {pointer}])
  %9 = load(example.Holder, %3)
  %10 = struct_field_val(%9, 0)
  %11 = load(u8, %10)
  %12!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
                self.assertEqual(result['verdict'], verdict)
                if verdict == 'rejected':
                    self.assertEqual([v[0] for v in result['violations']], ['R1'])

    def test_direct_field_reload_after_replacement_is_rejected(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3 = alloc(*example.Holder)
  %4 = aggregate_init(example.Holder, [%1])
  %5!= store(%3, %4)
  %6 = struct_field_ptr_index_0(**u8, %3)
  %7!= store(%6, %2)
  %8!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %2])
  %9 = load(*u8, %6)
  %10 = load(u8, %9)
  %11!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')

    def test_parameter_requirements_name_the_allocator(self):
        result = self.check("""
  %0 = arg(*mem.Allocator, "gpa")
  %1 = arg(*u8, "p")
  %2 = load(u8, %1)
  %3!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %4!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['requirements'], [
            ('free-capable', 'param:example.main:1', (), ('param:example.main:0',)),
            ('live', 'param:example.main:1', (), ()),
        ])

    def test_visible_callees_are_listed_as_discharged(self):
        functions = dict(ALLOCATOR, **{'example.read': [Function('example.read', ['  %0 = arg(*u8, "p")', '  %1 = load(u8, %0)', '  %2!= ret_safe(@.void_value)'])]})
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2!= call(<fn (*u8) void, (function 'example.read')>, [%1])
  %3!= ret_safe(@.void_value)
""", functions=functions)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['discharged'], ['example.read'])
        self.assertEqual(result['requirements'], [])

    def test_print_contract_covers_only_scalar_and_string_arguments(self):
        functions = {'debug.print__func_9': [Function('debug.print__func_9', [])]}
        cases = {'': 'accepted', 'u16': 'accepted', '[]const u8': 'accepted', 'example.Point': 'unproven', '*u16': 'unproven'}
        for argument, verdict in cases.items():
            with self.subTest(argument=argument):
                result = self.check(f"""
  %0 = aggregate_init(struct {{ {argument} }}, [@.zero_u16])
  %1!= call(<fn (struct {{ {argument} }}) void, (function 'debug.print__func_9')>, [%0])
  %2!= ret_safe(@.void_value)
""", functions=functions)
                self.assertEqual(result['verdict'], verdict)
                if verdict == 'unproven':
                    self.assertEqual(result['unproven'], ['contract-scope'])

    def test_scalar_results_of_unknown_operands_are_integers(self):
        result = self.check("""
  %0 = load(*u8, <**u8, @ptrFromInt(64)>)
  %4 = int_from_ptr(%0)
  %1 = add(%0, @.one_usize)
  %2 = cmp_lt(%1, @.one_usize)
  %3!= ret_safe(@.void_value)
""")
        self.assertEqual(result['unproven'], ['unknown-provenance'])

    def test_pointer_arithmetic_keeps_the_region(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0])
  %2 = slice_ptr([*]u8, %1)
  %3 = ptr_add([*]u8, %2, @.one_usize)
  %4!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %1])
  %5 = load(u8, %3)
  %6!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual([v[0] for v in result['violations']], ['R1'])

    def test_memcpy_carries_pointer_provenance(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = alloc(*[1]*u8)
  %3 = alloc(*[1]*u8)
  %4 = ptr_elem_ptr(**u8, %2, @.zero_usize)
  %5!= store(%4, %1)
  %6!= memcpy(%3, %2)
  %7!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %8 = ptr_elem_ptr(**u8, %3, @.zero_usize)
  %9 = load(*u8, %8)
  %10 = load(u8, %9)
  %11!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual([v[0] for v in result['violations']], ['R1'])

    def test_list_growth_invalidates_element_pointers(self):
        for stale, verdict in ((False, 'accepted'), (True, 'rejected')):
            with self.subTest(stale=stale):
                read = '%7' if stale else '%10'
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*{LIST})
  %2!= store(%1, <{LIST}, .{{ .items = &.{{}}[0..0], .capacity = 0 }}>)
  %3 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %4!= call(<fn (*{LIST}, *mem.Allocator, *u8) void, (function '{LIST}.append')>, [%1, %0, %3])
  %5 = struct_field_ptr_index_0(*[]*u8, %1)
  %6 = load([]*u8, %5)
  %7 = slice_elem_ptr(**u8, %6, @.zero_usize)
  %8!= call(<fn (*{LIST}, *mem.Allocator, *u8) void, (function '{LIST}.append')>, [%1, %0, %3])
  %9 = load([]*u8, %5)
  %10 = slice_elem_ptr(**u8, %9, @.zero_usize)
  %11 = load(*u8, {read})
  %12 = call(<fn (*{LIST}) ?*u8, (function '{LIST}.pop')>, [%1])
  %13!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %12])
  %14!= call(<fn (*{LIST}, *mem.Allocator) void, (function '{LIST}.deinit')>, [%1, %0])
  %15!= ret_safe(@.void_value)
""", functions=LIST_FUNCTIONS)
                self.assertEqual(result['verdict'], verdict)
                if verdict == 'accepted':
                    self.assertEqual(result['unproven'], [])
                else:
                    self.assertEqual({v[0] for v in result['violations']}, {'R1'})

    def test_free_of_a_freed_alternative_is_rejected(self):
        cases = {'': ('accepted', set()), '  %20!= call(<fn (*mem.Allocator, *u8) void, (function \'mem.Allocator.destroy__func_2\')>, [%0, %2])\n': ('rejected', {'R2'})}
        for prefree, (verdict, rules) in cases.items():
            with self.subTest(prefree=bool(prefree)):
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3 = alloc(**u8)
  %4!= store(%3, %1)
{prefree}  %5!= block(void, {{
    %6!= cond_br(@.bool_true, {{
      %7!= store(%3, %2)
      %8!= br(%5, @.void_value)
    }}, {{
      %9!= br(%5, @.void_value)
    }})
  }})
  %10 = load(*u8, %3)
  %11!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %10])
  %12!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
                self.assertEqual(result['verdict'], verdict)
                if rules:
                    self.assertEqual({v[0] for v in result['violations']}, rules)

    def test_state_equality_distinguishes_lifetime_certainty(self):
        definite, possible = State(), State()
        for state in (definite, possible):
            state.kind['heap:a#1'] = 'heap'
            state.status['heap:a#1'] = (3, 1)
        possible.uncertain.add('heap:a#1')
        self.assertNotEqual(state_signature(definite), state_signature(possible))
        other_owner = State(kind=dict(definite.kind), status=dict(definite.status), owner={'heap:a#1': frozenset(['stack:b#1'])})
        self.assertNotEqual(state_signature(definite), state_signature(other_owner))

    def test_state_equality_distinguishes_transfer_relevant_facts(self):
        base = State(kind={'heap:a#1': 'heap'}, status={'heap:a#1': (3, 1)}, extent={'heap:a#1': 'one'}, generation={'site': 2})
        variants = [State(kind={'heap:a#1': 'stack'}, status=dict(base.status), extent=dict(base.extent), generation=dict(base.generation)),
                    State(kind=dict(base.kind), status=dict(base.status), extent={'heap:a#1': 'many'}, generation=dict(base.generation)),
                    State(kind=dict(base.kind), status=dict(base.status), extent=dict(base.extent), generation={'site': 3}),
                    State(kind=dict(base.kind), status=dict(base.status), extent=dict(base.extent), generation=dict(base.generation), env={'4': Value(exit_kind='error')})]
        self.assertEqual(len({state_signature(base)} | {state_signature(state) for state in variants}), 5)

    def test_merge_keeps_only_facts_common_to_every_input(self):
        def merged(assumptions):
            states = [State(assumptions=dict(item)) for item in assumptions]
            return merge_states(states, 'test:merge')
        self.assertEqual(merged([{'90': True}, {'90': False}, {'90': True}]).assumptions, {})
        self.assertEqual(merged([{'90': True}, {}]).assumptions, {})
        self.assertEqual(merged([{'90': True}, {'90': True}]).assumptions, {'90': True})

    def test_union_join_laws(self):
        a = Value(frozenset([Token('heap:a#1', (), (1, 1))]), fields=(Value(constant=1),))
        b = Value(frozenset([Token('heap:b#1', (), (2, 2))]), fields=(Value(constant=2),))
        c = Value(frozenset([Token('heap:c#1', (), (3, 3))]))
        self.assertEqual(canonical(union([a, b])), canonical(union([b, a])))
        self.assertEqual(canonical(union([a, a])), canonical(a))
        self.assertEqual(canonical(union([union([a, b]), c])), canonical(union([a, union([b, c])])))

    def test_state_equality_includes_saved_callers(self):
        first, second = State(), State()
        first.callers = [Frame({'1': Value(constant=1)})]
        second.callers = [Frame({'1': Value(constant=2)})]
        self.assertNotEqual(state_signature(first), state_signature(second))

    def test_redefining_a_reference_drops_its_predicate_fact(self):
        checker = Checker({}, [], lambda _: '')
        state = State(assumptions={'90': True})
        state.env['90'] = Value(constant=True)
        node = Instruction('90', 'load', 'bool, <*bool, &example.flag>', [])
        checker.instruction(state, node, 'example.main', 1)
        self.assertNotIn('90', state.assumptions)

    def test_summary_region_takes_only_weak_updates(self):
        checker = Checker({}, [], lambda _: '')
        state = State()
        state.kind['heap:s#0'] = 'heap'
        old, new = Token('heap:old#1', (), (1, 1)), Token('heap:new#1', (), (2, 1))
        state.memory[('heap:s#0', (('field', 0),))] = Value(frozenset([old]))
        checker.memory_store(state, Value(frozenset([Token('heap:s#0', (('field', 0),), (3, 1))])), Value(frozenset([new])))
        self.assertEqual({t.region for t in state.memory[('heap:s#0', (('field', 0),))].tokens}, {'heap:old#1', 'heap:new#1'})

    def test_byte_copy_over_an_aggregate_replaces_its_pointer(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3 = alloc(*example.Holder)
  %4 = alloc(*example.Holder)
  %5 = aggregate_init(example.Holder, [%1])
  %6!= store(%3, %5)
  %7 = aggregate_init(example.Holder, [%2])
  %8!= store(%4, %7)
  %9 = ptr_cast([*]u8, %3)
  %10 = ptr_cast([*]const u8, %4)
  %11!= memcpy(%9, %10)
  %12!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %2])
  %13 = struct_field_ptr_index_0(**u8, %3)
  %14 = load(*u8, %13)
  %15 = load(u8, %14)
  %16!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual({v[0] for v in result['violations']}, {'R1'})

    def test_byte_copy_drops_the_destination_pointer(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3 = alloc(*example.Holder)
  %4 = alloc(*example.Holder)
  %5 = aggregate_init(example.Holder, [%1])
  %6!= store(%3, %5)
  %7 = aggregate_init(example.Holder, [%2])
  %8!= store(%4, %7)
  %9 = ptr_cast([*]u8, %3)
  %10 = ptr_cast([*]const u8, %4)
  %11!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %12!= memcpy(%9, %10)
  %13 = struct_field_ptr_index_0(**u8, %3)
  %14 = load(*u8, %13)
  %15 = load(u8, %14)
  %16!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

    def test_copy_from_unknown_contents_poisons_the_destination(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = alloc(*u8)
  %3 = alloc(*example.Holder)
  %4 = aggregate_init(example.Holder, [%1])
  %5!= store(%3, %4)
  %6 = ptr_cast([*]u8, %3)
  %7 = ptr_cast([*]u8, %2)
  %8!= memcpy(%6, %7)
  %9 = struct_field_ptr_index_0(**u8, %3)
  %10 = load(*u8, %9)
  %11 = load(u8, %10)
  %12!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'unproven')
        self.assertIn('memory-copy', result['unproven'])

    def test_byte_copy_between_byte_slices_is_not_an_unknown(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %2 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %3 = slice_ptr([*]u8, %1)
  %4 = slice_ptr([*]u8, %2)
  %5!= memcpy(%4, %3)
  %6!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %1])
  %7!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %2])
  %8!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

    def test_conditional_replacement_keeps_the_live_pointer(self):
        successful = """
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = alloc(**u8)
  %3!= store(%2, %1)
  %4!= block(void, {
    %90 = load(bool, <*bool, &example.flag>)
    %5!= cond_br(%90, {
      %6 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
      %7!= store(%2, %6)
      %8!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
      %9!= br(%4, @.void_value)
    }, {
      %10!= br(%4, @.void_value)
    })
  })
  %11 = load(*u8, %2)
  %12 = load(u8, %11)
  %13!= ret_safe(@.void_value)
"""
        stale = """
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = alloc(**u8)
  %3!= store(%2, %1)
  %4!= block(void, {
    %90 = load(bool, <*bool, &example.flag>)
    %5!= cond_br(%90, {
      %6!= br(%4, @.void_value)
    }, {
      %7 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
      %8!= store(%2, %7)
      %9!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
      %10!= br(%4, @.void_value)
    })
  })
  %11 = load(u8, %1)
  %12!= ret_safe(@.void_value)
"""
        for body, verdict in ((successful, 'accepted'), (stale, 'rejected')):
            for order in ('first', 'second'):
                with self.subTest(stale=body is stale, order=order):
                    arms = body.split('    %5!= cond_br(%90, {\n')
                    if order == 'second' and len(arms) == 2:
                        head, tail = arms
                        first, rest = tail.split('    }, {\n', 1)
                        second, end = rest.split('    })\n', 1)
                        body = head + '    %5!= cond_br(%90, {\n' + second + '    }, {\n' + first + '    })\n' + end
                    result = self.check(body, functions=ALLOCATOR)
                    self.assertEqual(result['verdict'], verdict)

    def test_alternative_bound_merges_instead_of_dropping(self):
        checker = Checker({}, [], lambda _: '')
        checker.alternatives = 4
        states = [State(env={'0': Value(frozenset([Token(f'heap:x#{index}', (), (index, 1))]))}) for index in range(5)]
        selected = checker.select(states, 'test:join')
        self.assertEqual(len(selected), 1)
        self.assertEqual(checker.merges, {'test:join'})
        checker.violation(selected[0], 'R1', (1, 1), (2, 2), (3, 3))
        self.assertEqual(checker.violations, set())
        self.assertEqual(checker.unproven, {'merged-alternatives:test:join'})

    def test_known_false_branch_is_pruned(self):
        result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2!= block(void, {
    %3!= cond_br(@.bool_true, {
      %4!= br(%2, @.void_value)
    }, {
      %5!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
      %6!= br(%2, @.void_value)
    })
  })
  %7 = load(u8, %1)
  %8!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'accepted')

    def test_repeated_condition_excludes_the_incompatible_path(self):
        result = self.check("""
  %0 = alloc(**u8)
  %1 = alloc(*u8)
  %2 = load(bool, <*bool, &example.flag>)
  %3!= block(void, {
    %4!= cond_br(%2, {
      %5!= store(%0, %1)
      %6!= br(%3, @.void_value)
    }, {
      %7!= br(%3, @.void_value)
    })
  })
  %8!= block(void, {
    %9!= cond_br(%2, {
      %10 = load(*u8, %0)
      %11 = load(u8, %10)
      %12!= br(%8, @.void_value)
    }, {
      %13!= br(%8, @.void_value)
    })
  })
  %14!= ret_safe(@.void_value)
""")
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

    def test_stores_mark_initialised_cells(self):
        checker = Checker({}, [], lambda _: '')
        state = State()
        state.kind['stack:s'] = 'stack'
        checker.memory_store(state, Value(frozenset([Token('stack:s', (), (1, 1))])), Value())
        self.assertEqual(state.memory[('stack:s', ())].initialization, 'definite')

    def test_uninitialised_cell_is_unknown_for_pointers_but_scalar_for_bytes(self):
        pointer = self.check("""
  %0 = alloc(**u8)
  %1 = load(*u8, %0)
  %2 = load(u8, %1)
  %3!= ret_safe(@.void_value)
""")
        self.assertEqual(pointer['verdict'], 'unproven')
        self.assertEqual(pointer['unproven'], ['unknown-provenance'])
        scalar = self.check("""
  %0 = alloc(*u8)
  %1 = load(u8, %0)
  %2!= ret_safe(@.void_value)
""")
        self.assertEqual(scalar['verdict'], 'accepted')

    def test_switch_arms_stay_inside_switch(self):
        body = parse_body('''
  %0!= switch_br(@.zero_usize, [@.zero_usize] => {
      %1!= ret_safe(@.void_value)
    }, else => {
      %2!= ret_safe(@.void_value)
    }
  )
  %3!= ret_safe(@.void_value)
'''.strip('\n').splitlines())
        self.assertEqual([node.number for node in body], ['0', '3'])
        self.assertEqual([[node.number for node in arm] for arm in body[0].arms], [['1'], ['2']])

    def test_element_loop_without_a_traversal_summary_is_unproven(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*{LIST})
  %2!= store(%1, <{LIST}, .{{ .items = &.{{}}[0..0], .capacity = 0 }}>)
  %3 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %4 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %5!= call(<fn (*{LIST}, *mem.Allocator, *u8) void, (function '{LIST}.append')>, [%1, %0, %3])
  %6!= call(<fn (*{LIST}, *mem.Allocator, *u8) void, (function '{LIST}.append')>, [%1, %0, %4])
  %7!= loop(void, {{
    %8 = struct_field_ptr_index_0(*[]*u8, %1)
    %9 = load([]*u8, %8)
    %10 = alloc(*usize)
    %11!= store(%10, @.zero_usize)
    %12 = load(usize, %10)
    %13 = slice_elem_val(%9, %12)
    %14!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %13])
    %15 = add(%12, @.one_usize)
    %16!= store(%10, %15)
    %17!= repeat(%7)
  }})
  %18!= ret_safe(@.void_value)
""", functions=LIST_FUNCTIONS)
        self.assertNotEqual(result['verdict'], 'accepted')

    def test_first_weak_store_does_not_poison_the_cell(self):
        checker = Checker({}, [], lambda _: '')
        state = State()
        state.kind['heap:l#1'] = 'heap'
        slot = Value(frozenset([Token('heap:l#1', (('elem', '?'),), (1, 1))]))
        field = Value(frozenset([Token('heap:p#1', (), (1, 1))]))
        element = Value(field.tokens, fields=(field,))
        checker.memory_store(state, slot, element)
        cell = state.memory[('heap:l#1', (('elem', '?'),))]
        self.assertFalse(cell.poison)
        self.assertEqual(len(cell.fields), 1)
        other = Value(frozenset([Token('heap:p#2', (), (2, 1))]), fields=(field,))
        checker.memory_store(state, slot, other)
        cell = state.memory[('heap:l#1', (('elem', '?'),))]
        self.assertFalse(cell.poison)
        self.assertEqual(len(cell.fields), 1)
        self.assertEqual({token.region for token in cell.tokens}, {'heap:p#1', 'heap:p#2'})

    def test_loading_an_empty_slice_is_not_an_unknown(self):
        result = self.check("""
  %0 = alloc(*[]u8)
  %1!= store(%0, <[]u8, &.{}[0..0]>)
  %2 = load([]u8, %0)
  %3 = slice_elem_val(%2, @.zero_usize)
  %4!= ret_safe(@.void_value)
""")
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

    def test_merged_alternatives_report_deadness_as_maybe_dead(self):
        checker = Checker({}, [], lambda _: '')
        checker.alternatives = 1
        token = Token('heap:x#1', (), (1, 1))
        first, second = State(env={'0': Value(frozenset([token]))}), State(env={'0': Value(frozenset([token]))})
        for state in (first, second):
            state.kind['heap:x#1'] = 'heap'
            state.extent['heap:x#1'] = 'one'
            state.owner['heap:x#1'] = frozenset(['stack:h#1'])
        first.status['heap:x#1'] = (2, 2)
        merged = checker.select([first, second], 'test:merge')
        self.assertEqual(len(merged), 1)
        checker.free(merged[0], Value(frozenset([token])),
                     Value(frozenset([Token('stack:h#1', (), (2, 2))])), 'one', (3, 3))
        self.assertEqual(checker.violations, set())
        self.assertEqual(checker.unproven, {'maybe-dead'})

    def test_poison_only_affects_lifetime_at_the_matching_projection(self):
        old = Value(frozenset({Token('heap:old#1', (), (1, 1))}))
        replacement = Value(frozenset({Token('heap:new#1', (), (2, 1))}))
        opaque = Value(poison=True)
        for reverse in (False, True):
            for opaque_alias in (False, True):
                with self.subTest(reverse=reverse, opaque_alias=opaque_alias):
                    live = State(env={'1': aggregate((old, opaque))})
                    dead_fields = (opaque if opaque_alias else replacement, opaque)
                    dead = State(env={'1': aggregate(dead_fields)}, status={'heap:old#1': (3, 1)})
                    paths = [live, dead]
                    if reverse:
                        paths.reverse()
                    checker = Checker({}, [], lambda _: '', alternatives=1)
                    merged, = checker.select(paths, 'test:projection')
                    checker.use(merged, merged.env['1'].fields[0])
                    if opaque_alias:
                        self.assertIn('heap:old#1', merged.uncertain)
                        self.assertIn('unknown-provenance', checker.unproven)
                    else:
                        self.assertNotIn('heap:old#1', merged.status)
                        self.assertFalse(checker.unproven)
                    checker.use(merged, merged.env['1'].fields[1])
                    self.assertIn('unknown-provenance', checker.unproven)

    def test_whole_opaque_value_covers_named_field_at_join(self):
        target = Value(frozenset({Token('heap:old#1', (), (1, 1))}))
        known = State(env={'1': aggregate((target,))})
        opaque = State(env={'1': Value(poison=True)}, status={'heap:old#1': (2, 1)})
        merged = merge_states([known, opaque], 'test:opaque')
        self.assertIn('heap:old#1', merged.uncertain)
        checker = Checker({}, [], lambda _: '')
        checker.use(merged, merged.env['1'])
        self.assertIn('unknown-provenance', checker.unproven)

    def test_partial_ssa_aggregate_keeps_lifetime_uncertainty(self):
        region = 'heap:old#1'
        old = Value(frozenset({Token(region, (), (1, 1))}))
        replacement = Value(frozenset({Token('heap:new#1', (), (2, 1))}))
        live = State(env={'1': aggregate((old,))})
        partial = Value(fields=(replacement,), initialization='partial')
        dead = State(env={'1': partial}, status={region: (3, 1)})
        merged = merge_states([live, dead], 'test:partial')
        self.assertIn(region, merged.uncertain)

    def test_partial_memory_aggregate_survives_a_second_join(self):
        region = 'heap:old#1'
        old = Value(frozenset({Token(region, (), (1, 1))}))
        replacement = Value(frozenset({Token('heap:new#1', (), (2, 1))}))
        slot = ('stack:slot#1', ())
        freed = {region: (3, 1)}
        partial = merge_states([State(memory={slot: aggregate((replacement,))}, status=freed),
                                State(status=freed)], 'test:missing-storage')
        live = State(memory={slot: aggregate((old,))})
        merged = merge_states([live, partial], 'test:partial-ancestor')
        self.assertIn(region, merged.uncertain)
        checker = Checker({}, [], lambda _: '')
        checker.use(merged, merged.memory[slot])
        self.assertIn('unknown-provenance', checker.unproven)
        self.assertIn('maybe-dead', checker.unproven)

    def test_opaque_wildcard_keeps_lifetime_uncertainty_for_a_concrete_cell(self):
        region = 'heap:old#1'
        old = Value(frozenset({Token(region, (), (1, 1))}))
        array = 'stack:items#1'
        live = State(memory={(array, (('elem', 1),)): old})
        dead = State(memory={(array, (('elem', '?'),)): Value(poison=True)}, status={region: (3, 1)})
        merged = merge_states([live, dead], 'test:opaque-index')
        self.assertIn(region, merged.uncertain)

    def test_known_aliases_keep_deadness_in_saved_values(self):
        region = 'heap:old#1'
        alias = Value(frozenset({Token(region, (), (1, 1))}))
        slot = ('stack:slot#1', ())
        for reference in (
            State(memory={slot: alias}),
            State(callers=[Frame({'7': alias})]),
            State(result=alias),
            State(maps={frozenset({slot}): MapSummary(keys=alias.tokens)}),
            State(maps={frozenset({slot}): MapSummary(tables=frozenset({region}))}),
        ):
            with self.subTest(reference=reference):
                reference.status[region] = (2, 1)
                merged = merge_states([reference, State(env={'1': alias})], 'test:known-alias')
                self.assertIn(region, merged.uncertain)
                checker = Checker({}, [], lambda _: '')
                checker.use(merged, alias)
                self.assertEqual(checker.unproven, {'maybe-dead'})

    def test_swiss_map_put_and_deinit_keep_key_bytes_usable(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %2 = alloc(*{SWISS})
  %3!= call(<fn (*{SWISS}, mem.Allocator, []const u8, u32) void, (function '{SWISS}.put')>, [%2, %0, %1, @.zero_u32])
  %4!= call(<fn (*{SWISS}, mem.Allocator) void, (function '{SWISS}.deinit')>, [%2, %0])
  %5 = slice_ptr([*]u8, %1)
  %6 = load(u8, %5)
  %7!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %1])
  %8!= ret_safe(@.void_value)
""", functions=SWISS_FUNCTIONS)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])
        self.assertTrue(any('swiss' in name and 'put' in name for name in result['contracts']))
        self.assertTrue(any('swiss' in name and 'deinit' in name for name in result['contracts']))
        self.assertIn(SWISS + '.put', result['contract_instances'])
        self.assertIn(SWISS + '.deinit', result['contract_instances'])

    def test_swiss_map_get_reads_the_key_and_catches_dead_bytes(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %2 = alloc(*{SWISS})
  %3!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %1])
  %4 = call(<fn (*const {SWISS}, []const u8) ?u32, (function '{SWISS}.get')>, [%2, %1])
  %5!= ret_safe(@.void_value)
""", functions=SWISS_FUNCTIONS)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual({v[0] for v in result['violations']}, {'R1'})

    def test_swiss_map_get_reads_retained_keys(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %2 = alloc(*{SWISS})
  %3!= call(<fn (*{SWISS}, mem.Allocator, []const u8, u32) void, (function '{SWISS}.put')>, [%2, %0, %1, @.zero_u32])
  %4!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %1])
  %5 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %6 = call(<fn (*const {SWISS}, []const u8) ?u32, (function '{SWISS}.get')>, [%2, %5])
  %7 = call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %5])
  %8!= ret_safe(@.void_value)
""", functions=SWISS_FUNCTIONS)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual({v[0] for v in result['violations']}, {'R1'})

    def test_loop_that_frees_element_zero_twice_is_not_teardown(self):
        loads = {
            False: ('%20 = slice_elem_val(%1, %9)', '%20'),
            True: ('%20 = slice_elem_ptr(*u8, %1, %9)\n      %21 = load(*u8, %20)', '%21'),
        }
        for direct, (load, pointer) in loads.items():
            with self.subTest(direct=direct):
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []*u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.two_usize])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3 = slice_elem_ptr(*u8, %1, @.zero_usize)
  %4!= store(%3, %2)
  %5 = alloc(*usize)
  %6!= store(%5, <usize, 0>)
  %7!= block(void, {{
    %8!= loop({{
      %9 = load(usize, %5)
      {load}
      %10!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, {pointer}])
      %11 = load(usize, %5)
      %12 = add(%11, 1)
      %13!= store(%5, %12)
      %14 = cmp_lt(%12, 2)
      %15!= cond_br(%14, {{
        %16!= repeat()
      }}, {{
        %17!= br(%7, @.void_value)
      }})
    }})
  }})
  %18!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
                if direct:
                    self.assertEqual(result['verdict'], 'rejected')
                    self.assertEqual({v[0] for v in result['violations']}, {'R2'})
                else:
                    self.assertNotEqual(result['verdict'], 'accepted')

    def test_partial_copy_leaves_untouched_pointer_field_dangling(self):
        copies = {
            'field_source': '''
  %9 = ptr_cast([*]u8, %3)
  %10 = struct_field_ptr_index_0(**u8, %4)
  %11 = ptr_cast([*]const u8, %10)
  %12!= memcpy(%9, %11)
  %13 = struct_field_ptr_index_1(**u8, %3)
''',
            'byte_length': '''
  %9 = ptr_cast([*]u8, %3)
  %10 = ptr_cast([*]const u8, %4)
  %11 = slice([]u8, %9, <usize, 8>)
  %12!= memcpy(%11, %10)
  %13 = struct_field_ptr_index_1(**u8, %3)
''',
        }
        for name, copy in copies.items():
            with self.subTest(copy=name):
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3 = alloc(*example.Holder)
  %4 = alloc(*example.Holder)
  %5 = aggregate_init(example.Holder, [%1, %2])
  %6!= store(%3, %5)
  %7!= store(%4, %5)
  %8!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %2])
  {copy}
  %14 = load(*u8, %13)
  %15 = load(u8, %14)
  %16!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
                self.assertEqual(result['verdict'], 'rejected')
                self.assertEqual({v[0] for v in result['violations']}, {'R1'})

    def test_unknown_index_write_can_replace_an_initialized_pointer(self):
        for stale in (False, True):
            for path in ((('elem', 0),), (('elem', 0), ('field', 1))):
                with self.subTest(stale=stale, path=path):
                    checker = Checker({}, [], lambda _: '')
                    state = State(kind={'heap:other': 'heap'},
                                  owner={'heap:other': frozenset({'stack:allocator'})},
                                  extent={'heap:other': 'one'})
                    exact = Value(frozenset({Token('stack:slots', path, (1, 1))}))
                    wildcard = Value(frozenset({Token('stack:slots', (('elem', '?'), *path[1:]), (2, 1))}))
                    allocator = Value(frozenset({Token('stack:allocator', (), (1, 1))}))
                    live = Value(frozenset({Token('heap:live', (), (1, 1))}))
                    other = Value(frozenset({Token('heap:other', (), (2, 1))}))
                    checker.memory_store(state, exact, live)
                    checker.memory_store(state, wildcard, other)
                    if stale:
                        checker.free(state, other, allocator, 'one', (3, 1))
                    pointer = checker.memory_load(state, exact)
                    self.assertEqual(pointer.initialization, 'definite')
                    self.assertEqual(pointer.tokens, live.tokens | other.tokens)
                    checker.use(state, pointer)
                    self.assertFalse(checker.unproven)
                    self.assertEqual({item[0] for item in checker.violations}, {'R1'} if stale else set())

    def test_unknown_index_write_does_not_initialize_a_concrete_slot(self):
        writes = {
            'unknown': ('%3 = load(bool, <*bool, &example.flag>)\n  %4 = slice_elem_ptr(*u8, %1, %3)', 'unproven'),
            'one': ('%4 = slice_elem_ptr(*u8, %1, @.one_usize)', 'unproven'),
            'zero': ('%4 = slice_elem_ptr(*u8, %1, @.zero_usize)', 'accepted'),
        }
        for name, (write, expected) in writes.items():
            with self.subTest(write=name):
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []*u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.two_usize])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  {write}
  %5!= store(%4, %2)
  %6 = slice_elem_ptr(*u8, %1, @.zero_usize)
  %7 = load(*u8, %6)
  %8 = load(u8, %7)
  %9!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
                self.assertEqual(result['verdict'], expected)
                if expected == 'unproven':
                    self.assertIn('unknown-provenance', result['unproven'])

    def test_free_before_publishing_a_copied_payload_is_rejected(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %2!= call(<fn (*mem.Allocator, []u8) void, (function 'mem.Allocator.free__func_3')>, [%0, %1])
  %3 = alloc(*{LIST})
  %4!= store(%3, <{LIST}, .{{ .items = &.{{}}[0..0], .capacity = 0 }}>)
  %5!= call(<fn (*{LIST}, *mem.Allocator, []u8) void, (function '{LIST}.append')>, [%3, %0, %1])
  %6 = struct_field_ptr_index_0(*[]u8, %3)
  %7 = load([]u8, %6)
  %8 = slice_elem_ptr(*u8, %7, @.zero_usize)
  %9 = load([]u8, %8)
  %10 = slice_ptr([*]u8, %9)
  %11 = load(u8, %10)
  %12!= ret_safe(@.void_value)
""", functions=LIST_FUNCTIONS)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual({v[0] for v in result['violations']}, {'R1'})


    def test_first_list_append_keeps_the_element_shape(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*{LIST})
  %2!= store(%1, <{LIST}, .{{ .items = &.{{}}[0..0], .capacity = 0 }}>)
  %3 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %4!= call(<fn (*{LIST}, *mem.Allocator, *u8) void, (function '{LIST}.append')>, [%1, %0, %3])
  %5 = struct_field_ptr_index_0(*[]*u8, %1)
  %6 = load([]*u8, %5)
  %7 = slice_elem_ptr(**u8, %6, @.zero_usize)
  %8 = load(*u8, %7)
  %9 = load(u8, %8)
  %10!= ret_safe(@.void_value)
""", functions=LIST_FUNCTIONS)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

    def test_empty_list_deinit_has_no_effect(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*{LIST})
  %2!= store(%1, <{LIST}, .{{ .items = &.{{}}[0..0], .capacity = 0 }}>)
  %3!= call(<fn (*{LIST}, *mem.Allocator) void, (function '{LIST}.deinit')>, [%1, %0])
  %4!= ret_safe(@.void_value)
""", functions=LIST_FUNCTIONS)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

    def test_swiss_get_on_an_empty_map_is_not_unknown(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %2 = alloc(*{SWISS})
  %3 = call(<fn (*const {SWISS}, []const u8) ?u32, (function '{SWISS}.get')>, [%2, %1])
  %4!= ret_safe(@.void_value)
""", functions=SWISS_FUNCTIONS)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

    def test_is_non_null_prunes_an_impossible_payload_branch(self):
        result = self.check("""
  %0 = alloc(*?usize)
  %1!= store(%0, <@TypeOf(null), null>)
  %2 = load(?usize, %0)
  %3 = is_non_null(%2)
  %4!= cond_br(%3, {
    %5 = load(u8, <*u8, undefined>)
    %6 = alloc(*u8)
    %7 = load(u8, %6)
    %8!= ret_safe(@.void_value)
  }, {
    %9!= ret_safe(@.void_value)
  })
""")
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

    def test_string_literal_slice_is_static_provenance(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*{SWISS})
  %2 = call(<fn (*const {SWISS}, []const u8) ?u32, (function '{SWISS}.get')>, [%1, <[]const u8, "retained"[0..8]>])
  %3!= ret_safe(@.void_value)
""", functions=SWISS_FUNCTIONS)
        self.assertEqual(result['verdict'], 'accepted')
        self.assertEqual(result['unproven'], [])

if __name__ == '__main__':
    unittest.main()
