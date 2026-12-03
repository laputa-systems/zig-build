from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from checker import Checker, State, Value
from structured import read_export, select_roots
from structured_corpus import compile_export


def check(stream: Path, source: Path) -> None:
    functions, _ = read_export(stream)
    root, = select_roots(functions, source, b'export fn inspect(')
    cleared, = select_roots(functions, source, b'export fn clearLength(')
    assign, = select_roots(functions, source, b'noinline fn assign(')

    def children(nodes):
        for node in nodes:
            yield node
            for arm in node.arms:
                yield from children(arm)

    stores = [node for node in children(functions[assign][0].body) if node.tag == 'set_union_tag']
    actual = [(node.operands[1].value, node.union_field.index, node.union_field.payload_type)
              for node in stores if node.union_field]
    if sorted(actual) != [(17, 1, '[]const u8'), (91, 2, '[]const u8')]:
        raise ValueError(f'incorrect native union field bindings {actual}')
    projection, = (node for node in children(functions[root][0].body) if node.tag == 'agg_field_val')
    if projection.union_member != 17:
        raise ValueError('grouped capture lost the projected field tag')

    def evaluate(flag, strict):
        checker = Checker(functions, [], lambda _: '', strict)
        checker.active = [root]
        exits, errors = checker.function(functions[root][0], State(), [Value(constant=flag)], root)
        if errors or checker.violations:
            raise ValueError('unexpected ownership violation in union control')
        return checker.unproven, [value for _, value in exits]

    for strict in (False, True):
        checker = Checker(functions, [], lambda _: '', strict)
        checker.active = [cleared]
        exits, _ = checker.function(functions[cleared][0], State(), [], cleared)
        if not exits or 'union-storage-write' not in checker.unproven or any(value.constant == 3 for _, value in exits):
            raise ValueError('byte write retained the old slice length')
        for flag, expected in ((False, 1703), (True, 9103)):
            reasons, values = evaluate(flag, strict)
            if reasons or not values or any(value.poison or value.constant != expected for value in values):
                raise ValueError(f'grouped capture disagrees with native return {expected}: {reasons}')
        projection.union_member = 3
        reasons, _ = evaluate(True, strict)
        if 'union-payload' not in reasons:
            raise ValueError('field outside the selected switch group was accepted')
        projection.union_member = 17
        body = functions[root][0].body
        body.insert(-1, replace(projection, number='10000'))
        reasons, _ = evaluate(True, strict)
        if 'union-payload' not in reasons:
            raise ValueError('grouped capture authorized an inactive field read after the switch')
        del body[-2]


def main(compiler: Path) -> None:
    source = Path(__file__).with_name('regressions').resolve() / 'union_tag_store.zig'
    for strip in (False, True):
        with TemporaryDirectory(dir=Path('.work/tmp').resolve()) as directory:
            stream, _, _ = compile_export(compiler, source, {}, Path(directory), strip)
            check(stream, source)
        print(f'strip={strip}: checked native enum tags, payloads and grouped capture', flush=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(strict=True))
