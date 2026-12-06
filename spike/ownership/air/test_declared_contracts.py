import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from checker import CONTRACT_EFFECTS, INTERFACE_EFFECTS as CHECKER_INTERFACE_EFFECTS, Checker, CorpusCapability, State, Token, Value, structured_contract
from contracts import DEBUG_ALLOCATOR_RECEIVER, contract_set_digest
from declared_contracts import (CONTRACT_DIRECTORY, DECLARED, EFFECTS, INTERFACE_EFFECTS, CallSite, InvalidContract, contract_files,
                                load_contracts, load_span_anchors, runtime_signature_parameters, signature_result)
from parser import DefinitionBinding, Function, Instruction, Operand, SourceLocation
from test_container_bindings import identity_changes


TARGET = 'x86_64-linux.5.10...7.2-musl'
TABLE = 'swiss.map.Custom(hash_map.StringContext,[]const u8,u32)'
NAMES = 'array_list.Aligned([]const u8,null)'
ALLOCATOR = '25099a1aaed1fe80b811e1eaedf8c3e2059a3fe7b6c29db868a68da3085b7997'
ARENA = '5058be0a88a7a4d66513c5b07e005fd5fed98efb2fbfa36b4a5181e96817ddbb'
DEBUG_ALLOCATOR = '1027468a57f27fe15aa3b8ab254d66fc5d5e29af72ba7779a74906ac4c47220f'
DEBUG = '98e84c2194011077e8b8156cb3b2cb7b310a08dd34f396ee3654c102796e8f59'
LANG = '80b809ddaf742757bed5913b82094b5f79569acff886cdfcdabc526fe085dde1'
ARRAY_LIST = '28680fc88fffc34d890244196532193b7e66f909ed05e4d9f02d889ad60c29ef'
SWISS = '49f007fdea945f586362e2b6b41523eb24cac11b28c7380890429cdd25cfb4c0'
SQLITE = 'f4a6e57a3719244a790aa44578d643fe09c3f7ec842740b54631ae959dc61203'
WRITER = 'fe75bdcdb4d8384e03c9e5817da65c033c1c6f6d37c50a9f21667e24e0dca80d'
INTERN_CALLER = ('dep/stdx:intern.zig::@2599', 'intern.Pool.intern',
                 '375f688974ef2a67a87068ea1e0c82dff7edbfb54e94ff8694a608acc507a311',
                 '2cd20fe3cd195aea3c9a34ee474a8f49112de9ab2118b6a50ff5ac5c2ff311eb')
FAMILIES = (
    ('byte-slice', 'std:mem/Allocator.zig::@7994', 'mem.Allocator.alloc', 'fn (mem.Allocator, usize) error{OutOfMemory}![]u8',
     '4e4eed72af22ff708b2c828103c055b985105d8eb74ef2c3c56ced91ee8eae66', ALLOCATOR, 'allocate-slice', {}, None),
    ('arena', 'std:heap/ArenaAllocator.zig::@1294', 'heap.ArenaAllocator.init', 'fn (mem.Allocator) heap.ArenaAllocator',
     '1ae4928460de9e6c48ec5a3849b760854000ce79fa852b99ec9715105fc00465', ARENA, 'arena-init', {}, None),
    ('debug-allocator', 'std:heap/debug_allocator.zig::@22012', DEBUG_ALLOCATOR_RECEIVER[1:] + '.deinit',
     f'fn ({DEBUG_ALLOCATOR_RECEIVER}) heap.Check',
     'b3fc4a32c6593af46b6cf4df050685374ab8b4dadd1ffbc9226b51a207a691af', DEBUG_ALLOCATOR, 'allocator-deinit', {}, None),
    ('print', 'std:debug.zig::@13485', 'debug.print', 'fn (struct { u8 }) void',
     'ef6e9b6266f541bd85b50b6ee4dd9b82430e28aa7c4ec1bdaef2cfe8047c56e3', DEBUG, 'print', {}, None),
    ('panic', 'std:debug.zig::@20733', 'debug.defaultPanic', 'fn ([]const u8, ?usize) noreturn',
     '82c610b5b3dde0e4d4cc2fa1cca530b6e1f0a6cf83feb6de4f9c808eacbfab2c', DEBUG, 'panic', {}, None),
    ('formatted-panic', 'std:debug.zig::@19298', 'debug.panicExtra', 'fn (?usize, struct { usize, usize }) noreturn',
     '2dd78b986319317589592d7aea0771d00a05d7c88d8d1bbfd0dea1a0485cbf37', DEBUG, 'panic', {}, None),
    ('error-trace', 'std:lang.zig::@46745', 'lang.returnError', 'noinline fn () void',
     'a3c45fe5c9e0959bf4243f28e771f7b56e30dd329929a32183e0aeaf8ad14866', LANG, 'observe', {}, None),
    ('byte-list', 'std:array_list.zig::@47740', 'array_list.Aligned(u8,null).append',
     'fn (*array_list.Aligned(u8,null), mem.Allocator, u8) error{OutOfMemory}!void',
     '742e5069dee6e9b692aa5067035e3b90f6115ef3e4a8e44c3ceabd9cf134c7e8', ARRAY_LIST, 'list-byte-append',
     {'reviewed_fixtures': True}, None),
    ('intern-list', 'std:array_list.zig::@64321', NAMES + '.ensureUnusedCapacity',
     f'fn (*{NAMES}, mem.Allocator, usize) error{{OutOfMemory}}!void',
     'a5675901ce5636b6f038fcb7daccb5eb86538d8385a4392c28ad3c6803945702', ARRAY_LIST, 'intern-names-grow',
     {'intern_pool': True}, INTERN_CALLER),
    ('swiss', 'dep/stdx:swiss/map.zig::@15024', TABLE + '.put',
     f'fn (*{TABLE}, mem.Allocator, []const u8, u32) error{{OutOfMemory}}!void',
     '09d439b3c6b502cff28d6754a2d2170a7d724a5675fea42a924938db7a78ddd5', SWISS, 'key-table-put', {}, None),
    ('sqlite', 'dep/sqlite:root.zig::@17928', 'root.Statement.finalize', 'fn (*root.Statement) void',
     'c7786607ffca565a88da0e2f45ea950749a40a9ade595c519fd5f8744a7d0e62', SQLITE, 'sqlite-finalize', {}, None),
)


def callee(declaration: str, name: str, signature: str, declaration_sha256: str, source_sha256: str) -> Function:
    location = SourceLocation(declaration.split(':', 1)[1].split('::')[0], 1, 1)
    arguments = [Instruction(str(index), 'arg', '', [], operands=(), result_type=parameter, source=location)
                 for index, parameter in enumerate(runtime_signature_parameters(signature))]
    unsupported = Instruction(str(len(arguments)), 'unparsed', '', [], operands=(Operand('unsupported', 'callee body'),),
                              source=location)
    return Function('callee', [], [*arguments, unsupported], declaration, location.file, source_sha256,
                    binding=DefinitionBinding(name, signature, declaration_sha256), target=TARGET)


def caller_function(identity: tuple[str, str, str, str] | None) -> Function:
    if identity is None:
        return Function('caller', [], [], 'dep/stdx:intern.zig::@0', 'intern.zig')
    declaration, name, declaration_sha256, source_sha256 = identity
    return Function('caller', [], [], declaration, 'intern.zig', source_sha256,
                    binding=DefinitionBinding(name, 'fn () void', declaration_sha256), target=TARGET)


def moved(function: Function) -> Function:
    source, _, offset = function.declaration.rpartition('::@')
    return dataclasses.replace(function, declaration=f'{source}::@{int(offset) + 4096}', source_digest='b' * 64)


def without(value: dict, *keys: str) -> dict:
    return {key: item for key, item in value.items() if key not in keys}


class DeclaredContractTests(unittest.TestCase):
    def call(self, function: Function, flags: dict[str, bool], caller: Function) -> Checker:
        checker = Checker({'callee': [function], 'caller': [caller]}, [], lambda _: '', corpus=CorpusCapability('x', **flags))
        checker.active = ['caller']
        parameters = [node for node in function.body if node.tag == 'arg']
        handle = Value(frozenset({Token('param:caller:0', (), (1, 1))}))
        arguments = [handle, *(Value(poison=True) for _ in parameters[1:])]
        node = Instruction('1', 'call', '', [], operands=(Operand('function', 'callee'),),
                           result_type=signature_result(function.binding.signature), source=SourceLocation('caller.zig', 1, 1))
        origin = 'error_trace_bookkeeping' if function.binding.qualified_name == 'lang.returnError' else None
        if origin is not None:
            node = dataclasses.replace(node, tag='call_never_tail', origin=origin)
        checker.call(State(kind={'param:caller:0': 'param'}, reviewed_backings={'param:caller:0'}), node, arguments, 'callee', 'caller')
        return checker

    def test_each_family_binds_only_its_reviewed_declaration_and_file(self):
        for label, declaration, name, signature, declaration_sha256, source_sha256, effect, flags, caller_identity in FAMILIES:
            function = callee(declaration, name, signature, declaration_sha256, source_sha256)
            result = signature_result(signature)
            caller = caller_function(caller_identity)
            call_site = CallSite('call_never_tail', 'error_trace_bookkeeping') if name == 'lang.returnError' else None
            def bind(candidate, caller=caller):
                return structured_contract(candidate, result, {}, caller=caller if caller.binding else None,
                                           call_site=call_site, **flags)
            with self.subTest(family=label):
                self.assertEqual(bind(function)[:2], (declaration, effect))
                self.assertIsNone(bind(moved(function)))
                for key, changed in identity_changes(function).items():
                    self.assertIsNone(bind(changed), key)
                if caller_identity is not None:
                    for key in ('declaration_sha256', 'source_digest', 'module'):
                        self.assertIsNone(bind(function, identity_changes(caller)[key]), key)
                self.assertIn('callee', self.call(function, flags, caller).contract_instances)
                for changed in (moved(function), identity_changes(function)['declaration_sha256'],
                                identity_changes(function)['parameters']):
                    checker = self.call(changed, flags, caller)
                    self.assertNotIn('callee', checker.contract_instances)
                    self.assertIn('unsupported:unparsed', checker.unproven)

    def test_byte_list_deinit_has_no_contract_and_is_interpreted(self):
        function = callee('std:array_list.zig::@31869', 'array_list.Aligned(u8,null).deinit',
                          'fn (*array_list.Aligned(u8,null), mem.Allocator) void',
                          'a0f29d3f204653eb5641691a5966e17534ab53e72e1dbfc7e7e6a60a739fcd97', ARRAY_LIST)
        self.assertNotIn('list-byte-deinit', EFFECTS)
        self.assertNotIn('list-byte-deinit', CONTRACT_EFFECTS)
        self.assertIsNone(structured_contract(function, 'void', {}, reviewed_fixtures=True))
        checker = self.call(function, {'reviewed_fixtures': True}, caller_function(None))
        self.assertNotIn('callee', checker.contract_instances)
        self.assertIn('unsupported:unparsed', checker.unproven)

    def test_every_instance_contract_binds_each_argument_tuple_of_its_declaration(self):
        instances = (
            ('std:debug.zig::@19298', 'debug.panicExtra', '2dd78b986319317589592d7aea0771d00a05d7c88d8d1bbfd0dea1a0485cbf37', 'panic',
             'noreturn', ('fn (?usize, @TypeOf(.{})) noreturn', 'fn (?usize, struct { u8, u8 }) noreturn',
                          'fn (?usize, struct { []const u8, usize, [:0]const u8 }) noreturn')),
            ('std:debug.zig::@13485', 'debug.print', 'ef6e9b6266f541bd85b50b6ee4dd9b82430e28aa7c4ec1bdaef2cfe8047c56e3', 'print',
             'void', ('fn (@TypeOf(.{})) void', 'fn (struct { u16 }) void', 'fn (struct { []const u8 }) void',
                      'fn (struct { []const u8, *const root.Node, usize }) void')),
        )
        for declaration, name, digest, effect, result, signatures in instances:
            for signature in signatures:
                with self.subTest(signature=signature):
                    function = callee(declaration, name, signature, digest, DEBUG)
                    self.assertEqual(structured_contract(function, result, {})[:2], (declaration, effect))
                    self.assertIsNone(structured_contract(function, 'u8', {}))
                    self.assertIsNone(structured_contract(moved(function), result, {}))
                    for key, changed in identity_changes(function).items():
                        self.assertIsNone(structured_contract(changed, result, {}), key)

    def test_each_contract_rejects_conditions_its_effect_does_not_allow(self):
        intern_caller = dict(zip(('source', 'qualified_name', 'declaration_sha256', 'source_sha256'),
                                 (INTERN_CALLER[0].rpartition('::')[0], *INTERN_CALLER[1:])))
        def mutations(entry):
            capability = entry.get('capability')
            yield 'wrong capability', dict(entry, capability='sqlite' if capability == 'intern_pool' else 'intern_pool')
            if capability is not None and entry['effect'] != 'allocator-deinit':
                yield 'no capability', without(entry, 'capability')
            if 'callers' in entry:
                yield 'no callers', without(entry, 'callers')
            else:
                yield 'callers', dict(entry, callers=[intern_caller])
            declaration = entry['declaration']
            if 'source_sha256' in declaration:
                yield 'unpinned file', dict(entry, declaration=without(declaration, 'source_sha256'))
            else:
                yield 'pinned file', dict(entry, declaration=dict(declaration, source_sha256='a' * 64))
            if 'call' in entry:
                yield 'no call site', without(entry, 'call')
            else:
                yield 'call site', dict(entry, call={'tag': 'call_never_tail', 'origin': 'error_trace_bookkeeping'})
            if 'shape' in entry:
                yield 'no shape', without(entry, 'shape')
            else:
                yield 'pointer-barrier shape', dict(entry, shape='pointer-barrier')
            if 'signatures' in entry:
                yield 'signatures and every instance', dict(entry, every_instance=True)
                if entry['effect'] != 'panic':
                    yield 'every instance', dict(without(entry, 'signatures'), every_instance=True)
            else:
                yield 'every instance and signatures', dict(entry, signatures=['fn () void'])
                yield 'no instances', without(entry, 'every_instance')
                yield 'every instance false', dict(entry, every_instance=False)
                if entry['effect'] != 'panic':
                    yield 'listed signatures', dict(without(entry, 'every_instance'), signatures=['fn () void'])
        effects = set()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'contract.json'
            for source in contract_files(CONTRACT_DIRECTORY):
                for index, entry in enumerate(json.loads(source.read_text()).get('contracts', [])):
                    effects.add(entry['effect'])
                    path.write_text(json.dumps({'contracts': [entry]}))
                    self.assertEqual(len(load_contracts(Path(folder))[0]), 1)
                    for label, mutated in mutations(entry):
                        with self.subTest(file=source.name, index=index, mutation=label):
                            path.write_text(json.dumps({'contracts': [mutated]}))
                            with self.assertRaises(InvalidContract):
                                load_contracts(Path(folder))
        self.assertGreaterEqual(len(effects), 28)

    def test_sqlite_contracts_reject_a_capability(self):
        entries = json.loads((CONTRACT_DIRECTORY / 'sqlite.json').read_text())['contracts']
        self.assertEqual(len(entries), 8)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sqlite.json'
            path.write_text(json.dumps({'contracts': entries}))
            self.assertTrue(all(contract.capability is None for contract in load_contracts(Path(folder))[0]))
            for index, entry in enumerate(entries):
                for capability in ('sqlite', 'reviewed_fixtures', 'intern_pool'):
                    with self.subTest(index=index, capability=capability):
                        path.write_text(json.dumps({'contracts': [dict(entry, capability=capability)]}))
                        with self.assertRaises(InvalidContract):
                            load_contracts(Path(folder))

    def test_key_table_and_debug_teardown_contracts_reject_a_capability_or_callers(self):
        entries = json.loads((CONTRACT_DIRECTORY / 'stdx-swiss.json').read_text())['contracts']
        self.assertEqual(sorted(entry['effect'] for entry in entries), ['key-table-deinit', 'key-table-get', 'key-table-put'])
        deinits = [entry for entry in json.loads((CONTRACT_DIRECTORY / 'std.json').read_text())['contracts']
                   if entry['effect'] == 'allocator-deinit']
        self.assertEqual(len(deinits), 2)
        pool_caller = dict(zip(('source', 'qualified_name', 'declaration_sha256', 'source_sha256'),
                               (INTERN_CALLER[0].rpartition('::')[0], *INTERN_CALLER[1:])))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'contracts.json'
            path.write_text(json.dumps({'contracts': entries + deinits}))
            loaded = load_contracts(Path(folder))[0]
            self.assertTrue(all(contract.capability is None and not contract.callers for contract in loaded))
            for index, entry in enumerate(entries + deinits):
                for label, mutated in [*((capability, dict(entry, capability=capability)) for capability in ('reviewed_fixtures', 'intern_pool')),
                                       ('callers', dict(entry, callers=[pool_caller]))]:
                    with self.subTest(index=index, mutation=label):
                        path.write_text(json.dumps({'contracts': [mutated]}))
                        with self.assertRaises(InvalidContract):
                            load_contracts(Path(folder))

    def test_table_policy_is_validated_and_only_taken_by_key_table_insertion(self):
        entries = {entry['effect']: entry for entry in json.loads((CONTRACT_DIRECTORY / 'stdx-swiss.json').read_text())['contracts']}
        put = entries['key-table-put']
        policy = put['table_policy']
        self.assertEqual(policy, {'initial_buckets': 8, 'load': [7, 8], 'growth_factor': 2})
        invalid = (
            dict(entries['key-table-get'], table_policy=policy),
            dict(entries['key-table-deinit'], table_policy=policy),
            dict(put, table_policy=dict(policy, load=[8, 8])),
            dict(put, table_policy=dict(policy, load=[7])),
            dict(put, table_policy=dict(policy, load=[0, 8])),
            dict(put, table_policy=dict(policy, initial_buckets=4)),
            dict(put, table_policy=dict(policy, initial_buckets=True)),
            dict(put, table_policy=dict(policy, growth_factor=1)),
            dict(put, table_policy=dict(policy, growth_factor=2.0)),
            dict(put, table_policy=without(policy, 'growth_factor')),
            dict(put, table_policy=dict(policy, shrink=True)),
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'contracts.json'
            path.write_text(json.dumps({'contracts': [without(put, 'table_policy')]}))
            self.assertIsNone(load_contracts(Path(folder))[0][0].table_policy)
            path.write_text(json.dumps({'contracts': [put]}))
            loaded = load_contracts(Path(folder))[0][0].table_policy
            self.assertEqual((loaded.capacity(8), loaded.grown(0), loaded.grown(8)), (7, 8, 16))
            self.assertEqual([size for size in range(70) if loaded.reachable(size)], [0, 8, 16, 32, 64])
            for index, entry in enumerate(invalid):
                with self.subTest(index=index):
                    path.write_text(json.dumps({'contracts': [entry]}))
                    with self.assertRaises(InvalidContract):
                        load_contracts(Path(folder))

    def test_export_gap_is_validated_and_only_taken_by_operand_gap_effects(self):
        units, = (entry for entry in json.loads((CONTRACT_DIRECTORY / 'std.json').read_text())['contracts']
                  if entry['effect'] == 'alignment-units')
        self.assertIs(units['export_gap'], True)
        print_entry, = (entry for entry in json.loads((CONTRACT_DIRECTORY / 'std.json').read_text())['contracts']
                        if entry['effect'] == 'print')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'contracts.json'
            path.write_text(json.dumps({'contracts': [units]}))
            self.assertTrue(load_contracts(Path(folder))[0][0].export_gap)
            path.write_text(json.dumps({'contracts': [without(units, 'export_gap')]}))
            self.assertFalse(load_contracts(Path(folder))[0][0].export_gap)
            for index, entry in enumerate((dict(units, export_gap=False), dict(units, export_gap=1),
                                           dict(print_entry, export_gap=True))):
                with self.subTest(index=index):
                    path.write_text(json.dumps({'contracts': [entry]}))
                    with self.assertRaises(InvalidContract):
                        load_contracts(Path(folder))

    def test_export_gap_contract_binds_only_a_body_the_export_cannot_express(self):
        declaration = 'std:mem.zig::@1077'
        location = SourceLocation('mem.zig', 1, 1)
        def instruction(number, tag, *operands, result_type='u7'):
            return Instruction(str(number), tag, '', [], operands=operands, result_type=result_type, source=location)
        def instance(name, *body):
            function = callee(declaration, 'mem.Alignment.fromByteUnits', 'fn (usize) mem.Alignment',
                              '8a72874bf080429d0fb5553b1a31f49dca92edbb1786834e00e53a8f76772dfc',
                              'db78007af4878dd75a0fc1c24f1fdb90f44f2d15c4c6177c43e388262a17a44e')
            return dataclasses.replace(function, name=name, _body=[function.body[0], *body])
        omitted = instance('omitted', instruction(1, 'ctz', Operand('unsupported', 'instruction')))
        helper = Function('helper', [], [instruction(0, 'ctz', Operand('aggregate', (Operand('unsupported', 'instruction'),)))])
        complete_helper = Function('complete', [], [instruction(0, 'ctz', Operand('ref', '0'))])
        reaching = instance('reaching', instruction(1, 'call', Operand('function', 'helper'), result_type='void'))
        complete = instance('exported', instruction(1, 'ctz', Operand('ref', '0')),
                            instruction(2, 'call', Operand('function', 'complete'), result_type='void'))
        functions = {'helper': [helper], 'complete': [complete_helper]}
        for function, binds in ((omitted, True), (reaching, True), (complete, False)):
            with self.subTest(function=function.name):
                found = structured_contract(function, 'mem.Alignment', functions)
                self.assertEqual(found is not None and found[1] == 'alignment-units', binds)

    def test_name_contracts_reject_shadowing_and_capability_mismatch(self):
        names = json.loads((CONTRACT_DIRECTORY / 'textual-air.json').read_text())['name_contracts']
        sqlite = next(entry for entry in names if entry['effect'].startswith('sqlite-'))
        plain = next(entry for entry in names if 'capability' not in entry)
        invalid = (
            [dict(plain, effect='observe'), *names],
            [without(sqlite, 'capability')],
            [dict(plain, capability='sqlite')],
            [dict(plain, capability='reviewed_fixtures')],
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'names.json'
            path.write_text(json.dumps({'name_contracts': names}))
            self.assertEqual(len(load_contracts(Path(folder))[1]), len(names))
            for document in invalid:
                with self.subTest(document=document[0]):
                    path.write_text(json.dumps({'name_contracts': document}))
                    with self.assertRaises(InvalidContract):
                        load_contracts(Path(folder))

    def test_interfaces_require_four_ordered_fields_and_pinned_files(self):
        interface, = json.loads((CONTRACT_DIRECTORY / 'allocator-interface.json').read_text())['interfaces']
        fields = interface['fields']
        declaration = interface['declaration']
        implementations = interface['implementations']
        invalid = {
            'unpinned file': dict(interface, declaration=without(declaration, 'source_sha256')),
            'no handle': without(interface, 'handle'),
            'extra key': dict(interface, every_instance=True),
            'three fields': dict(interface, fields=fields[:3]),
            'reordered fields': dict(interface, fields=[fields[1], fields[0], *fields[2:]]),
            'unknown effect': dict(interface, fields=[dict(fields[0], effect='allocate-one'), *fields[1:]]),
            'not a signature': dict(interface, fields=[dict(fields[0], signature='usize'), *fields[1:]]),
            'no implementations': dict(interface, implementations=[]),
            'unpinned implementation': dict(interface, implementations=[
                dict(implementations[0], declaration=without(implementations[0]['declaration'], 'source_sha256'))]),
            'implementation declared twice': dict(interface, implementations=[implementations[0], implementations[0]]),
            'implementation is the interface': dict(interface, implementations=[dict(implementations[0], declaration=declaration)]),
            'unknown implementation context': dict(interface, implementations=[dict(implementations[0], context='trusted')]),
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'interface.json'
            path.write_text(json.dumps({'interfaces': [interface]}))
            loaded, = load_contracts(Path(folder))[2]
            self.assertEqual([field.effect for field in loaded.fields], list(INTERFACE_EFFECTS))
            for label, document in {**{key: [value] for key, value in invalid.items()}, 'repeated': [interface, interface]}.items():
                with self.subTest(mutation=label):
                    path.write_text(json.dumps({'interfaces': document}))
                    with self.assertRaises(InvalidContract):
                        load_contracts(Path(folder))

    def test_span_anchors_pin_a_file_and_grant_no_contract(self):
        anchor = {'source': 'dep/stdx:lib.zig', 'source_sha256': 'b' * 64, 'target': TARGET, 'reason': 'r'}
        invalid = (
            {'span_anchors': [without(anchor, 'source_sha256')]},
            {'span_anchors': [dict(anchor, source_sha256='B' * 64)]},
            {'span_anchors': [dict(anchor, source='dep/stdx:lib.zig::@12')]},
            {'span_anchors': [dict(anchor, effect='observe')]},
            {'span_anchors': [without(anchor, 'reason')]},
            {'span_anchors': [anchor, dict(anchor, reason='again')]},
            {'span_anchors': []},
            {'span_anchors': [anchor], 'contracts': []},
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'anchors.json'
            path.write_text(json.dumps({'span_anchors': [anchor]}))
            loaded, = load_span_anchors(Path(folder))
            self.assertEqual((loaded.source, loaded.source_sha256, loaded.target), (anchor['source'], anchor['source_sha256'], TARGET))
            self.assertEqual(load_contracts(Path(folder)), ((), (), ()))
            for document in invalid:
                with self.subTest(document=document):
                    path.write_text(json.dumps(document))
                    with self.assertRaises(InvalidContract):
                        load_span_anchors(Path(folder))
        pinned, = (item for item in DECLARED.span_anchors if item.source == 'dep/stdx:btree/map.zig')
        function = Function('lib', [], [], pinned.source + '::@100', 'btree/map.zig', pinned.source_sha256, target=pinned.target)
        self.assertTrue(pinned.covers(function))
        for changed in (dataclasses.replace(function, source_digest='b' * 64), dataclasses.replace(function, target='wasm32-wasi'),
                        dataclasses.replace(function, declaration='dep/stdx:btree.zig::@100')):
            self.assertFalse(pinned.covers(changed))

    def test_checker_dispatches_exactly_the_declared_effect_vocabulary(self):
        self.assertEqual(set(CONTRACT_EFFECTS), EFFECTS)
        self.assertEqual(tuple(CHECKER_INTERFACE_EFFECTS), INTERFACE_EFFECTS)
        contracts, names, _ = load_contracts()
        self.assertTrue({contract.effect for contract in contracts} | {contract.effect for contract in names} <= EFFECTS)

    def test_contract_set_digest_covers_every_contract_file(self):
        before = contract_set_digest()
        path = CONTRACT_DIRECTORY / 'std.json'
        original = path.read_bytes()
        try:
            path.write_bytes(original + b'\n')
            self.assertNotEqual(contract_set_digest(), before)
        finally:
            path.write_bytes(original)
        self.assertEqual(contract_set_digest(), before)

    def test_contract_files_are_validated_strictly(self):
        declaration = {'source': 'std:mem.zig', 'qualified_name': 'mem.f', 'declaration_sha256': 'a' * 64, 'source_sha256': 'b' * 64}
        entry = {'declaration': declaration, 'target': TARGET, 'signatures': ['fn () void'], 'effect': 'arena-init', 'reason': 'r'}
        valid = {'contracts': [entry]}
        invalid = (
            {'contracts': [entry], 'extra': 1},
            {'contracts': [dict(entry, binding_offset=4)]},
            {'contracts': [dict(entry, effect='free-everything')]},
            {'contracts': [dict(entry, capability='unknown')]},
            {'contracts': [dict(entry, signatures=[])]},
            {'contracts': [dict(entry, signatures=[['fn () void']])]},
            {'contracts': [dict(entry, signatures=['void'])]},
            {'contracts': [dict(entry, signatures=['fn (u8,) void'])]},
            {'contracts': [dict(entry, signatures=['fn () void', 'fn () void'])]},
            {'contracts': [dict(entry, declaration=dict(declaration, declaration_sha256='A' * 64))]},
            {'contracts': [dict(entry, declaration=dict(declaration, source_sha256='b' * 63))]},
            {'contracts': [dict(entry, declaration=dict(declaration, offset=12))]},
            {'contracts': [dict(entry, declaration=dict(declaration, source='std:mem.zig::@12'))]},
            {'contracts': [dict(entry, shape='default-panic')]},
            {'contracts': [dict(entry, message_length=3)]},
            {'contracts': [dict(entry, callers=[])]},
            {'contracts': [dict(entry, effect='intern-names-grow', capability='intern_pool', callers=[without(declaration, 'source_sha256')])]},
            {'contracts': [dict(entry, effect='panic', shape='pointer-barrier', signatures=['fn () noreturn'])]},
            {'contracts': [dict(entry, effect='panic', capability='reviewed_fixtures', signatures=['fn () noreturn'])]},
            {'contracts': [dict(entry, effect='panic', callers=[declaration], signatures=['fn () noreturn'])]},
            {'contracts': [dict(without(entry, 'signatures'), every_instance=True)]},
            {'contracts': [dict(entry, every_instance=True)]},
            {'contracts': [dict(without(entry, 'signatures'), effect='panic', every_instance=1)]},
            {'contracts': [dict(entry, effect='panic'), dict(without(entry, 'signatures'), effect='panic', every_instance=True)]},
            {'contracts': [entry, dict(entry, reason='again')]},
            {'name_contracts': [{'pattern': '(', 'effect': 'observe', 'reason': 'r'}]},
            {'contracts': []},
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'contract.json'
            path.write_text(json.dumps(valid))
            contracts, names, _ = load_contracts(Path(folder))
            self.assertEqual((len(contracts), names), (1, ()))
            for document in invalid:
                with self.subTest(document=document):
                    path.write_text(json.dumps(document))
                    with self.assertRaises(InvalidContract):
                        load_contracts(Path(folder))
            path.write_text('{"contracts": [], "contracts": []}')
            with self.assertRaises(InvalidContract):
                load_contracts(Path(folder))


if __name__ == '__main__':
    unittest.main()
