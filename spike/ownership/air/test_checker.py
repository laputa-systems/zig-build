import unittest

from checker import Checker, CheckResult, State, Token, Value, merge_states, state_signature
from parser import Function, parse_body

ALLOCATOR = {name: [Function(name, [])] for name in ('mem.Allocator.create__func_1', 'mem.Allocator.destroy__func_2', 'mem.Allocator.free__func_3', 'mem.Allocator.alloc__func_4')}
LIST = 'array_list.Aligned(*u8,null)'
LIST_FUNCTIONS = dict(ALLOCATOR, **{LIST + '.' + name: [Function(LIST + '.' + name, [])] for name in ('append', 'pop', 'deinit')})
SWISS = 'swiss.map.Custom(hash_map.StringContext,[]const u8,u32)'
SWISS_FUNCTIONS = dict(ALLOCATOR, **{SWISS + '.' + name: [Function(SWISS + '.' + name, [])] for name in ('get', 'put', 'deinit')})

class CheckerTests(unittest.TestCase):
    def check(self, lines: str, strict: bool = False, functions: dict[str, list[Function]] | None = None) -> CheckResult:
        body = [line for line in lines.splitlines() if line]
        function = Function('example.main', body)
        all_functions = {'example.main': [function]}
        if functions:
            all_functions.update(functions)
        checker = Checker(all_functions, ['example.'], lambda _: 'fn main() void {}', strict)
        return checker.check('example.main')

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
        result = self.check("""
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
""")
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
                    State(kind=dict(base.kind), status=dict(base.status), extent=dict(base.extent), generation=dict(base.generation), checks={'4': ('7', True)})]
        self.assertEqual(len({state_signature(base)} | {state_signature(state) for state in variants}), 5)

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
        self.assertIn(('stack:s', ()), state.initialized)
        unknown = Value(frozenset([Token('stack:s', (('elem', '?'),), (1, 1))]))
        checker.memory_store(state, unknown, Value())
        self.assertNotIn(('stack:s', (('elem', '?'),)), state.initialized)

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

    def test_element_teardown_runs_once_and_frees_every_element(self):
        def body(stale: str) -> str:
            return f"""
  %0 = alloc(*mem.Allocator)
  %1 = alloc(*{LIST})
  %2!= store(%1, <{LIST}, .{{ .items = &.{{}}[0..0], .capacity = 0 }}>)
  %3 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %4 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %5!= call(<fn (*{LIST}, *mem.Allocator, *u8) void, (function '{LIST}.append')>, [%1, %0, %3])
  %6!= call(<fn (*{LIST}, *mem.Allocator, *u8) void, (function '{LIST}.append')>, [%1, %0, %4])
  %7 = alloc(*usize)
  %8!= store(%7, @.zero_usize)
  %9!= loop(void, {{
    %10 = struct_field_ptr_index_0(*[]*u8, %1)
    %11 = load([]*u8, %10)
    %12 = load(usize, %7)
    %20 = slice_len(%11)
    %21 = cmp_lt(%12, %20)
    %22!= cond_br(%21, {{
      %13 = slice_elem_val(%11, %12)
      %14!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %13])
      %15 = add(%12, @.one_usize)
      %16!= store(%7, %15)
      %17!= repeat(%9)
    }}, {{
      %18!= br(%9, @.void_value)
    }})
  }})
{stale}  %19!= ret_safe(@.void_value)
"""
        clean = self.check(body(''), functions=LIST_FUNCTIONS)
        self.assertEqual(clean['verdict'], 'accepted')
        self.assertEqual(clean['unproven'], [])
        stale = self.check(body('  %23 = load(u8, %3)\n'), functions=LIST_FUNCTIONS)
        self.assertEqual(stale['verdict'], 'rejected')
        self.assertEqual({v[0] for v in stale['violations']}, {'R1'})

    def test_first_collection_slot_store_does_not_poison_the_cell(self):
        checker = Checker({}, [], lambda _: '')
        state = State()
        state.kind['heap:l#1'] = 'heap'
        slot = Value(frozenset([Token('heap:l#1', (('elem', '?'),), (1, 1))]))
        field = Value(frozenset([Token('heap:p#1', (), (1, 1))]))
        element = Value(field.tokens, fields=(field,))
        checker.memory_store(state, slot, element, definite=True)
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

    def test_predicate_fact_is_scoped_to_its_frame(self):
        def helper(condition: str) -> list[str]:
            return [line for line in f"""
  %0 = arg(*u8)
  %1 = arg(*mem.Allocator)
  %2!= block(void, {{
    {condition} = load(bool, <*bool, &example.nested_flag>)
    %3!= cond_br({condition}, {{
      %4!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%1, %0])
      %5 = load(u8, %0)
      %6!= br(%2, @.void_value)
    }}, {{
      %7!= br(%2, @.void_value)
    }})
  }})
  %8!= ret_safe(@.void_value)
""".splitlines() if line]

        for condition in ('%90', '%91'):
            with self.subTest(condition=condition):
                functions = dict(ALLOCATOR)
                functions['example.helper'] = [Function('example.helper', helper(condition))]
                result = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %90 = load(bool, <*bool, &example.flag>)
  %2!= block(void, {
    %3!= cond_br(%90, {
      %4!= br(%2, @.void_value)
    }, {
      %5!= call(<fn (*u8, *mem.Allocator) void, (function 'example.helper')>, [%1, %0])
      %6!= br(%2, @.void_value)
    })
  })
  %7!= ret_safe(@.void_value)
""", functions=functions)
                self.assertEqual(result['verdict'], 'rejected')
                self.assertEqual({v[0] for v in result['violations']}, {'R1'})

    def test_definition_reuse_invalidates_its_fact(self):
        checker = Checker({}, [], lambda _: '')
        state = State(assumptions={'90': True}, checks={'90': ('91', True)}, success={'90': True})
        node = parse_body(['  %90 = load(bool, <*bool, &example.flag>)'])[0]
        checker.instruction(state, node, 'example.main', 1)
        self.assertNotIn('90', state.assumptions)
        self.assertNotIn('90', state.checks)
        self.assertNotIn('90', state.success)

    def test_swiss_get_reads_a_retained_key_after_it_is_freed(self):
        for freed, verdict in ((False, 'accepted'), (True, 'rejected')):
            with self.subTest(freed=freed):
                free = ("  %5!= call(<fn (*mem.Allocator, []u8) void, "
                        "(function 'mem.Allocator.free__func_3')>, [%0, %1])\n") if freed else ""
                result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %2 = call(<fn (*mem.Allocator, usize) []u8, (function 'mem.Allocator.alloc__func_4')>, [%0, @.one_usize])
  %3 = alloc(*{SWISS})
  %4!= call(<fn (*{SWISS}, mem.Allocator, []const u8, u32) void, (function '{SWISS}.put')>, [%3, %0, %1, @.zero_u32])
{free}  %6 = call(<fn (*const {SWISS}, []const u8) ?u32, (function '{SWISS}.get')>, [%3, %2])
  %7!= ret_safe(@.void_value)
""", functions=SWISS_FUNCTIONS)
                self.assertEqual(result['verdict'], verdict)
                if verdict == 'rejected':
                    self.assertEqual({v[0] for v in result['violations']}, {'R1'})

    def test_element_teardown_requires_a_proven_traversal(self):
        result = self.check(f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = alloc(*[1]*u8)
  %3 = ptr_elem_ptr(**u8, %2, @.zero_usize)
  %4!= store(%3, %1)
  %5 = alloc(*usize)
  %6!= store(%5, @.zero_usize)
  %7!= loop(void, {{
    %8 = load(usize, %5)
    %9 = cmp_lt(%8, <usize, 2>)
    %10!= cond_br(%9, {{
      %11 = ptr_elem_val(%2, @.zero_usize)
      %12!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %11])
      %13 = add(%8, @.one_usize)
      %14!= store(%5, %13)
      %15!= repeat(%7)
    }}, {{
      %16!= br(%7, @.void_value)
    }})
  }})
  %17!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(result['verdict'], 'rejected')
        self.assertEqual({v[0] for v in result['violations']}, {'R2'})

    def test_partial_copy_leaves_an_untouched_dangling_field(self):
        def body(copy: str) -> str:
            return f"""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %3 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %4 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %5 = alloc(*example.Pair)
  %6 = alloc(*example.Pair)
  %7 = aggregate_init(example.Pair, [%2, %1])
  %8!= store(%5, %7)
  %9 = aggregate_init(example.Pair, [%3, %4])
  %10!= store(%6, %9)
  %11!= call(<fn (*mem.Allocator, *u8) void, (function 'mem.Allocator.destroy__func_2')>, [%0, %1])
  %12 = ptr_cast([*]u8, %5)
  %13 = ptr_cast([*]const u8, %6)
{copy}  %14 = struct_field_ptr_index_1(**u8, %5)
  %15 = load(*u8, %14)
  %16 = load(u8, %15)
  %17!= ret_safe(@.void_value)
"""
        partial = self.check(body('  %18!= memcpy(%12, %13, <usize, 8>)\n'), functions=ALLOCATOR)
        self.assertEqual(partial['verdict'], 'rejected')
        self.assertEqual({v[0] for v in partial['violations']}, {'R1'})
        untouched = self.check(body(''), functions=ALLOCATOR)
        self.assertEqual(untouched['verdict'], 'rejected')
        self.assertEqual({v[0] for v in untouched['violations']}, {'R1'})
        whole = self.check(body('  %18!= memcpy(%12, %13)\n'), functions=ALLOCATOR)
        self.assertEqual(whole['verdict'], 'accepted')

    def test_unknown_index_write_leaves_an_unread_slot_unproven(self):
        unread = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = alloc(*[2]*u8)
  %3 = load(bool, <*bool, &example.flag>)
  %4 = int_from_bool(%3)
  %5 = ptr_elem_ptr(**u8, %2, %4)
  %6!= store(%5, %1)
  %7 = ptr_elem_ptr(**u8, %2, @.one_usize)
  %8 = load(*u8, %7)
  %9 = load(u8, %8)
  %10!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(unread['verdict'], 'unproven')
        self.assertIn('unknown-provenance', unread['unproven'])
        read = self.check("""
  %0 = alloc(*mem.Allocator)
  %1 = call(<fn (*mem.Allocator) *u8, (function 'mem.Allocator.create__func_1')>, [%0])
  %2 = alloc(*[2]*u8)
  %3 = ptr_elem_ptr(**u8, %2, @.zero_usize)
  %4!= store(%3, %1)
  %5 = ptr_elem_ptr(**u8, %2, @.zero_usize)
  %6 = load(*u8, %5)
  %7 = load(u8, %6)
  %8!= ret_safe(@.void_value)
""", functions=ALLOCATOR)
        self.assertEqual(read['verdict'], 'accepted')

    def test_join_intersects_facts_that_do_not_hold_on_every_input(self):
        checker = Checker({}, [], lambda _: '')
        checker.alternatives = 1
        first = State(checks={'4': ('7', True)})
        first.kind['heap:a#1'] = 'heap'
        second = State()
        second.kind['heap:b#1'] = 'heap'
        merged = checker.select([first, second], 'test:checks')
        self.assertEqual(len(merged), 1)
        self.assertNotIn('4', merged[0].checks)
        third = State(assumptions={'90': True})
        third.kind['heap:a#1'] = 'heap'
        fourth = State(assumptions={'90': False})
        fourth.kind['heap:b#1'] = 'heap'
        merged = checker.select([third, fourth], 'test:assumptions')
        self.assertEqual(len(merged), 1)
        self.assertNotIn('90', merged[0].assumptions)

    def test_join_laws_hold_up_to_normalization(self):
        def state(region: str, borrow: int) -> State:
            value = Value(frozenset([Token(region, (), (borrow, borrow))]))
            return State(env={'0': value}, kind={region: 'heap'}, extent={region: 'one'})
        first, second, third = state('heap:a#1', 1), state('heap:b#1', 2), state('heap:c#1', 3)
        self.assertEqual(state_signature(merge_states([first, second], 'l')),
                         state_signature(merge_states([second, first], 'l')))
        left = merge_states([merge_states([first, second], 'l'), third], 'r')
        right = merge_states([first, merge_states([second, third], 'l')], 'r')
        self.assertEqual(state_signature(left), state_signature(right))
        self.assertEqual(state_signature(merge_states([first, first], 'l')), state_signature(first))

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

    def test_saved_caller_environments_distinguish_configurations(self):
        from checker import Frame
        first = State(callers=[Frame(env={'0': Value(frozenset([Token('heap:a#1', (), (1, 1))]))})])
        second = State(callers=[Frame(env={'0': Value(frozenset([Token('heap:b#1', (), (2, 2))]))})])
        self.assertNotEqual(state_signature(first), state_signature(second))


if __name__ == '__main__':
    unittest.main()
