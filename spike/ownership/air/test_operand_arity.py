"""Every instruction tag with too few operands is rejected by the export
reader with a named reason, and every export the reader accepts, however short
its operand lists, is checked without an exception escaping the checker."""

import hashlib
import itertools
import json
import re
import tempfile
import unittest
from pathlib import Path

from checker import SCALAR_TAGS, Checker
from structured import DIRECT_FIELD_TAGS, FIELD_TAGS, OPERAND_ARITY, TYPE_PREFIX_TAGS, InvalidExport, read_export

TAGS_ZIG = Path(__file__).resolve().parents[1] / 'checker' / 'facts' / 'tags.zig'
ROOT = hashlib.sha256(b'arity root').hexdigest()
CALLEE = hashlib.sha256(b'arity callee').hexdigest()
SOURCE = {'file': 'root:main.zig', 'line': 2, 'column': 3}
VOID = {'constant': None, 'type': 'void'}
OPERANDS = {
    'pointer': {'ref': 1}, 'argument': {'ref': 0}, 'integer': {'constant': 0, 'type': 'u32'}, 'type': {'type': 'u32'},
    'unsupported': {'unsupported': 'instruction'}, 'function': {'function': CALLEE},
    'aggregate': {'aggregate': [{'constant': 1, 'type': 'u32'}], 'type': 'S'},
}
CONTROL_TAGS = frozenset(('cond_br', 'switch_br', 'switch_dispatch', 'loop', 'loop_switch_br', 'try', 'try_cold', 'try_ptr',
                          'block', 'dbg_inline_block'))
TAG_FIELDS = {
    'switch_br': ('switch_cases', None), 'bit_cast': ('integer_cast', None), 'bit_cast_safe': ('integer_cast', None),
    **{tag: ('field_origin', None) for tag in FIELD_TAGS}, 'errunion_payload_ptr_set': ('payload_fields', None),
    'cmp_vector': ('vector_operation', 'lt'), 'reduce': ('vector_operation', 'Add'),
    'cmpxchg_strong': ('atomic_order', {'success': 'seq_cst', 'failure': 'acquire'}),
    'cmpxchg_weak': ('atomic_order', {'success': 'seq_cst', 'failure': 'acquire'}),
    'set_union_tag': ('union_field', None), 'agg_field_val': ('union_member', None),
}


def air_tags() -> set[str]:
    enum = re.search(r'pub const AirTag = enum \{(.*?)\n\};', TAGS_ZIG.read_text(), re.DOTALL)
    assert enum is not None
    return {name.strip('@"') for name in re.findall(r'^\s+(@"\w+"|\w+),$', enum[1], re.MULTILINE)}


def node(index: int, tag: str, operands: list, arms: list, result_type: str | None, **extra: object) -> dict:
    return {'index': index, 'tag': tag, 'operands': operands, 'arms': arms, **extra, 'source': SOURCE,
            'result_type': result_type, 'origin': None}


def export(tag: str, operands: list, arms: list, result_type: str | None) -> bytes:
    field = TAG_FIELDS.get(tag)
    probe = node(3, tag, operands, arms, result_type, **({field[0]: field[1]} if field else {}))
    exit_block = [] if result_type == 'noreturn' else [node(5, 'br', [{'ref': 4}, VOID], [], 'noreturn')]
    body = [node(0, 'arg', [], [], '*u32', parameter_index=0), node(1, 'alloc', [], [], '*u32', alignment_bytes=4),
            node(2, 'store', [{'ref': 1}, {'constant': 0, 'type': 'u32'}], [], 'void'),
            node(4, 'block', [], [[probe, *exit_block]], 'void'), node(9, 'ret', [VOID], [], 'noreturn')]
    callee = [node(0, 'ret', [VOID], [], 'noreturn')]
    header = {'kind': 'header', 'schema': 'zig-ownership-export', 'version': 17, 'compiler_build_id': '1' * 64,
              'inputs_sha256': '2' * 64, 'target': 'x86_64-linux', 'optimize': 'debug', 'strip': False}
    records = [header]
    for position, (identity, instructions, signature) in enumerate(((ROOT, body, 'fn (*u32) void'), (CALLEE, callee, 'fn () void'))):
        records.append({'kind': 'func', 'id': identity, 'decl': f'root:main.zig::@{position}', 'file': 'main.zig',
                        'binding': {'qualified_name': f'main.f{position}', 'signature': signature,
                                    'declaration_sha256': '4' * 64}, 'source_digest': None, 'body': instructions})
    lines = [json.dumps(record, separators=(',', ':')).encode() + b'\n' for record in records]
    footer = {'kind': 'complete', 'functions': 2, 'sha256': hashlib.sha256(b''.join(lines)).hexdigest()}
    return b''.join(lines) + json.dumps(footer, separators=(',', ':')).encode() + b'\n'


class OperandArityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'export.jsonl'

    def tearDown(self):
        self.directory.cleanup()

    def read(self, tag: str, operands: list, arms: list = (), result_type: str | None = '*u32'):
        self.path.write_bytes(export(tag, list(operands), list(arms), result_type))
        return read_export(self.path)[0]

    def test_too_few_operands_are_rejected_with_the_arity_reason(self):
        for tag, minimum in OPERAND_ARITY.items():
            short = [OPERANDS['pointer']] * (minimum - 1)
            variants = [[], short] + ([[OPERANDS['type'], *short]] if tag in TYPE_PREFIX_TAGS else [])
            for operands in variants:
                with self.subTest(tag=tag, operands=operands), self.assertRaises(InvalidExport) as raised:
                    self.read(tag, operands)
                if tag not in ('br', 'repeat', 'try', 'bit_cast', 'bit_cast_safe', 'switch_br', 'set_union_tag',
                               'cmp_vector', 'reduce', 'cmpxchg_strong', 'cmpxchg_weak', 'errunion_payload_ptr_set'):
                    self.assertIn(f'{tag} requires at least {minimum} operands', str(raised.exception))

    def test_one_unsupported_operand_stands_for_the_instruction(self):
        accepted = 0
        for tag in OPERAND_ARITY:
            with self.subTest(tag=tag):
                try:
                    self.read(tag, [OPERANDS['unsupported']])
                    accepted += 1
                except InvalidExport as error:
                    self.assertNotIn('requires at least', str(error))
        self.assertGreater(accepted, 100)

    def test_field_pointer_tags_end_at_index_3(self):
        for tag in DIRECT_FIELD_TAGS:
            self.read(tag, [OPERANDS['pointer']])
        for tag in ('struct_field_ptr_index_4', 'struct_field_ptr_index_', 'struct_field_ptr_index_x'):
            with self.subTest(tag=tag), self.assertRaisesRegex(InvalidExport, 'no field pointer tag'):
                self.read(tag, [OPERANDS['pointer']])

    def test_no_exception_escapes_the_checker_for_any_accepted_operand_list(self):
        tags = sorted(set(OPERAND_ARITY) | air_tags() | SCALAR_TAGS | TYPE_PREFIX_TAGS)
        checked = 0
        for tag in tags:
            arm_sets = [[], [[node(6, 'unreach', [], [], None)]], [[node(6, 'unreach', [], [], None)], [node(7, 'unreach', [], [], None)]]]
            for count in range(OPERAND_ARITY.get(tag, 0) + 2):
                kinds = OPERANDS if count <= 1 else ('pointer', 'integer', 'type', 'unsupported')
                for combination in itertools.product(kinds, repeat=count):
                    operands = [OPERANDS[kind] for kind in combination]
                    for arms in arm_sets if tag in CONTROL_TAGS else [[]]:
                        for result_type in ('*u32', 'u32', 'noreturn'):
                            try:
                                functions = self.read(tag, operands, arms, result_type)
                            except InvalidExport:
                                continue
                            for strict in (False, True):
                                with self.subTest(tag=tag, operands=combination, arms=len(arms), result_type=result_type, strict=strict):
                                    Checker(functions, [], lambda _: '', strict, 20000).check(ROOT)
                            checked += 1
        self.assertGreater(checked, 5000)

    def test_zig_reader_keeps_the_same_table(self):
        source = TAGS_ZIG.read_text()
        arity = re.search(r'operand_arity: std.StaticStringMap\(u8\) = .initComptime\(\.\{(.*?)\n\}\);', source, re.DOTALL)
        prefix = re.search(r'type_prefix: std.StaticStringMap\(void\) = .initComptime\(\.\{(.*?)\n\}\);', source, re.DOTALL)
        assert arity is not None and prefix is not None
        self.assertEqual({tag: int(count) for tag, count in re.findall(r'\.\{ "(\w+)", (\d+) \}', arity[1])}, OPERAND_ARITY)
        self.assertEqual(set(re.findall(r'\.\{"(\w+)"\}', prefix[1])), TYPE_PREFIX_TAGS)


if __name__ == '__main__':
    unittest.main()
