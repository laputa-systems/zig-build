"""Runs the reference checker over the roots of one export and records what
the Zig port's --trace output records: an event line for every unknown reason,
budget overrun, violation and select, and with --trace 2 the state digest after
every instruction. A root stops at the first feature whose family the port has
not ported yet; its record names that family and carries no result. A call
a declared contract binds needs the family of its effect unless the effect is
in PORTED_EFFECTS, and a loop whose teardown analysis reads a call a free
contract binds needs the allocators family; a call through a function pointer
needs the dispatch family, a call that returns a mem.Allocator the allocators
family, and a call no contract binds that would enter a body below CALL_DEPTH
active functions the call-depth family. A slice_ptr of an empty slice that
yields an EmptySlicePointer needs the empty-slices family. A vector sum outside the
signed 64-bit range is recorded with the family integers, which the facts
integer form cannot hold."""

import argparse
import json
from pathlib import Path
import sys
import time
from typing import TextIO, override

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'air'))

from checker import REGION_LIMIT, Checker, EmptySlicePointer, State, Value, structured_contract
from declared_contracts import CallSite
from ordered_effects import OrderedEffects, infer_ordered_effects
from checker import infer_parameter_return
from parser import Function, FunctionTable, Instruction
from structured import read_export

from state_digest import UNPORTED_FIELDS, state_digest

ALTERNATIVES = 4
CALL_TAGS = frozenset(('call', 'call_never_tail', 'call_always_tail', 'call_never_inline'))
CALL_DEPTH = 32


def text(item: object) -> str:
    return json.dumps(item, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


PORTED_EFFECTS = frozenset(('observe', 'reads', 'print', 'panic', 'alignment-units'))
FREE_EFFECTS = frozenset(('free-one', 'free-many', 'free-slice'))


def effect_family(effect: str) -> str | None:
    if effect in PORTED_EFFECTS:
        return None
    if effect.startswith('key-table-'):
        return 'key-tables'
    if effect.startswith('sqlite-'):
        return 'sqlite'
    if effect.startswith(('list-', 'intern-')):
        return 'lists'
    return 'allocators'


class Missing(Exception):
    def __init__(self, family: str):
        super().__init__(family)
        self.family = family


class Families:
    def __init__(self, table: dict):
        self.tags: dict[str, str] = table['tags']
        self.ported: frozenset[str] = frozenset(table['ported'])

    def of(self, tag: str) -> str:
        return self.tags.get(tag, 'other-tags')


class LoggedViolations(set):
    def __init__(self, observer: 'Observer'):
        super().__init__()
        self.observer = observer

    @override
    def add(self, item: tuple) -> None:
        rule, borrow, invalidated, use = item
        self.observer.event('violation', rule=rule, spans=[list(borrow), list(invalidated), list(use)])
        super().add(item)


class Observer(Checker):
    def __init__(self, functions: dict[str, list[Function]], families: Families, trace: int, out: TextIO, *,
                 strict: bool, budget: int, alternatives: int):
        super().__init__(functions, [], lambda _: '', strict, budget, alternatives)
        self.families = families
        self.trace = trace
        self.out = out
        self.root = ''
        self.current: list[int] = []
        self.features: set[str] = set()
        self.violations = LoggedViolations(self)

    def event(self, kind: str, **fields: object) -> None:
        if self.trace == 0:
            return
        record = {'event': kind, 'function': self.root, 'instruction': self.current[-1] if self.current else None,
                  'visits': self.visits, **fields}
        self.out.write(text(record) + '\n')

    def feature(self, family: str) -> None:
        self.features.add(family)
        if family not in self.families.ported:
            raise Missing(family)

    def observe(self, root: str) -> dict:
        self.root = root
        self.current = []
        self.features = set()
        start = time.monotonic()
        try:
            result = self.check(root)
            missing = None
        except Missing as stop:
            result = None
            missing = stop.family
        return {'features': sorted(self.features), 'missing': missing, 'result': result, 'root': root,
                'seconds': time.monotonic() - start}

    @override
    def unknown(self, reason: str):
        self.event('budget' if reason.startswith('budget:') else 'unknown', reason=reason)
        super().unknown(reason)

    @override
    def select(self, states: list[State], site: str) -> list[State]:
        before = len(self.merges)
        count = len(states)
        selected = super().select(states, site)
        self.event('select', site=site, **{'in': count, 'out': len(selected)})
        if len(self.merges) != before:
            self.feature('joins')
        return selected

    @override
    def function(self, fn: Function, state: State, args: list[Value], frame: str) -> tuple:
        summary = infer_parameter_return(fn) or infer_ordered_effects(fn)
        if (summary is not None and self.visits + len(fn.body) <= self.visit_budget
                and (isinstance(summary, OrderedEffects) or len(state.kind) <= REGION_LIMIT)):
            self.feature('summaries')
        return super().function(fn, state, args, frame)

    def callee(self, operand: object) -> Function | None:
        if getattr(operand, 'kind', None) != 'function' or not isinstance(operand.value, str):
            return None
        entries = self.functions.get(operand.value, [])
        return entries[0] if len(entries) == 1 else None

    @override
    def call(self, state: State, node: Instruction, args: list[Value], name: str | None, frame: str) -> list:
        entries = self.functions.get(name, []) if name else []
        if len(entries) == 1 and node.operands is not None:
            callee = entries[0]
            if node.result_type == 'mem.Allocator':
                self.feature('allocators')
            parameters = [arg for arg in callee.body if arg.tag == 'arg']
            callers = self.functions.get(self.active[-1], []) if self.active and len(parameters) == len(args) else []
            contract = structured_contract(callee, node.result_type, self.functions, caller=callers[0] if callers else None,
                                           call_site=CallSite(node.tag, node.origin) if node.origin is not None else None)
            if contract:
                family = effect_family(contract[1])
                if family is not None:
                    self.feature(family)
            elif name not in self.active and len(self.active) >= CALL_DEPTH:
                self.feature('call-depth')
        return super().call(state, node, args, name, frame)

    @override
    def enter_block(self, states: list[State], node: Instruction, frame: str, baseline: int) -> list[State]:
        self.current.append(int(node.number))
        try:
            self.feature(self.families.of(node.tag))
            return super().enter_block(states, node, frame, baseline)
        finally:
            self.current.pop()

    @override
    def instruction(self, state: State, node: Instruction, frame: str, baseline: int) -> list[State]:
        self.current.append(int(node.number))
        try:
            self.feature(self.families.of(node.tag))
            if node.tag == 'load' and (node.result_type or '').startswith('*const fn '):
                self.feature('dispatch')
            if node.tag in CALL_TAGS and node.operands and node.operands[0].kind == 'ref':
                self.feature('dispatch')
            if node.tag == 'sub_wrap' and (node.result_type or '').startswith('@Vector('):
                self.feature('vectors')
            outputs = super().instruction(state, node, frame, baseline)
            if node.tag == 'slice_ptr' and any(isinstance(getattr(output.env.get(node.number), 'constant', None), EmptySlicePointer)
                                               for output in outputs):
                self.feature('empty-slices')
            for output in outputs:
                if any(getattr(output, name) for name in UNPORTED_FIELDS):
                    self.feature('library-state')
                if self.trace >= 2:
                    self.event('state', digest=state_digest(output), flow=output.flow, loc=list(output.loc))
            return outputs
        finally:
            self.current.pop()

    @override
    def teardown(self, state: State, body: list[Instruction]) -> tuple[str, str] | None:
        pending = list(body)
        while pending:
            node = pending.pop()
            if node.tag in CALL_TAGS and node.operands:
                callee = self.callee(node.operands[0])
                contract = structured_contract(callee, node.result_type, self.functions) if callee is not None else None
                if contract and contract[1] in FREE_EFFECTS:
                    self.feature('allocators')
            for arm in node.arms:
                pending.extend(arm)
        return super().teardown(state, body)

    @override
    def value(self, state: State, operand: object) -> Value:
        if isinstance(getattr(operand, 'value', None), FunctionTable):
            self.feature('function-tables')
        return super().value(state, operand)

    @override
    def vector(self, state: State, node: Instruction, operands: tuple) -> Value:
        out = super().vector(state, node, operands)
        if type(out.constant) is int and not -2**63 <= out.constant < 2**63:
            self.feature('integers')
        return out

    @override
    def bind_result(self, state: State, number: str, out: Value) -> None:
        if len(state.kind) > REGION_LIMIT:
            self.feature('region-limit')
        super().bind_result(state, number, out)

    @override
    def loaded_empty_slice_pointer(self, state: State, node: Instruction, address: Value, origin: tuple) -> bool:
        self.feature('empty-slices')
        return super().loaded_empty_slice_pointer(state, node, address, origin)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export', type=Path, required=True)
    parser.add_argument('--families', type=Path, required=True, help='the output of ownership-checker families')
    parser.add_argument('--root', action='append', default=[])
    parser.add_argument('--all-roots', action='store_true')
    parser.add_argument('--shard', default='0/1', help='I/N: only the roots whose export position is I modulo N')
    parser.add_argument('--mode', choices=('default', 'strict'), default='default')
    parser.add_argument('--budget', type=int, default=2000000)
    parser.add_argument('--alternatives', type=int, default=ALTERNATIVES)
    parser.add_argument('--trace', type=int, choices=(0, 1, 2), default=0)
    args = parser.parse_args()
    if args.all_roots == bool(args.root):
        parser.error('give either --root or --all-roots')
    index, count = (int(part) for part in args.shard.split('/'))
    families = Families(json.loads(args.families.read_text()))
    functions, _ = read_export(args.export)
    roots = list(functions) if args.all_roots else args.root
    out = sys.stdout
    for position, root in enumerate(roots):
        if position % count != index:
            continue
        observer = Observer(functions, families, args.trace, out, strict=args.mode == 'strict',
                            budget=args.budget, alternatives=args.alternatives)
        out.write(text(observer.observe(root)) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
