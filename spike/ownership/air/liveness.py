from collections.abc import Callable, Iterable

if __package__:
    from .parser import Instruction
else:
    from parser import Instruction


def live_after(
    body: list[Instruction],
    uses: Callable[[Instruction], Iterable[str]],
    branch_target: Callable[[Instruction], str | None],
) -> dict[str, frozenset[str]]:
    nodes: dict[tuple[str, str], tuple[set[str], set[str], set[tuple[str, str]]]] = {}
    after: dict[str, tuple[str, str] | None] = {}
    seen: set[str] = set()
    structured: set[str] = set()

    def add(key, used=(), defined=(), successors=()):
        nodes[key] = (set(used), set(defined), set(successors))

    def build(sequence, continuation, targets, loop):
        entry = continuation
        for node in reversed(sequence):
            if node.number in seen:
                raise ValueError('duplicate instruction: ' + node.number)
            seen.add(node.number)
            key = ('instruction', node.number)
            used = set(uses(node))
            successors = set() if entry is None else {entry}
            after[node.number] = entry
            if node.tag in ('block', 'dbg_inline_block', 'loop', 'cond_br', 'switch_br', 'switch_dispatch', 'try', 'try_cold', 'try_ptr'):
                structured.add(node.number)
            if node.tag in ('block', 'dbg_inline_block', 'loop'):
                if len(node.arms) != 1:
                    raise ValueError('unsupported control: ' + node.tag)
                end = ('end', node.number)
                add(end, defined=(node.number,), successors=successors)
                nested_targets = dict(targets)
                nested_targets[node.number] = end
                nested_loop = loop
                if node.tag == 'loop':
                    nested_loop = (node.number, key)
                arm = build(node.arms[0], end, nested_targets, nested_loop)
                add(key, used, successors=() if arm is None else (arm,))
            elif node.tag in ('cond_br', 'switch_br', 'switch_dispatch'):
                if not node.arms or (node.tag == 'cond_br' and len(node.arms) != 2):
                    raise ValueError('unsupported control: ' + node.tag)
                arms = [build(arm, entry, targets, loop) for arm in node.arms]
                add(key, used, (node.number,), (arm for arm in arms if arm is not None))
            elif node.tag in ('try', 'try_cold', 'try_ptr'):
                if len(node.arms) != 1:
                    raise ValueError('unsupported control: ' + node.tag)
                success = ('success', node.number)
                add(success, defined=(node.number,), successors=successors)
                error = build(node.arms[0], entry, targets, loop)
                add(key, used, successors=(success,) if error is None else (success, error))
            elif node.tag in ('br', 'repeat'):
                target = branch_target(node)
                if node.tag == 'repeat':
                    if loop is None or (target is not None and target != loop[0]):
                        raise ValueError('unknown repeat target')
                    destination = loop[1]
                else:
                    if target not in targets:
                        raise ValueError('unknown branch target')
                    destination = targets[target]
                add(key, used, (node.number,), (destination,))
                after[node.number] = destination
            elif node.tag == 'arg':
                add(key, used, successors=successors)
            elif node.tag in ('ret', 'ret_safe', 'ret_load', 'unreach', 'trap'):
                if node.arms:
                    raise ValueError('unsupported control: ' + node.tag)
                add(key, used, (node.number,))
                after[node.number] = None
            else:
                if node.arms or node.tag in ('unparsed', 'loop_switch_br'):
                    raise ValueError('unsupported control: ' + node.tag)
                add(key, used, (node.number,), successors)
            entry = key
        return entry

    build(body, None, {}, None)
    before = {key: set() for key in nodes}
    changed = True
    while changed:
        changed = False
        for key, (used, defined, successors) in nodes.items():
            outgoing = set().union(*(before[successor] for successor in successors))
            incoming = used | (outgoing - defined)
            if incoming != before[key]:
                before[key] = incoming
                changed = True
    result = {}
    for number, continuation in after.items():
        key = ('instruction', number)
        if number in structured:
            result[number] = frozenset() if continuation is None else frozenset(before[continuation])
        else:
            result[number] = frozenset().union(*(before[successor] for successor in nodes[key][2]))
    return result
