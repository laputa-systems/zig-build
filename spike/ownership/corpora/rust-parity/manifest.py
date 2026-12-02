import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPIKE = HERE.parents[1]
KEYS = ('expect', 'pair', 'property', 'runtime')
EXPECT = {'accepted': 'valid', 'rejected': 'invalid'}

INVALID = {
    'e0381_uninit_read': ('R5', 'default'),
    'e0381_branch_init': ('R5', 'default'),
    'e0381_partial_init': ('R5', 'default'),
    'e0382_use_after_transfer': ('R1', 'default'),
    'e0382_double_transfer': ('R2', 'default'),
    'e0382_loop_transfer': ('R2', 'default'),
    'e0382_owner_transfer': ('R1', 'default'),
    'e0499_two_mut_refs': ('R4', 'strict'),
    'e0499_element_refs': ('R4', 'strict'),
    'e0499_method_refs': ('R4', 'strict'),
    'e0502_push_realloc': ('R1', 'default'),
    'e0502_iter_push': ('R1', 'default'),
    'e0502_shared_mut': ('R4', 'strict'),
    'e0503_use_while_mut': ('R4', 'strict'),
    'e0503_switch_borrowed': ('R4', 'strict'),
    'e0505_drop_while_borrowed': ('R1', 'default'),
    'e0505_move_into_call': ('R1', 'default'),
    'e0505_free_slice': ('R1', 'default'),
    'e0506_assign_while_ref': ('R4', 'strict'),
    'e0506_assign_field': ('R4', 'strict'),
    'e0506_replace_owner': ('R1', 'default'),
    'e0515_return_local_ref': ('R3', 'default'),
    'e0515_return_local_slice': ('R3', 'default'),
    'e0515_return_formatted': ('R3', 'default'),
    'e0515_return_holder': ('R3', 'default'),
    'e0597_block_scope': ('R1', 'default'),
    'e0597_outlives_frame': ('R3', 'default'),
    'e0597_heap_owner_dropped': ('R1', 'default'),
    'e0713_return_field_borrow': ('R1', 'default'),
    'e0713_return_owner_ptr': ('R1', 'default'),
    'e0716_block_temporary': ('R1', 'default'),
    'e0716_scratch_arena': ('R1', 'default'),
    'nll_case1': ('R1', 'default'),
    'nll_case2': ('R1', 'default'),
    'nll_case3': ('R1', 'default'),
    'nll_case4': ('R1', 'default'),
}


def header(path: Path) -> dict[str, str]:
    lines = path.read_text().splitlines()[:4]
    fields = {}
    for key, line in zip(KEYS, lines):
        prefix = f'// {key}: '
        if not line.startswith(prefix):
            raise ValueError(f'{path.name}: header line for {key} is malformed')
        fields[key] = line[len(prefix):]
    return fields


def check(path: Path, fields: dict[str, str]) -> None:
    text = path.read_text()
    body = text.splitlines()[4:]
    if fields['expect'] not in EXPECT:
        raise ValueError(f'{path.name}: expect must be accepted or rejected')
    if text.count('pub fn main(') != 1:
        raise ValueError(f'{path.name}: pub fn main( must occur exactly once')
    if any('//' in line for line in body):
        raise ValueError(f'{path.name}: comments are only allowed in the header')
    if 'fixture-start' not in text:
        raise ValueError(f'{path.name}: missing fixture-start')
    if not (path.parent / f'{path.stem}.rs').is_file():
        raise ValueError(f'{path.name}: no Rust twin')
    if not (path.parent / f'{fields["pair"]}.zig').is_file():
        raise ValueError(f'{path.name}: pair {fields["pair"]} does not exist')


def stem_key(stem: str) -> str:
    return re.sub(r'_(valid|invalid)$', '', stem)


def cases() -> list[dict[str, object]]:
    rows = []
    for path in sorted(HERE.glob('*.zig')):
        fields = header(path)
        check(path, fields)
        stem = path.stem
        other = header(path.parent / f'{fields["pair"]}.zig')
        if other['pair'] != stem or other['expect'] == fields['expect']:
            raise ValueError(f'{stem}: pair {fields["pair"]} does not point back with the opposite expectation')
        key = stem_key(stem)
        if key not in INVALID:
            raise ValueError(f'{stem}: no rule and mode in the table')
        rule, mode = INVALID[key]
        if stem.endswith('_invalid') != (fields['expect'] == 'rejected'):
            raise ValueError(f'{stem}: file name and expect disagree')
        if fields['expect'] == 'rejected' and (mode == 'strict') != fields['property'].startswith('strict mode'):
            raise ValueError(f'{stem}: mode and property disagree')
        row = {'id': stem, 'base': 'repo', 'source': f'corpora/rust-parity/{path.name}',
               'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'build': 'exe', 'entry': 'pub fn main(',
               'expect': EXPECT[fields['expect']], 'mode': mode}
        if fields['expect'] == 'rejected':
            row['rule'] = rule
        rows.append(row)
    return rows


def main() -> int:
    try:
        rows = cases()
    except ValueError as error:
        print(f'manifest: {error}', file=sys.stderr)
        return 1
    (HERE / 'cases.jsonl').write_text(''.join(json.dumps(row, sort_keys=True) + '\n' for row in rows))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
