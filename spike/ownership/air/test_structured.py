import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from structured import parse_export


HEADER = {'kind': 'header', 'schema': 'zig-ownership-export', 'version': 4,
          'compiler_build_id': 'a' * 64, 'inputs_sha256': 'b' * 64,
          'target': 'x86_64-linux', 'optimize': 'Debug', 'strip': False}
FOOTER = {'kind': 'complete', 'functions': 1}
NODE = {'index': 0, 'tag': 'ret', 'operands': [], 'arms': [], 'source': None, 'result_type': None, 'origin': None}
RET = dict(NODE, operands=[{'constant': None, 'type': 'void'}])
FUNCTION_ID = 'c' * 64
FUNC = {'kind': 'func', 'id': FUNCTION_ID, 'decl': 'root:main.zig::main', 'file': 'main.zig', 'body': [RET]}


class StructuredTests(unittest.TestCase):
    def parse(self, records):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'export.jsonl'
            data = b''
            for record in records:
                if record.get('kind') == 'complete' and 'sha256' not in record:
                    record = dict(record, sha256=hashlib.sha256(data).hexdigest())
                data += (json.dumps(record) + '\n').encode()
            path.write_bytes(data)
            return parse_export(path)

    def test_unidentified_instances_remain_unproven_without_affecting_other_roots(self):
        from checker import Checker

        missing = {'kind': 'unsupported_identity', 'decl': 'root:main.zig::@11',
                   'file': 'main.zig', 'source_digest': 'a' * 64}
        ordinary = dict(FUNC, body=[dict(NODE, tag='ret_safe', operands=[{'constant': None}])])
        caller = dict(FUNC, id='d' * 64, decl='root:main.zig::@22',
                      body=[dict(NODE, tag='call', operands=[{'unsupported': 'callee identity or body unavailable'}],
                                 result_type='void'), dict(NODE, index=1, operands=[{'constant': None}])])
        functions = self.parse([dict(HEADER, version=5), ordinary, caller, missing, missing,
                                dict(FOOTER, functions=4)])
        self.assertEqual(len(functions), 4)
        for identity in functions:
            result = Checker(functions, [], lambda _: '', False).check(identity)
            if identity == FUNCTION_ID:
                self.assertEqual(result['verdict'], 'accepted')
            elif identity == caller['id']:
                self.assertEqual(result['verdict'], 'unproven')
                self.assertIn('unresolved-callee', result['unproven'])
            else:
                self.assertEqual(result['verdict'], 'unproven')
                self.assertEqual(result['unproven'], ['unsupported:instance-identity'])
        with self.assertRaises(ValueError):
            self.parse([HEADER, missing, FOOTER])
        with self.assertRaises(ValueError):
            self.parse([dict(HEADER, version=5), dict(missing, id=FUNCTION_ID), FOOTER])

    def test_definition_binding_identifies_a_body_independently_of_its_offset(self):
        binding = {'qualified_name': 'root.Thing.value', 'signature': 'fn (u32) u32',
                   'declaration_sha256': 'e' * 64}
        header = dict(HEADER, version=7)
        for offset in (1, 40):
            fn = dict(FUNC, decl=f'root:main.zig::@{offset}', binding=binding)
            function = self.parse([header, fn, FOOTER])[FUNCTION_ID][0]
            self.assertEqual((function.binding.qualified_name, function.binding.signature,
                              function.binding.declaration_sha256), tuple(binding.values()))
        self.assertIsNone(self.parse([header, dict(FUNC, binding=None), FOOTER])[FUNCTION_ID][0].binding)
        for incomplete in (FUNC, dict(FUNC, binding={}), dict(FUNC, binding=dict(binding, declaration_sha256='x'))):
            with self.assertRaises(ValueError):
                self.parse([header, incomplete, FOOTER])
        with self.assertRaises(ValueError):
            self.parse([dict(HEADER, version=6), dict(FUNC, binding=binding), FOOTER])

    def test_tagged_union_store_and_projection_validate_numeric_tags_separately_from_field_indices(self):
        def read(version, node):
            args = dict(NODE, index=0, tag='arg', parameter_index=0, result_type='*Choice')
            return self.parse([dict(HEADER, version=version), dict(FUNC, binding=None, body=[args, node]), FOOTER])[FUNCTION_ID][0].body[1]

        store = dict(NODE, index=1, tag='set_union_tag', result_type='void',
                     operands=[{'ref': 0}, {'constant': 91, 'type': 'Tag'}], union_field={'index': 2, 'type': '[]const u8'})
        proj = dict(NODE, index=1, tag='agg_field_val', result_type='[]const u8',
                    operands=[{'ref': 0}, {'constant': 1, 'type': 'u32'}], union_member=17)
        self.assertEqual(read(17, store).union_field.index, 2)
        self.assertIsNone(read(17, dict(store, union_field=None, operands=[{'ref': 0}] * 2)).union_field)
        self.assertEqual(read(17, proj).union_member, 17)
        for bad in (dict(store, union_field={'index': True, 'type': 'void'}),
                    dict(store, union_field={'index': 2, 'type': ''}),
                    dict(store, operands=[{'ref': 0}] * 2), dict(store, result_type='u32'),
                    dict(store, operands=[]), dict(proj, union_member=True), dict(proj, operands=[])):
            with self.assertRaises(ValueError):
                read(17, bad)
        for node in (store, proj):
            with self.assertRaises(ValueError):
                read(16, node)

    def test_compare_exchange_validates_orders_operands_and_export_version(self):
        orders = {'success': 'acq_rel', 'failure': 'acquire'}
        cmp = dict(NODE, tag='cmpxchg_weak', operands=[{'constant': n} for n in (1, 2, 3)], result_type='?u32', atomic_order=orders)
        def read(version: int, node: dict):
            return self.parse([dict(HEADER, version=version), dict(FUNC, binding=None, body=[node]), FOOTER])[FUNCTION_ID][0].body[0]
        for tag in ('cmpxchg_weak', 'cmpxchg_strong'):
            node = read(15, dict(cmp, tag=tag))
            self.assertEqual((node.atomic_order.success, node.atomic_order.failure), ('acq_rel', 'acquire'))
            self.assertEqual([operand.value for operand in node.operands], [1, 2, 3])
        paired = read(15, dict(cmp, atomic_order={'success': 'release', 'failure': 'acquire'}))
        self.assertEqual((paired.atomic_order.success, paired.atomic_order.failure), ('release', 'acquire'))
        with self.assertRaises(ValueError):
            read(14, cmp)
        for bad in (dict(cmp, atomic_order={'success': 'acquire', 'failure': 'release'}),
                    dict(cmp, atomic_order={'success': 'acquire', 'failure': 'seq_cst'}),
                    dict(cmp, atomic_order={'success': 'unordered', 'failure': 'monotonic'}),
                    dict(cmp, operands=[]), dict(cmp, result_type='u32'), dict(cmp, tag='load')):
            with self.assertRaises(ValueError):
                read(15, bad)

    def test_stack_alignment_requires_a_power_of_two_on_a_stack_allocation(self):
        slot = dict(NODE, tag='alloc', result_type='*u64')
        def read(version: int, node: dict):
            return self.parse([dict(HEADER, version=version), dict(FUNC, binding=None, body=[node]), FOOTER])[FUNCTION_ID][0].body[0]

        self.assertIsNone(read(13, slot).alignment_bytes)
        self.assertEqual(read(14, dict(slot, alignment_bytes=32)).alignment_bytes, 32)
        for version, invalid in ((14, slot), (13, dict(slot, alignment_bytes=32)),
                                 (14, dict(NODE, alignment_bytes=8)), (14, dict(slot, result_type='usize', alignment_bytes=8))):
            with self.assertRaises(ValueError):
                read(version, invalid)
        for alignment in (0, 3, -2, True, 1 << 63):
            with self.assertRaises(ValueError):
                read(14, dict(slot, alignment_bytes=alignment))

    def test_vector_operations_validate_operator_and_operand_count(self):
        operand = {'constant': 0, 'type': 'u8'}
        reduce = dict(NODE, tag='reduce', operands=[operand], result_type='u8', vector_operation='Add')
        cmp = dict(NODE, tag='cmp_vector', operands=[operand, operand], result_type='@Vector(8, bool)', vector_operation='lt')
        def read(version, node):
            return self.parse([dict(HEADER, version=version), dict(FUNC, binding=None, body=[node]), FOOTER])

        for op in (cmp, reduce):
            self.assertEqual(read(13, op)[FUNCTION_ID][0].body[0].vector_operation, op['vector_operation'])
            for invalid in (dict(op, operands=[]), dict(op, vector_operation='unrecognized'), dict(op, vector_operation=None)):
                with self.assertRaises(ValueError):
                    read(13, invalid)
            with self.assertRaises(ValueError):
                read(12, op)

    def test_error_union_payload_field_count_is_versioned_and_bounded(self):
        slot = dict(NODE, tag='ret_ptr', result_type='*error{Skip}!Pair')
        setter = dict(NODE, index=1, tag='errunion_payload_ptr_set', result_type='*Pair',
                      operands=[{'ref': 0}], payload_fields=2)
        def read(version, node):
            return self.parse([dict(HEADER, version=version), dict(FUNC, binding=None, body=[slot, node]), FOOTER])

        for count in (None, 0, 2):
            fn = read(12, dict(setter, payload_fields=count))[FUNCTION_ID][0]
            self.assertEqual(fn.body[1].payload_fields, count)
        for invalid in (dict(setter, payload_fields=True), dict(setter, payload_fields=-1),
                        dict(setter, payload_fields=2**32), dict(setter, operands=[], payload_fields=None),
                        dict(setter, result_type='Pair'), dict(setter, tag='load')):
            with self.assertRaises(ValueError):
                read(12, invalid)
        with self.assertRaises(ValueError):
            read(11, setter)

    def test_runtime_parameters_skip_elided_arguments(self):
        from checker import Checker, State

        arg = dict(NODE, tag='arg', result_type='u8', parameter_index=2)
        ret = dict(NODE, index=1, tag='ret_safe', operands=[{'ref': 0}], result_type='noreturn')
        callee = dict(FUNC, binding=None, body=[arg, ret])
        call = dict(NODE, tag='call', result_type='u8', operands=[
            {'function': FUNCTION_ID}, {'constant': 11, 'type': 'u8'},
            {'aggregate': [], 'type': 'Empty'}, {'constant': 31, 'type': 'u8'}])
        caller = dict(FUNC, binding=None, id='d' * 64, body=[call, ret])
        for version, position, expected in ((10, None, None), (11, 2, 31), (11, 3, None)):
            argument = dict(arg)
            if position is None:
                del argument['parameter_index']
            else:
                argument['parameter_index'] = position
            fs = self.parse([dict(HEADER, version=version), dict(callee, body=[argument, ret]), caller,
                             dict(FOOTER, functions=2)])
            checker = Checker(fs, [], lambda _: '')
            checker.active = [caller['id']]
            normal, errors = checker.function(fs[caller['id']][0], State(), [], caller['id'])
            self.assertEqual([value.constant for _, value in normal], [expected])
            self.assertFalse(errors)
            self.assertEqual('call-argument-position' in checker.unproven, expected is None)
        for invalid in (None, True, -1, 2**32):
            with self.assertRaises(ValueError):
                self.parse([dict(HEADER, version=11), dict(callee, body=[dict(arg, parameter_index=invalid), ret]), FOOTER])
        with self.assertRaises(ValueError):
            self.parse([dict(HEADER, version=11), dict(callee, body=[arg, dict(arg, index=1)]), FOOTER])

    def test_only_representable_constants_survive_integer_bitcasts(self):
        from checker import Checker, State, Value

        def cast(bits, signed, value):
            operand = {'ref': 0}
            source = dict(NODE, tag='arg', result_type='i16')
            node = dict(NODE, index=1, tag='bit_cast_safe', operands=[operand], result_type='root.Code',
                        integer_cast={'bits': bits, 'signed': signed})
            function = self.parse([dict(HEADER, version=8), dict(FUNC, binding=None, body=[source, node]),
                                   FOOTER])[FUNCTION_ID][0]
            state = State(env={'0': value})
            checker = Checker({}, [], lambda _: '')
            checker.instruction(state, function.body[1], 'root', 1)
            return state.env['1'].constant

        for bits, signed, values in ((3, True, (-5, -4, 3, 4)), (3, False, (-1, 0, 7, 8)),
                                     (0, False, (-1, 0, 0, 1))):
            low, minimum, maximum, high = values
            for argument, expected in ((low, None), (minimum, minimum), (maximum, maximum), (high, None)):
                self.assertEqual(cast(bits, signed, Value(constant=argument)), expected)
        for value in (Value(constant=True), Value(constant=1, poison=True), Value(constant=1, initialization='partial')):
            self.assertIsNone(cast(8, False, value))
        for bits, signed in ((True, False), (-1, False), (65536, False), (1, 1)):
            with self.assertRaises(ValueError):
                cast(bits, signed, Value())

    def test_switch_labels_select_only_proven_integer_arms(self):
        from checker import Checker, State, Value
        from parser import Operand

        checker = Checker({}, [], lambda _: '')
        predicate = Operand('ref', 'arg')
        def switch(labels, arms=3, version=8):
            node = dict(NODE, tag='switch_br', operands=[{'constant': 0, 'type': 'i16'}],
                        arms=[[] for _ in range(arms)])
            if version >= 8:
                node['switch_cases'] = labels
            records = [dict(HEADER, version=version), dict(FUNC, binding=None, body=[node]), FOOTER]
            return self.parse(records)[FUNCTION_ID][0].body[0]

        def selected(branch, value):
            state = State(env={'arg': value})
            return [index for index, _ in checker.branch_states(state, branch, predicate, 'probe')]

        labels = [[-3, 3, [6, 9]], [42]]
        branch = switch(labels)
        for number, index in ((-3, 0), (3, 0), (5, 2), (6, 0), (9, 0), (10, 2), (42, 1)):
            self.assertEqual(selected(branch, Value(constant=number)), [index])
        for unknown in (Value(), Value(constant=True), Value(constant=6, poison=True),
                        Value(constant=42, initialization='partial')):
            self.assertEqual(selected(branch, unknown), [0, 1, 2])
        for opaque in (switch(None), switch([[1, None], [42]]), switch([[1, [2, None]], [42]]),
                       switch(None, version=7)):
            self.assertEqual(selected(opaque, Value(constant=42)), [0, 1, 2])
        self.assertEqual(selected(switch(labels, arms=2), Value(constant=11)), [0, 1])
        for malformed in ([], [[True], [42]], [[], [42]], [[1, [5, 2]], [42]], [[1, [2]], [42]]):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                switch(malformed)

    def test_field_origin_requires_the_exported_projection_index(self):
        origin = {'container': 'e' * 64, 'index': 1}
        arg = dict(NODE, tag='arg', result_type='*Header')
        project = dict(NODE, index=1, tag='field_parent_ptr', result_type='*Packet',
                       operands=[{'ref': 0}, {'constant': 1, 'type': 'u32'}], field_origin=origin)
        def records(node, version=10):
            return [dict(HEADER, version=version), dict(FUNC, binding=None, body=[arg, node]), FOOTER]
        functions = self.parse(records(project))
        self.assertEqual(functions[FUNCTION_ID][0].body[1].field_origin.container, origin['container'])
        for change in ({'field_origin': dict(origin, index=0)}, {'field_origin': dict(origin, index=True)},
                       {'field_origin': dict(origin, container='invalid')}, {'result_type': 'u32'},
                       {'operands': [{'ref': 0}]}, {'tag': 'ptr_cast'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.parse(records(dict(project, **change)))
        with self.assertRaises(ValueError):
            self.parse(records(project, version=9))

    def test_function_table_requires_complete_target_bodies(self):
        pointer = '*const fn () void'
        field = {'function': 'd' * 64, 'type': pointer}
        table = {'function_table': [field], 'type': '*const root.Actions'}
        callback = dict(FUNC, id=field['function'], binding=None)
        def parse(operand, version, callbacks):
            root = dict(FUNC, binding=None, body=[dict(NODE, operands=[operand])])
            return self.parse([dict(HEADER, version=version), root, *callbacks,
                               dict(FOOTER, functions=1 + len(callbacks))])
        functions = parse(table, 9, [callback])
        value = functions[FUNCTION_ID][0].body[0].operands[0].value
        self.assertEqual((value.pointer_type, value.fields[0].target, value.fields[0].pointer_type),
                         (table['type'], callback['id'], pointer))
        binding = {'qualified_name': 'root.callback', 'signature': 'noinline fn () void',
                   'declaration_sha256': 'e' * 64}
        parse(table, 9, [dict(callback, binding=binding)])
        with self.assertRaisesRegex(ValueError, 'signature disagrees'):
            parse(table, 9, [dict(callback, binding=dict(binding, signature='fn (u32) void'))])
        with self.assertRaisesRegex(ValueError, 'unresolved function'):
            parse(table, 9, [])
        named = dict(table, declaration='root:actions.zig::@8')
        nested = {'aggregate': [named], 'type': 'root.Provider'}
        value = parse(nested, 16, [callback])[FUNCTION_ID][0].body[0].operands[0].value[0].value
        self.assertEqual(value.declaration, named['declaration'])
        with self.assertRaisesRegex(ValueError, 'unresolved function'):
            parse(nested, 16, [])
        with self.assertRaisesRegex(ValueError, 'signature disagrees'):
            parse(nested, 16, [dict(callback, binding=dict(binding, signature='fn (u32) void'))])
        for operand in (named, nested):
            with self.assertRaises(ValueError):
                parse(operand, 15, [callback])
        for operand, version in ((table, 8), (dict(table, function_table=[]), 9),
                                 (dict(table, function_table=[{'function': callback['id']}]), 9),
                                 (dict(table, type='u8'), 9),
                                 (dict(table, function_table=[dict(field, type='*const u8')]), 9),
                                 (dict(table, function_table=[dict(field, function='bad')]), 9)):
            with self.subTest(operand=operand, version=version), self.assertRaises(ValueError):
                parse(operand, version, [callback])

    def test_external_callee_identifies_its_symbol_signature_and_declaration(self):
        external = {'symbol': 'acquire', 'library': 'handles', 'signature': 'fn () callconv(.c) void',
                    'declaration_sha256': 'e' * 64}
        call = dict(NODE, tag='call', operands=[{'external': external}], result_type='void')
        records = [dict(HEADER, version=6), dict(FUNC, body=[call]), FOOTER]
        fn = self.parse(records)[FUNCTION_ID][0]
        operand = fn.body[0].operands[0]
        self.assertEqual(operand.kind, 'external')
        self.assertEqual((operand.value.symbol, operand.value.library, operand.value.signature,
                          operand.value.declaration_sha256), tuple(external.values()))
        with self.assertRaises(ValueError):
            self.parse([dict(HEADER, version=5), *records[1:]])
        with self.assertRaises(ValueError):
            self.parse([records[0], dict(FUNC, body=[dict(call, tag='ret')]), FOOTER])

    def test_typed_nodes_and_nested_references(self):
        node = {'index': 3, 'tag': 'call', 'operands': [
            {'function': FUNCTION_ID}, {'ref': 0}, {'type': '*u8'},
            {'constant': 42, 'type': 'usize'}, {'constant': None},
            {'unsupported': 'not implemented'}], 'arms': [[RET]],
            'source': {'file': 'main.zig', 'line': 2, 'column': 7,
                       'context': {'inline_calls': [{'file': 'other.zig', 'line': 1, 'column': 2}], 'cleanup': True}},
            'result_type': 'error{Fail}!void', 'origin': None}
        fn = dict(FUNC, body=[node], source_digest='a' * 64)
        result = self.parse([HEADER, fn, FOOTER])[FUNCTION_ID][0]
        self.assertEqual((result.name, result.declaration, result.source_file, result.source_digest),
                         (FUNCTION_ID, 'root:main.zig::main', 'main.zig', 'a' * 64))
        call = result.body[0]
        self.assertEqual([(op.kind, op.value, op.type_name) for op in call.operands], [
            ('function', FUNCTION_ID, None), ('ref', '0', None), ('type', '*u8', None),
            ('constant', 42, 'usize'), ('constant', None, None), ('unsupported', 'not implemented', None)])
        self.assertEqual((call.source.file, call.source.line, call.source.column, call.source.cleanup),
                         ('main.zig', 2, 7, True))
        (site,) = call.source.inline_calls
        self.assertEqual((site.file, site.line, site.column), ('other.zig', 1, 2))
        self.assertEqual(call.result_type, 'error{Fail}!void')
        self.assertEqual(call.arms[0][0].number, '0')
        self.assertEqual(result.lines, [])

    def test_lifetime_markers_require_version_19_and_one_storage_reference(self):
        storage = dict(NODE, tag='alloc', result_type='*u8', alignment_bytes=1)
        def read(version: int, instruction: dict):
            function = dict(FUNC, binding=None, body=[storage, instruction, dict(RET, index=2)])
            return self.parse([dict(HEADER, version=version), function, FOOTER])

        for tag, result in [('borrow', '*u8'), ('lifetime_end', 'void')]:
            marker = dict(NODE, index=1, tag=tag, result_type=result, operands=[{'ref': 0}])
            self.assertEqual(read(19, marker)[FUNCTION_ID][0].body[1].tag, tag)
            for version, invalid in [(18, marker), (19, dict(marker, result_type='usize')),
                                     (19, dict(marker, operands=[{'constant': 0, 'type': 'u8'}]))]:
                with self.subTest(version=version, tag=tag), self.assertRaisesRegex(ValueError, f'invalid {tag} fact'):
                    read(version, invalid)

    def test_version_18_constant_values_are_typed_and_strict(self):
        integer = {'pointer': {'base': {'integer': True}, 'offset': 4096}, 'type': '[*]const u8'}
        bytes_ = {'bytes': 4, 'type': '[3:0]u8'}
        valid = [
            {'optional': {'constant': 7, 'type': 'u8'}, 'type': '?u8'},
            {'optional': {'unsupported': 'aggregate expansion limit'}, 'type': '?[4096]u8'},
            {'float': '3f800000', 'type': 'f32'},
            {'float': '0' * 20, 'type': 'c_longdouble'},
            {'integer': str(1 << 64), 'type': 'u128'},
            {'integer': str(-(1 << 63) - 1), 'type': 'i128'},
            {'integer': '9' * 5000, 'type': 'u65535'},
            bytes_,
            {'union': {'tag': {'constant': 1, 'type': 'Tag'}, 'payload': {'constant': 2, 'type': 'u8'}}, 'type': 'Choice'},
            {'union': {'tag': None, 'payload': {'bytes': 8, 'type': '[8]u8'}}, 'type': 'Raw'},
            {'bitpack': {'constant': 5, 'type': 'u8'}, 'type': 'Flags'},
            integer,
            {'pointer': {'base': {'declaration': 'root:main.zig::@12'}, 'offset': 8}, 'type': '*const u32'},
            {'pointer': {'base': {'anonymous': bytes_}, 'offset': 0}, 'type': '*const [3:0]u8'},
            {'pointer': {'base': {'comptime_field': {'constant': 1, 'type': 'u8'}}, 'offset': 0}, 'type': '*const u8'},
            {'pointer': {'base': {'field': {'base': integer, 'index': 2}}, 'offset': 0}, 'type': '*const u8'},
            {'pointer': {'base': {'element': {'base': integer, 'index': 3}}, 'offset': 0}, 'type': '[*]const u8'},
            {'pointer': {'base': {'error_union_payload': integer}, 'offset': 0}, 'type': '*const u8'},
            {'pointer': {'base': {'optional_payload': integer}, 'offset': 0}, 'type': '*const u8'},
            {'slice': {'pointer': integer, 'length': {'constant': 3, 'type': 'usize'}}, 'type': '[:0]const u8'},
            {'aggregate': [{'optional': {'float': '0000', 'type': 'f16'}, 'type': '?f16'}], 'type': '[1]?f16'},
        ]
        node = dict(NODE, operands=valid)
        operands = self.parse([dict(HEADER, version=18), dict(FUNC, binding=None, body=[node]), FOOTER])[FUNCTION_ID][0].body[0].operands
        self.assertEqual([operand.kind for operand in operands],
                         ['optional', 'optional', 'float', 'float', 'integer', 'integer', 'integer', 'bytes', 'union',
                          'union', 'bitpack', 'pointer', 'pointer', 'pointer', 'pointer', 'pointer', 'pointer', 'pointer',
                          'pointer', 'slice', 'aggregate'])
        self.assertEqual(operands[6].value, '9' * 5000)
        self.assertEqual(operands[12].value.target, 'root:main.zig::@12')
        self.assertEqual((operands[15].value.base, operands[15].value.index, operands[15].value.target.kind), ('field', 2, 'pointer'))
        self.assertEqual(len(operands[9].value), 1)
        for operand in valid:
            with self.subTest(operand=operand), self.assertRaises(ValueError):
                self.parse([dict(HEADER, version=17), dict(FUNC, binding=None, body=[dict(NODE, operands=[operand])]), FOOTER])
        invalid = [
            {'optional': {'constant': 7, 'type': 'u16'}, 'type': '?u8'},
            {'optional': {'constant': 7, 'type': 'u8'}, 'type': 'u8'},
            {'optional': {'ref': 0}, 'type': '?u8'},
            {'optional': {'constant': 7, 'type': 'u8'}},
            {'optional': {'constant': 7, 'type': 'u8'}, 'type': '?u8', 'payload': 1},
            {'float': '3F800000', 'type': 'f32'},
            {'float': '3f8000', 'type': 'f32'},
            {'float': 1.0, 'type': 'f32'},
            {'integer': '18446744073709551615', 'type': 'u128'},
            {'integer': '-9223372036854775808', 'type': 'i128'},
            {'integer': '012', 'type': 'u128'},
            {'integer': 1 << 70, 'type': 'u128'},
            {'bytes': -1, 'type': '[0]u8'},
            {'bytes': 1 << 64, 'type': '[0]u8'},
            {'bytes': True, 'type': '[1]u8'},
            {'union': {'payload': {'constant': 2, 'type': 'u8'}}, 'type': 'Choice'},
            {'union': {'tag': None, 'payload': {'constant': 2, 'type': 'u8'}, 'extra': 1}, 'type': 'Choice'},
            {'bitpack': {'aggregate': [], 'type': 'struct {}'}, 'type': 'Flags'},
            {'pointer': {'base': {'integer': True}, 'offset': 0}, 'type': 'u64'},
            {'pointer': {'base': {'integer': 1}, 'offset': 0}, 'type': '*u8'},
            {'pointer': {'base': {'integer': True}, 'offset': 1 << 64}, 'type': '*u8'},
            {'pointer': {'base': {'integer': True}, 'offset': 0, 'align': 1}, 'type': '*u8'},
            {'pointer': {'base': {}, 'offset': 0}, 'type': '*u8'},
            {'pointer': {'base': {'integer': True, 'anonymous': bytes_}, 'offset': 0}, 'type': '*u8'},
            {'pointer': {'base': {'heap': True}, 'offset': 0}, 'type': '*u8'},
            {'pointer': {'base': {'declaration': 'root:main.zig::main'}, 'offset': 0}, 'type': '*u8'},
            {'pointer': {'base': {'field': {'base': {'constant': 0, 'type': 'usize'}, 'index': 0}}, 'offset': 0}, 'type': '*u8'},
            {'pointer': {'base': {'element': {'base': integer}}, 'offset': 0}, 'type': '*u8'},
            {'pointer': {'base': {'optional_payload': bytes_}, 'offset': 0}, 'type': '*u8'},
            {'slice': {'pointer': integer, 'length': {'constant': 3, 'type': 'usize'}}, 'type': '*const [3]u8'},
            {'slice': {'pointer': bytes_, 'length': {'constant': 3, 'type': 'usize'}}, 'type': '[]const u8'},
            {'slice': {'pointer': integer, 'length': {'float': '0000', 'type': 'f16'}}, 'type': '[]const u8'},
            {'slice': {'pointer': integer}, 'type': '[]const u8'},
        ]
        for operand in invalid:
            with self.subTest(operand=operand), self.assertRaises(ValueError):
                self.parse([dict(HEADER, version=18), dict(FUNC, binding=None, body=[dict(NODE, operands=[operand])]), FOOTER])

    def test_version_18_records_loop_switch_dispatch_and_optimized_vector_operators(self):
        def read(version, node):
            return self.parse([dict(HEADER, version=version), dict(FUNC, binding=None, body=[node]), FOOTER])[FUNCTION_ID][0].body[0]

        dispatch = dict(NODE, index=1, tag='switch_dispatch', operands=[{'ref': 0}, {'constant': 1, 'type': 'u8'}])
        loop = dict(NODE, tag='loop_switch_br', operands=[{'constant': 0, 'type': 'u8'}], arms=[[dispatch], [dict(RET, index=2)]],
                    switch_cases=[[0]])
        reduce = dict(NODE, tag='reduce_optimized', operands=[{'constant': 0, 'type': 'f32'}], vector_operation='Add')
        compare = dict(NODE, tag='cmp_vector_optimized', operands=[{'constant': 0, 'type': 'f32'}] * 2, vector_operation='lt')
        parsed = read(18, loop)
        self.assertEqual((parsed.switch_cases, parsed.arms[0][0].tag), ((((0, 0),),), 'switch_dispatch'))
        self.assertEqual((read(18, reduce).vector_operation, read(18, compare).vector_operation), ('Add', 'lt'))
        invalid = [(17, loop), (17, reduce), (17, compare), (18, dict(loop, switch_cases=[[0], [1], [2]])),
                   (18, {k: v for k, v in loop.items() if k != 'switch_cases'}),
                   (18, dict(loop, operands=[])), (18, dict(reduce, vector_operation='lt')),
                   (18, dict(compare, vector_operation='Add')), (18, dict(compare, operands=[])),
                   (18, dict(loop, arms=[[dict(dispatch, operands=[{'constant': 1, 'type': 'u8'}])], [dict(RET, index=2)]]))]
        for version, node in invalid:
            with self.subTest(version=version, node=node), self.assertRaises(ValueError):
                read(version, node)

    def test_void_union_variant_retains_its_typed_tag(self):
        tag = {'constant': 0, 'type': 'Tag(ResetMode)'}
        variant = {'void_variant': tag, 'type': 'ResetMode'}
        node = dict(NODE, operands=[variant])
        parsed = self.parse([HEADER, dict(FUNC, body=[node]), FOOTER])[FUNCTION_ID][0].body[0]
        self.assertEqual(parsed.operands[0].value[0].type_name, tag['type'])
        for invalid in ({'ref': 0}, {'constant': True, 'type': 'bool'}):
            node = dict(NODE, operands=[dict(variant, void_variant=invalid)])
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.parse([HEADER, dict(FUNC, body=[node]), FOOTER])

    def test_byte_slice_requires_const_bytes_and_bounded_length(self):
        literals = [{'byte_slice': 8, 'type': '[]const u8'}, {'byte_slice': 0, 'type': '[]const u8'}]
        node = dict(NODE, operands=literals)
        operands = self.parse([HEADER, dict(FUNC, body=[node]), FOOTER])[FUNCTION_ID][0].body[0].operands
        self.assertEqual([(operand.kind, operand.value) for operand in operands], [('byte_slice', 8), ('byte_slice', 0)])
        for bad in ({'byte_slice': -1, 'type': '[]const u8'},
                    {'byte_slice': 1 << 64, 'type': '[]const u8'},
                    {'byte_slice': True, 'type': '[]const u8'},
                    {'byte_slice': 8, 'type': '[]u8'},
                    {'byte_slice': 8, 'type': '[*]const u8'},
                    {'byte_slice': 8, 'type': '[]const u8', 'offset': 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.parse([HEADER, dict(FUNC, body=[dict(NODE, operands=[bad])]), FOOTER])

    def test_empty_mutable_slice_literal_requires_exact_marker_and_type(self):
        literal = {'empty_mutable_slice': True, 'type': '[]u8'}
        wide = {'empty_mutable_slice': True, 'type': '[]u32'}
        node = dict(NODE, operands=[literal, {'aggregate': [literal, wide], 'type': 'struct { []u8, []u32 }'}])
        operands = self.parse([HEADER, dict(FUNC, body=[node]), FOOTER])[FUNCTION_ID][0].body[0].operands
        self.assertEqual((operands[0].kind, operands[0].value, operands[0].type_name), ('empty_mutable_slice', None, '[]u8'))
        self.assertEqual(operands[1].value[0], operands[0])
        self.assertEqual((operands[1].value[1].kind, operands[1].value[1].type_name), ('empty_mutable_slice', '[]u32'))
        for bad in ({'empty_mutable_slice': False, 'type': '[]u8'},
                    {'empty_mutable_slice': 0, 'type': '[]u8'},
                    {'empty_mutable_slice': True, 'type': '[]const u8'},
                    {'empty_mutable_slice': True, 'type': '[]align(4) u8'},
                    {'empty_mutable_slice': True, 'type': '[]'},
                    {'empty_mutable_slice': True, 'type': '[]u8', 'offset': 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.parse([HEADER, dict(FUNC, body=[dict(NODE, operands=[bad])]), FOOTER])

    def test_typed_error_and_error_union_literals(self):
        literals = [
            {'error': 'Shared', 'type': 'error{Shared}'},
            {'error_union': {'error': 'Shared'}, 'type': 'error{Shared}!void'},
            {'error_union': {'payload': {'constant': 7, 'type': 'u8'}}, 'type': 'error{Shared}!u8'},
        ]
        fn = dict(FUNC, body=[dict(NODE, operands=literals)])
        operands = self.parse([HEADER, fn, FOOTER])[FUNCTION_ID][0].body[0].operands
        self.assertEqual([item.kind for item in operands], ['error', 'error_union_error', 'error_union_payload'])
        self.assertEqual(operands[2].value[0].value, 7)
        for bad in (
            {'error': '', 'type': 'error{Shared}'},
            {'error': 'Shared', 'type': 'u8'},
            {'error_union': {'error': ''}, 'type': 'error{Shared}!void'},
            {'error_union': {'error': 'Shared', 'payload': {'constant': 7, 'type': 'u8'}}, 'type': 'error{Shared}!u8'},
            {'error_union': {'payload': {'constant': 7, 'type': 'u16'}}, 'type': 'error{Shared}!u8'},
            {'error_union': {'payload': {'ref': 0}}, 'type': 'error{Shared}!u8'},
            {'error_union': {'error': 'Shared'}, 'type': 'u8'},
            {'error_union': {'error': 'Shared'}, 'type': 'u8!void'},
            {'error_union': {'payload': {'constant': 7, 'type': 'u8'}}, 'type': 'u8!u8'},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.parse([HEADER, dict(FUNC, body=[dict(NODE, operands=[bad])]), FOOTER])

    def test_inline_inferred_error_union_preserves_its_payload(self):
        operand = {'error_union': {'payload': {'constant': 7, 'type': 'u32'}},
                   'type': 'adhoc_inferred_error_set!u32'}
        fn = dict(FUNC, body=[dict(NODE, operands=[operand])])
        value, = self.parse([HEADER, fn, FOOTER])[FUNCTION_ID][0].body[0].operands
        self.assertEqual((value.kind, value.value[0].value, value.type_name),
                         ('error_union_payload', 7, operand['type']))

    def test_error_variant_can_have_a_fallible_function_pointer_payload(self):
        operand = {'error_union': {'error': 'NoHandler'}, 'type': 'anyerror!*const fn () anyerror!void'}
        fn = dict(FUNC, body=[dict(NODE, operands=[operand])])
        value, = self.parse([HEADER, fn, FOOTER])[FUNCTION_ID][0].body[0].operands
        self.assertEqual((value.kind, value.value, value.type_name),
                         ('error_union_error', 'NoHandler', operand['type']))
        bad = dict(operand, type='u8!*const fn () anyerror!void')
        with self.assertRaisesRegex(ValueError, 'error set type'):
            self.parse([HEADER, dict(FUNC, body=[dict(NODE, operands=[bad])]), FOOTER])

    def test_typed_aggregate_and_undefined(self):
        operand = {'aggregate': [{'constant': 7, 'type': 'u8'},
                                 {'aggregate': [{'undefined': True, 'type': '*u8'},
                                                {'static_address': 'std:heap/PageAllocator.zig::@15',
                                                 'type': '*const VTable'}], 'type': 'Inner'}],
                   'type': 'Outer'}
        fn = dict(FUNC, body=[dict(NODE, operands=[operand])])
        parsed = self.parse([HEADER, fn, FOOTER])[FUNCTION_ID][0].body[0].operands[0]
        self.assertEqual(parsed.kind, 'aggregate')
        self.assertEqual(parsed.type_name, 'Outer')
        self.assertEqual(parsed.value[0].value, 7)
        self.assertEqual(parsed.value[1].value[0].kind, 'undefined')
        self.assertEqual(parsed.value[1].value[0].type_name, '*u8')
        self.assertEqual(parsed.value[1].value[1].value, 'std:heap/PageAllocator.zig::@15')
        for bad in ({'aggregate': [{'ref': 99}], 'type': 'Outer'},
                    {'aggregate': [{'function': FUNCTION_ID}], 'type': 'Outer'},
                    {'aggregate': [{'constant': 1}], 'type': 'Outer'},
                    {'aggregate': [], 'type': ''},
                    {'aggregate': [], 'type': 'Outer', 'ref': 0},
                    {'undefined': False, 'type': 'u8'}, {'undefined': True},
                    {'static_address': 'std:heap/../main.zig::@15', 'type': '*const VTable'},
                    {'static_address': 'std:heap/PageAllocator.zig::vtable', 'type': '*const VTable'},
                    {'static_address': 'std:heap/PageAllocator.zig::@15', 'type': 'u8'},
                    {'static_address': 'std:heap/PageAllocator.zig::@15'}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.parse([HEADER, dict(FUNC, body=[dict(NODE, operands=[bad])]), FOOTER])

    def test_dependency_declaration_with_byte_offset(self):
        fn = dict(FUNC, decl='dep/outer/inner:main.zig::@377')
        self.assertEqual(self.parse([HEADER, fn, FOOTER])[FUNCTION_ID][0].declaration, fn['decl'])

    def test_invalid_streams(self):
        invalid = [
            [], [HEADER], [HEADER, FOOTER],
            [dict(HEADER, version=1), FUNC, FOOTER],
            [dict(HEADER, version=2), FUNC, FOOTER],
            [dict(HEADER, version=3), FUNC, FOOTER],
            [dict(HEADER, version=20), FUNC, FOOTER],
            [{k: v for k, v in HEADER.items() if k != 'compiler_build_id'}, FUNC, FOOTER],
            [dict(HEADER, inputs_sha256='not a hash'), FUNC, FOOTER],
            [dict(HEADER, strip=0), FUNC, FOOTER],
            [dict(HEADER, contracts_sha256='c' * 64), FUNC, FOOTER],
            [HEADER, FUNC, dict(FOOTER, functions=2)],
            [HEADER, FUNC, dict(FOOTER, sha256='invalid digest')],
            [HEADER, FUNC, FUNC, dict(FOOTER, functions=2)],
            [HEADER, dict(FUNC, fqn='unstable.__func_42'), FOOTER],
            [HEADER, dict(FUNC, id='pkg.main.__func_42'), FOOTER],
            [HEADER, dict(FUNC, id=41), FOOTER],
            [HEADER, dict(FUNC, decl='pkg.main.__func_42'), FOOTER],
            [HEADER, dict(FUNC, decl='root:main.zig::call__func_42'), FOOTER],
            [HEADER, dict(FUNC, decl='root:other.zig::main'), FOOTER],
            [HEADER, dict(FUNC, decl='root:main.zig::@0377'), FOOTER],
            [HEADER, dict(FUNC, source_digest='invalid'), FOOTER],
            [HEADER, FUNC, dict(FOOTER, fqn='unstable')],
            [HEADER, dict(FUNC, body=[dict(NODE, raw_intern_index=41)]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, source=dict(file='x', line=1, column=1, frame_index=12))]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, source=dict(file='x', line=1, column=1,
                                                           context={'cleanup': 1}))]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, source=dict(file='x', line=1, column=1,
                                                           context={'inline_calls': [None]}))]), FOOTER],
            [HEADER, FUNC, FOOTER, FUNC],
            [HEADER, dict(FUNC, body=[]), FOOTER],
            [HEADER, dict(FUNC, body=[NODE, NODE]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, operands=[{'ref': 99}])]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, operands=[{'function': 'd' * 64}])]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, index=True)]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, tag='br')]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, tag='try', operands=[{'constant': 0}])]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, tag='call')]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, operands=[{'ref': 0, 'function': FUNCTION_ID}])]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, source={'file': 'x', 'line': 0, 'column': 1})]), FOOTER],
            [HEADER, dict(FUNC, body=[dict(NODE, source={'file': 'x', 'line': 4, 'column': 1,
                                                        'end_line': 3, 'end_column': 1})]), FOOTER],
        ]
        for records in invalid:
            with self.subTest(records=records), self.assertRaises(ValueError):
                self.parse(records)

    def test_trace_origin_requires_known_bookkeeping_tag(self):
        trace = dict(NODE, tag='alloc', origin='error_trace_bookkeeping')
        function = dict(FUNC, body=[trace])
        parsed = self.parse([HEADER, function, FOOTER])[FUNCTION_ID][0]
        self.assertEqual(parsed.body[0].origin, 'error_trace_bookkeeping')
        for origin, tag in (('invented', 'alloc'), ('error_trace_bookkeeping', 'call')):
            with self.subTest(origin=origin, tag=tag), self.assertRaises(ValueError):
                self.parse([HEADER, dict(FUNC, body=[dict(NODE, origin=origin, tag=tag)]), FOOTER])

    def test_completion_footer_requires_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'export.jsonl'
            path.write_text(''.join(json.dumps(record) + '\n' for record in (HEADER, FUNC, FOOTER)))
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                parse_export(path)

    def test_invalid_json_and_truncated_line(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'export.jsonl'
            path.write_text(json.dumps(HEADER) + '\n{"kind":')
            with self.assertRaises(ValueError):
                parse_export(path)


if __name__ == '__main__':
    unittest.main()
