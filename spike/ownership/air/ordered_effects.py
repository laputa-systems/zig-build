from dataclasses import dataclass

if __package__:
    from .parser import Function, Instruction, Operand
else:
    from parser import Function, Instruction, Operand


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


@dataclass(frozen=True)
class OrderedEffects:
    parameters: tuple[Instruction, ...]
    effects: tuple[CallEffect | WriteEffect, ...]
    terminator: Instruction


def infer_ordered_effects(function: Function) -> OrderedEffects | None:
    if function.declaration is None or not function.body:
        return None
    *prefix, terminator = function.body
    if (terminator.tag not in ('ret', 'ret_safe') or terminator.arms
            or not terminator.operands or len(terminator.operands) != 1):
        return None
    parameters: list[Instruction] = []
    effects: list[CallEffect | WriteEffect] = []
    for node in prefix:
        if node.arms or node.operands is None:
            return None
        if not effects and node.tag == 'arg' and not node.operands:
            parameters.append(node)
            continue
        if node.source is None or any(operand.kind == 'unsupported' for operand in node.operands):
            return None
        if node.tag in ('store', 'store_safe') and len(node.operands) == 2:
            effects.append(WriteEffect(node, *node.operands))
        elif node.tag in ('call', 'call_never_tail', 'call_always_tail', 'call_never_inline') and node.operands:
            target = node.operands[0]
            if target.kind != 'function' or not isinstance(target.value, str) or node.result_type is None:
                return None
            effects.append(CallEffect(node, target.value, node.operands[1:]))
        else:
            return None
    return OrderedEffects(tuple(parameters), tuple(effects), terminator) if effects else None
