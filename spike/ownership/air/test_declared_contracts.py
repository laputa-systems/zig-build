import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from checker import CONTRACT_EFFECTS, Checker, CorpusCapability, State, Token, Value, structured_contract
from contracts import DEBUG_ALLOCATOR_RECEIVER, contract_set_digest
from declared_contracts import EFFECTS, CallSite, InvalidContract, load_contracts, signature_result
from parser import DefinitionBinding, Function, Instruction, Operand, SourceLocation
from test_container_bindings import bound, bound_caller, identity_changes


TABLE = 'swiss.map.Custom(hash_map.StringContext,[]const u8,u32)'
TREE = 'btree.map.Custom(u32,u32,btree.map.AutoContext(u32),.{ .max = 31, .width = null })'
NAMES = 'array_list.Aligned([]const u8,null)'
FAMILIES = (
    ('allocator', 'std:mem/Allocator.zig::@6009', 'mem.Allocator.create', 'fn (mem.Allocator) error{OutOfMemory}!*u8', {}, None),
    ('byte-slice', 'std:mem/Allocator.zig::@7994', 'mem.Allocator.alloc', 'fn (mem.Allocator, usize) error{OutOfMemory}![]u8', {}, None),
    ('arena', 'std:heap/ArenaAllocator.zig::@1294', 'heap.ArenaAllocator.init', 'fn (mem.Allocator) heap.ArenaAllocator', {}, None),
    ('debug-allocator', 'std:heap/debug_allocator.zig::@22012', DEBUG_ALLOCATOR_RECEIVER[1:] + '.deinit',
     f'fn ({DEBUG_ALLOCATOR_RECEIVER}) heap.Check', {}, None),
    ('print', 'std:debug.zig::@13485', 'debug.print', 'fn (struct { u8 }) void', {'print_safe': True}, None),
    ('error-trace', 'std:lang.zig::@46745', 'lang.returnError', 'noinline fn () void', {}, None),
    ('byte-list', 'std:array_list.zig::@47740', 'array_list.Aligned(u8,null).append',
     'fn (*array_list.Aligned(u8,null), mem.Allocator, u8) error{OutOfMemory}!void', {'reviewed_fixtures': True}, None),
    ('intern-list', 'std:array_list.zig::@64321', NAMES + '.ensureUnusedCapacity',
     f'fn (*{NAMES}, mem.Allocator, usize) error{{OutOfMemory}}!void', {'intern_pool': True}, 'intern.Pool.intern'),
    ('swiss', 'dep/stdx:swiss/map.zig::@15024', TABLE + '.put',
     f'fn (*{TABLE}, mem.Allocator, []const u8, u32) error{{OutOfMemory}}!void', {'intern_pool': True}, 'intern.Pool.intern'),
    ('btree', 'dep/stdx:btree/map.zig::@19603', TREE + '.clearAndFree', f'fn (*{TREE}, mem.Allocator) void', {}, None),
    ('sqlite', 'dep/sqlite:root.zig::@17928', 'root.Statement.finalize', 'fn (*root.Statement) void', {'sqlite': True}, None),
)


def parameter_types(signature: str) -> list[str]:
    inner = signature.removeprefix('noinline ').removeprefix('fn (')[:-len(signature_result(signature)) - 2]
    parameters, depth, start = [], 0, 0
    for index, character in enumerate(inner):
        depth += character in '({' and 1 or character in ')}' and -1 or 0
        if character == ',' and depth == 0:
            parameters.append(inner[start:index].strip())
            start = index + 1
    return [*parameters, inner[start:].strip()] if inner else []


def callee(declaration: str, name: str, signature: str) -> Function:
    location = SourceLocation(declaration.split(':', 1)[1].split('::')[0], 1, 1)
    arguments = [Instruction(str(index), 'arg', '', [], operands=(), result_type=parameter, source=location)
                 for index, parameter in enumerate(parameter_types(signature))]
    unsupported = Instruction(str(len(arguments)), 'unparsed', '', [], operands=(Operand('unsupported', 'callee body'),),
                              source=location)
    return bound(Function('callee', [], [*arguments, unsupported], declaration, location.file, 'a' * 64), name, signature)


def moved(function: Function) -> Function:
    source, _, offset = function.declaration.rpartition('::@')
    return dataclasses.replace(function, declaration=f'{source}::@{int(offset) + 4096}', source_digest='b' * 64)


class DeclaredContractTests(unittest.TestCase):
    def call(self, function: Function, flags: dict[str, bool], caller_name: str | None) -> Checker:
        caller = Function('caller', [], [], 'dep/stdx:intern.zig::@0', 'intern.zig')
        if caller_name is not None:
            caller = bound_caller(caller, caller_name, 'fn () void')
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

    def test_edit_controls_bind_each_family_by_declaration_identity(self):
        for label, declaration, name, signature, flags, caller_name in FAMILIES:
            function = callee(declaration, name, signature)
            result = signature_result(signature)
            caller = None
            if caller_name is not None:
                caller = bound_caller(Function('caller', [], [], 'dep/stdx:intern.zig::@0', 'intern.zig'), caller_name, 'fn () void')
            call_site = CallSite('call_never_tail', 'error_trace_bookkeeping') if name == 'lang.returnError' else None
            def bind(candidate):
                return structured_contract(candidate, result, {}, caller=caller, call_site=call_site, **flags)
            with self.subTest(family=label):
                contract = bind(function)
                self.assertIsNotNone(contract)
                above = moved(function)
                self.assertEqual(bind(above), (above.declaration, *contract[1:]))
                changes = identity_changes(function)
                for key in ('declaration_sha256', 'signature', 'target'):
                    self.assertIsNone(bind(changes[key]), key)
                self.assertIn('callee', self.call(above, flags, caller_name).contract_instances)
                edited = self.call(changes['declaration_sha256'], flags, caller_name)
                self.assertNotIn('callee', edited.contract_instances)
                self.assertIn('unsupported:unparsed', edited.unproven)

    def test_edit_controls_cover_shaped_contracts(self):
        address = Instruction('2', 'ret_addr', '', [], operands=(), result_type='usize')
        optional = Instruction('3', 'wrap_optional', '', [], operands=(Operand('ref', '2'),), result_type='?usize')
        call = Instruction('4', 'call', '', [], operands=(Operand('function', 'handler'),
                           Operand('byte_slice', 25, '[]const u8'), Operand('ref', '3')), result_type='noreturn')
        end = Instruction('5', 'unreach', '', [], operands=(), result_type='noreturn')
        panic = bound(Function('panic', [], [address, optional, call, end], 'std:debug.zig::@6283', 'debug.zig'),
                      "debug.FullPanic((function 'debug.defaultPanic')).unwrapNull", 'fn () noreturn')
        handler = Function('handler', [], [], 'std:debug.zig::@20733', 'debug.zig',
                           binding=DefinitionBinding('debug.defaultPanic', 'fn ([]const u8, ?usize) noreturn',
                                                     '82c610b5b3dde0e4d4cc2fa1cca530b6e1f0a6cf83feb6de4f9c808eacbfab2c'))
        functions = {'handler': [handler]}
        self.assertEqual(structured_contract(moved(panic), 'noreturn', functions, default_panic=True)[1], 'panic')
        self.assertEqual(structured_contract(panic, 'noreturn', {'handler': [moved(handler)]}, default_panic=True)[1], 'panic')
        for key in ('declaration_sha256', 'signature', 'target'):
            self.assertIsNone(structured_contract(identity_changes(panic)[key], 'noreturn', functions, default_panic=True), key)
        edited_handler = dataclasses.replace(handler, binding=dataclasses.replace(handler.binding, declaration_sha256='f' * 64))
        self.assertIsNone(structured_contract(panic, 'noreturn', {'handler': [edited_handler]}, default_panic=True))

    def test_checker_dispatches_exactly_the_declared_effect_vocabulary(self):
        self.assertEqual(set(CONTRACT_EFFECTS), EFFECTS)
        contracts, names = load_contracts()
        self.assertTrue({contract.effect for contract in contracts} | {contract.effect for contract in names} <= EFFECTS)

    def test_contract_set_digest_covers_every_contract_file(self):
        before = contract_set_digest()
        directory = Path(__file__).resolve().parents[1] / 'contracts'
        path = directory / 'std.json'
        original = path.read_bytes()
        try:
            path.write_bytes(original + b'\n')
            self.assertNotEqual(contract_set_digest(), before)
        finally:
            path.write_bytes(original)
        self.assertEqual(contract_set_digest(), before)

    def test_contract_files_are_validated_strictly(self):
        entry = {'declaration': {'source': 'std:mem.zig', 'qualified_name': 'mem.f', 'declaration_sha256': 'a' * 64},
                 'target': 'x86_64-linux.5.10...7.2-musl', 'signatures': ['fn () void'], 'effect': 'observe', 'reason': 'r'}
        valid = {'contracts': [entry]}
        invalid = (
            {'contracts': [entry], 'extra': 1},
            {'contracts': [dict(entry, binding_offset=4)]},
            {'contracts': [dict(entry, effect='free-everything')]},
            {'contracts': [dict(entry, capability='unknown')]},
            {'contracts': [dict(entry, signatures=[])]},
            {'contracts': [dict(entry, signatures=['fn () void', 'fn () void'])]},
            {'contracts': [dict(entry, declaration=dict(entry['declaration'], declaration_sha256='A' * 64))]},
            {'contracts': [dict(entry, declaration=dict(entry['declaration'], offset=12))]},
            {'contracts': [dict(entry, declaration=dict(entry['declaration'], source='std:mem.zig::@12'))]},
            {'contracts': [dict(entry, shape='default-panic')]},
            {'contracts': [dict(entry, message_length=3)]},
            {'contracts': [dict(entry, callers=[])]},
            {'contracts': [entry, dict(entry, reason='again')]},
            {'name_contracts': [{'pattern': '(', 'effect': 'observe', 'reason': 'r'}]},
            {'contracts': []},
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'contract.json'
            path.write_text(json.dumps(valid))
            contracts, names = load_contracts(Path(folder))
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
