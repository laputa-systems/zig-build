"""Builds the states of the join unit tests in checker/domain/join_test.zig
with the reference's own State and Value, applies the reference's
merge_states, widen_loop and normalize to them, and prints the state digest of
every result as JSON. The Zig tests build the same states and expect these
digests."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'air'))

from checker import Checker, State, Token, Value, merge_states, widen_loop

from state_digest import state_digest

FUNCTION = '1' * 64
PARAMETER = f'param:{FUNCTION}:0'
FILE = 'root:main.zig'


def stack(inst: int, generation: int) -> str:
    return f'stack:{FUNCTION}:{inst}#{generation}'


def site(inst: int) -> str:
    return f'stack:{FUNCTION}:{inst}'


def at(line: int, column: int) -> tuple[int, int, str]:
    return (line, column, FILE)


def merge_case() -> str:
    t1 = Token(stack(1, 1), (), at(3, 5))
    t2 = Token(stack(1, 2), (), at(5, 5))
    t3 = Token(stack(3, 1), (), at(6, 6))
    first = State()
    first.kind = {PARAMETER: 'param', stack(1, 1): 'stack', stack(3, 1): 'stack'}
    first.generation = {site(1): 1, site(3): 1}
    first.memory = {(stack(1, 1), ()): Value(constant=1), (PARAMETER, (('field', 0),)): Value(frozenset({t1}))}
    first.env = {'2': Value(frozenset({t1})), '4': Value(constant=True), '8': Value(poison=True)}
    first.status = {stack(3, 1): at(9, 1)}
    first.assumptions = {'4': True, '6': False}
    first.suspended = {t1: ('definite', at(4, 1))}
    first.result = Value(constant=7)
    second = State()
    second.kind = {PARAMETER: 'param', stack(1, 1): 'stack', stack(1, 2): 'stack', stack(3, 1): 'stack'}
    second.generation = {site(1): 2, site(3): 1}
    second.memory = {(stack(1, 1), ()): Value(constant=2), (stack(1, 2), ()): Value(poison=True)}
    second.env = {'2': Value(frozenset({t2})), '5': Value(), '8': Value(fields=(Value(frozenset({t3})),))}
    second.status = {stack(1, 1): at(6, 1), stack(1, 2): at(8, 1)}
    second.assumptions = {'4': True, '6': True}
    second.suspended = {t1: ('possible', at(7, 1))}
    second.byte_regions = {stack(1, 2)}
    second.result = Value(constant=8)
    third = State()
    third.kind = {PARAMETER: 'param', stack(1, 1): 'stack', stack(1, 3): 'stack'}
    third.generation = {site(1): 3}
    third.memory = {(stack(1, 1), ()): Value(constant=1)}
    third.env = {'5': Value(poison=True), '2': Value(frozenset({t1}))}
    third.status = {stack(1, 1): at(5, 2), stack(1, 3): at(2, 2)}
    third.merges = frozenset({'block:earlier'})
    return state_digest(merge_states([first, second, third], f'branch:{FUNCTION}:9'))


def widen_case() -> list[str]:
    first = State()
    second = State()
    first.memory = {(stack(1, 1), ()): Value(constant=1), (stack(1, 2), ()): Value(constant=3),
                    (stack(1, 3), ()): Value(constant=1), (stack(1, 4), ()): Value(constant=5)}
    second.memory = {(stack(1, 1), ()): Value(constant=2), (stack(1, 2), ()): Value(constant=3),
                     (stack(1, 3), ()): Value(poison=True)}
    widen_loop([first, second])
    return [state_digest(first), state_digest(second)]


def normalize_case() -> str:
    state = State()
    tokens = {generation: Token(stack(1, generation), (), at(10 + generation, 1)) for generation in (1, 2, 3, 4)}
    t12 = Token(stack(12, 1), (), at(20, 1))
    state.kind = {stack(1, generation): 'stack' for generation in (1, 2, 3, 4)} | {stack(12, 1): 'stack'}
    state.generation = {site(1): 4, site(12): 1}
    state.memory = {(stack(1, generation), ()): Value(constant=generation) for generation in (1, 2, 3, 4)}
    state.memory[(stack(12, 1), (('field', 0),))] = Value(frozenset({tokens[4], t12}))
    state.env = {'7': Value(frozenset({tokens[2]})), '8': Value(fields=(Value(frozenset({tokens[3]})),), origin=(stack(1, 3), ()))}
    state.status = {stack(1, 2): at(30, 1), stack(1, 4): at(31, 1)}
    state.uncertain = {stack(1, 4)}
    state.suspended = {tokens[1]: ('definite', at(32, 1)), tokens[2]: ('possible', at(33, 1))}
    state.byte_regions = {stack(1, 3)}
    state.result = Value(frozenset({tokens[1]}))
    Checker.normalize(None, state)
    return state_digest(state)


def main() -> int:
    print(json.dumps({'merge': merge_case(), 'widen': widen_case(), 'normalize': normalize_case()}, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
