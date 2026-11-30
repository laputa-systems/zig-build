import unittest

from checker import Checker, CheckResult
from parser import Function, parse_body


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
    %3!= cond_br(@.bool_true, {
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


if __name__ == '__main__':
    unittest.main()
