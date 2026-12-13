from dataclasses import dataclass
import re
from typing import Literal

if __package__:
    from .parser import Function, Instruction, Operand, UNINTERPRETED_OPERAND_KINDS
else:
    from parser import Function, Instruction, Operand, UNINTERPRETED_OPERAND_KINDS


@dataclass(frozen=True)
class CallEffect:
    site: Instruction
    target: str
    arguments: tuple[Operand, ...]


@dataclass(frozen=True)
class WriteEffect:
    site: Instruction
    address: Operand
    value: Operand


type ArrayPointer = tuple[int, str, Literal['pointer']]


def array_pointer_type(name: str | None) -> ArrayPointer | None:
    match = re.fullmatch(r'\*(?:const )?\[([0-9]+)\](.+)', name or '')
    return (int(match[1]), match[2], 'pointer') if match else None


@dataclass(frozen=True)
class LocalSlot:
    site: Instruction
    array: ArrayPointer | None


@dataclass(frozen=True)
class PointerCast:
    site: Instruction
    source: Operand
    array: ArrayPointer | None


@dataclass(frozen=True)
class FieldPointer:
    site: Instruction
    base: Operand
    field: int


@dataclass(frozen=True)
class ReadEffect:
    site: Instruction
    address: Operand
    result_type: str


@dataclass(frozen=True)
class GuardedExit:
    site: Instruction
    branch: Instruction
    predicate: Operand
    returns_on_true: bool
    returned: Instruction
    continued: Instruction


def guarded_exit(block: Instruction) -> GuardedExit | None:
    if block.tag != 'block' or block.operands != () or len(block.arms) != 1 or len(block.arms[0]) != 1:
        return None
    branch, = block.arms[0]
    if (branch.tag != 'cond_br' or not branch.operands or len(branch.operands) != 1
            or branch.operands[0].kind in UNINTERPRETED_OPERAND_KINDS or len(branch.arms) != 2
            or any(len(arm) != 1 for arm in branch.arms)):
        return None
    first, second = (arm[0] for arm in branch.arms)
    for returned, continued in ((first, second), (second, first)):
        if (returned.tag in ('ret', 'ret_safe') and not returned.arms
                and returned.operands and len(returned.operands) == 1
                and continued.tag == 'br' and not continued.arms and continued.operands
                and len(continued.operands) == 2 and continued.operands[0] == Operand('ref', block.number)):
            return GuardedExit(block, branch, branch.operands[0], returned is first, returned, continued)
    return None


type Effect = CallEffect | WriteEffect | LocalSlot | PointerCast | FieldPointer | ReadEffect | GuardedExit


@dataclass(frozen=True)
class OrderedEffects:
    parameters: tuple[Instruction, ...]
    effects: tuple[Effect, ...]
    terminator: Instruction


def infer_ordered_effects(function: Function) -> OrderedEffects | None:
    if function.declaration is None or not function.body:
        return None
    *prefix, terminator = function.body
    if (terminator.tag not in ('ret', 'ret_safe') or terminator.arms
            or not terminator.operands or len(terminator.operands) != 1):
        return None
    parameters: list[Instruction] = []
    effects: list[Effect] = []
    types: dict[str, str | None] = {}
    for node in prefix:
        types[node.number] = node.result_type
        if node.arms:
            guard = guarded_exit(node)
            if guard is None:
                return None
            effects.append(guard)
            continue
        if node.operands is None:
            return None
        if not effects and node.tag == 'arg' and not node.operands:
            parameters.append(node)
            continue
        if node.source is None or any(operand.kind in UNINTERPRETED_OPERAND_KINDS for operand in node.operands):
            return None
        if node.tag in ('store', 'store_safe') and len(node.operands) == 2:
            effects.append(WriteEffect(node, *node.operands))
        elif node.tag == 'alloc' and not node.operands and node.result_type is not None:
            effects.append(LocalSlot(node, array_pointer_type(node.result_type)))
        elif node.tag == 'load' and len(node.operands) == 1 and node.operands[0].kind != 'type' and node.result_type is not None:
            effects.append(ReadEffect(node, node.operands[0], node.result_type))
        elif node.tag == 'ptr_cast' and len(node.operands) == 1 and node.result_type is not None:
            operand = node.operands[0]
            prior = types.get(operand.value) if operand.kind == 'ref' and isinstance(operand.value, str) else None
            if prior is None or not prior.startswith('*') or node.result_type not in (prior, '*const ' + prior[1:]):
                return None
            effects.append(PointerCast(node, operand, array_pointer_type(node.result_type)))
        elif (len(node.operands) == 1 and node.operands[0].kind != 'type' and node.result_type is not None
              and (field := re.fullmatch(r'struct_field_ptr_index_([0-9]+)', node.tag))):
            effects.append(FieldPointer(node, node.operands[0], int(field[1])))
        elif node.tag in ('call', 'call_never_tail', 'call_always_tail', 'call_never_inline') and node.operands:
            target = node.operands[0]
            if target.kind != 'function' or not isinstance(target.value, str) or node.result_type is None:
                return None
            effects.append(CallEffect(node, target.value, node.operands[1:]))
        else:
            return None
    return OrderedEffects(tuple(parameters), tuple(effects), terminator) if effects else None


@dataclass(frozen=True)
class IndexedUpdate:
    bound: Operand
    capacity: int
    effects: tuple[Instruction, ...]


def infer_indexed_update(loop: Instruction, live: dict[str, frozenset[str]]) -> IndexedUpdate | None:
    load, block, add, store, repeat = loop.arms[0]
    *casts, comparison, branch = block.arms[0]
    if (comparison.result_type != 'bool' or not comparison.operands or branch.switch_cases is not None
            or block.number in live[block.number] or {item.number for item in (*casts, comparison, branch)} & live[branch.number]
            or live[load.number] - live[branch.number] - {load.number}):
        return None
    bound = comparison.operands[1]
    if len(casts) == 2:
        if not casts[1].operands:
            return None
        bound = casts[1].operands[0]
    body = branch.arms[0]
    if not body or not void_break(body[-1], block):
        return None
    offsets = {load.number: 0}
    capacity = 1 << 64
    effects: list[Instruction] = []
    index = 0
    while index < len(body) - 1:
        item = body[index]
        inputs = item.operands
        if inputs is None or item.arms:
            return None
        if item.tag in ('cmp_lt', 'add_safe') and len(inputs) == 2:
            left, right = inputs
            if (left.kind != 'ref' or not isinstance(left.value, str) or left.value not in offsets
                    or right.kind != 'constant' or right.type_name != 'usize' or type(right.value) is not int
                    or not 0 <= right.value < 2**64):
                return None
            offset = offsets[left.value]
            if item.tag == 'cmp_lt':
                guard = body[index + 1]
                if (item.result_type != 'bool' or guard.tag != 'block' or guard.operands != ()
                        or len(guard.arms) != 1 or len(guard.arms[0]) != 1
                        or {item.number, guard.number} & live[guard.number]):
                    return None
                condition = guard.arms[0][0]
                previous = effects[-1] if effects else branch
                if (live[previous.number] - live[guard.number]
                        or condition.number in live[guard.number]
                        or condition.tag != 'cond_br' or condition.operands != (Operand('ref', item.number),)
                        or condition.switch_cases is not None or len(condition.arms) != 2
                        or len(condition.arms[0]) != 1 or not void_break(condition.arms[0][0], guard)):
                    return None
                capacity = min(capacity, right.value - offset)
                index += 2
                continue
            if item.result_type != 'usize':
                return None
            offsets[item.number] = offset + right.value
            capacity = min(capacity, 2**64 - offsets[item.number])
        elif item.tag not in ('load', 'store', 'store_safe', 'call', 'ptr_cast', 'int_cast', 'ptr_elem_ptr',
                              'struct_field_ptr') and not item.tag.startswith('struct_field_ptr_index_'):
            return None
        effects.append(item)
        index += 1
    if (not effects or effects[-1].tag not in ('store', 'store_safe')
            or not any(item.tag == 'ptr_elem_ptr' for item in effects) or capacity == 1 << 64):
        return None
    return IndexedUpdate(bound, capacity, (*effects, add, store, repeat))


def void_break(node: Instruction, target: Instruction) -> bool:
    return (node.tag == 'br' and not node.arms and target.result_type == 'void'
            and node.operands == (Operand('ref', target.number), Operand('constant', None, 'void')))
