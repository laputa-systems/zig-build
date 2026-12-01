import dataclasses
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from checker import Checker, State
from contracts import ALLOCATOR_SOURCE
from parser import Function, Instruction, Operand, SourceLocation, SourceSpan
from structured import read_export


ROOT_ID = 'c' * 64
CREATE_ID = 'd' * 64
DESTROY_ID = 'e' * 64


class StructuredCheckerTests(unittest.TestCase):
    def check_allocation(self, *, stale: bool, through_slot: bool = False,
                         inline_block: bool = False, source_digest: str = ALLOCATOR_SOURCE, destroy_type: str = '*u8'):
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
            instruction(0, 'alloc', result_type='*mem.Allocator'),
            instruction(1, 'call', (Operand('function', CREATE_ID), ref(0)), result_type=allocation_type),
            instruction(3, 'try', (ref(1),), arms=[[instruction(2, 'ret_safe', (zero,))]], result_type='*u8'),
            instruction(4, 'store', (ref(3), zero)),
            *before_release,
            *((release, *loads) if stale else (*loads, release)),
            instruction(7, 'ret_safe', (void,)),
        ]

        def encode(node):
            operands = []
            assert node.operands is not None
            for operand in node.operands:
                value = int(operand.value) if operand.kind == 'ref' else operand.value
                record = {operand.kind: value}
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
            {'kind': 'header', 'schema': 'zig-ownership-export', 'version': 4,
             'compiler_build_id': 'a' * 64, 'inputs_sha256': 'b' * 64,
             'target': 'x86_64-linux', 'optimize': 'Debug', 'strip': False},
            {'kind': 'func', 'id': ROOT_ID, 'decl': 'root:pair.zig::main', 'file': 'pair.zig',
             'body': [encode(node) for node in body]},
            {'kind': 'func', 'id': CREATE_ID, 'decl': 'std:mem/Allocator.zig::@6009',
             'file': 'mem/Allocator.zig', 'body': [allocator_arg, unsupported], 'source_digest': source_digest},
            {'kind': 'func', 'id': DESTROY_ID, 'decl': 'std:mem/Allocator.zig::@7141',
             'file': 'mem/Allocator.zig', 'body': [
                 allocator_arg, encode(instruction(1, 'arg', result_type=destroy_type)), unsupported,
             ], 'source_digest': source_digest},
        ]
        data = ''.join(json.dumps(record) + '\n' for record in records).encode()
        footer = {'kind': 'complete', 'functions': 3, 'sha256': hashlib.sha256(data).hexdigest()}
        data += (json.dumps(footer) + '\n').encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ownership.jsonl'
            path.write_bytes(data)
            functions, digest = read_export(path)
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        return Checker(functions, [], lambda _: '').check(ROOT_ID)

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

    def test_unsupported_aggregate_leaf_is_unproven(self):
        source = SourceLocation('pair.zig', 1, 1)
        literal = Operand('aggregate', (Operand('unsupported', 'pointer'),), 'Outer')
        checker = Checker({}, [], lambda _: '')
        state = State()
        checker.instruction(state, Instruction('0', 'alloc', '', [], operands=(), source=source, result_type='*Outer'), 'main', 1)
        checker.instruction(state, Instruction('1', 'store_safe', '', [], operands=(Operand('ref', '0'), literal), source=source), 'main', 1)
        self.assertIn('unsupported-structured-operand', checker.unproven)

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
        self.assertTrue(run(True, dangling=True).violations)

    def test_shared_transfers_keep_cross_file_locations_and_trust(self):
        valid = self.check_allocation(stale=False)
        self.assertEqual(valid['verdict'], 'accepted')
        stale = self.check_allocation(stale=True)
        self.assertEqual(stale['verdict'], 'rejected')
        self.assertEqual(stale['violations'], [
            ('R1', (2, 5, 'pair.zig'), (9, 14, 'release.zig', 'inline at pair.zig:10:3-10:11, cleanup', 9, 22), (7, 5, 'pair.zig')),
        ])
        self.assertEqual(stale['contract_instances'], [CREATE_ID, DESTROY_ID])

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

    def test_unreviewed_destroy_specialization_does_not_get_a_contract(self):
        result = self.check_allocation(stale=True, destroy_type='*u16')
        self.assertEqual(result['verdict'], 'unproven')
        self.assertEqual(result['contract_instances'], [CREATE_ID])

    def test_unreviewed_declaration_does_not_get_a_contract(self):
        result = self.check_allocation(stale=False, source_digest='f' * 64)
        self.assertEqual(result['verdict'], 'unproven')
        self.assertFalse(result['contract_instances'])
