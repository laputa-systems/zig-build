from collections import defaultdict
import re

if __package__:
    from .parser import Function, FunctionPointer, FunctionTable, Instruction, Operand, UNINTERPRETED_OPERAND_KINDS
else:
    from parser import Function, FunctionPointer, FunctionTable, Instruction, Operand, UNINTERPRETED_OPERAND_KINDS


def field_index(instruction: Instruction) -> int | None:
    match = re.fullmatch(r'struct_field_ptr_index_([0-9]{1,8})', instruction.tag)
    return int(match[1]) if match else None


class FunctionBody:
    def __init__(self, function: Function):
        self.definitions: dict[str, Instruction] = {}
        self.positions: dict[str, tuple[int, ...]] = {}
        self.uses: dict[str, list[tuple[Instruction, int]]] = defaultdict(list)
        self.parameters = [n.number for n in function.body if n.tag == 'arg']
        self.complete = True

        def visit(body: list[Instruction], prefix: tuple[int, ...]):
            for index, node in enumerate(body):
                position = (*prefix, index)
                if node.number in self.positions or node.operands is None:
                    self.complete = False
                    return
                self.positions[node.number] = position
                self.definitions[node.number] = node
                for i, op in enumerate(node.operands):
                    if op.kind in UNINTERPRETED_OPERAND_KINDS:
                        self.complete = False
                    if isinstance(op.value, tuple):
                        pending = list(op.value)
                        while pending:
                            nested = pending.pop()
                            if (nested.kind in UNINTERPRETED_OPERAND_KINDS and nested.kind != 'pointer'
                                    and not (nested.kind == 'unsupported' and nested.value == 'non-declaration address')):
                                self.complete = False
                            if isinstance(nested.value, tuple):
                                pending.extend(nested.value)
                            elif nested.kind == 'ref' and isinstance(nested.value, str):
                                self.uses[nested.value].append((node, -1))
                    elif op.kind == 'ref' and isinstance(op.value, str):
                        self.uses[op.value].append((node, i))
                for arm, children in enumerate(node.arms):
                    visit(children, (*position, arm))
        visit(function.body, ())

    def before(self, earlier: Instruction, later: Instruction) -> bool:
        if self.definitions.get(later.number) is not later:
            return False
        a = self.positions[earlier.number]
        b = self.positions[later.number]
        return len(a) <= len(b) and a[:-1] == b[:len(a) - 1] and a[-1] < b[len(a) - 1]

    def source(self, use: Instruction, index: int = 0) -> Instruction | None:
        if use.operands and index < len(use.operands):
            operand = use.operands[index]
            if operand.kind == 'ref' and isinstance(operand.value, str):
                node = self.definitions.get(operand.value)
                if node and self.before(node, use):
                    return node
        return None

    def private_store(self, read: Instruction) -> tuple[Instruction, str, int | None] | None:
        address = self.source(read)
        if address is None or not read.result_type:
            return None
        field = field_index(address)
        cast = self.source(address) if field is not None else address
        if cast is None or cast.tag != 'ptr_cast' or not cast.result_type:
            return None
        slot = self.source(cast)
        if slot is None or slot.tag != 'alloc' or not slot.result_type or not slot.result_type.startswith('*'):
            return None
        stored_type = slot.result_type[1:]
        if cast.result_type != '*const ' + stored_type:
            return None
        if field is None and stored_type != read.result_type:
            return None
        if field is not None and address.result_type != '*const ' + read.result_type:
            return None
        writers = [n for n, i in self.uses[slot.number] if i == 0 and n.tag in ('store', 'store_safe')]
        if len(writers) != 1 or len(self.uses[slot.number]) != 2 or not self.before(writers[0], read):
            return None
        for use, i in self.uses[cast.number]:
            if i != 0:
                return None
            if use.tag == 'load' and use.result_type == stored_type:
                continue
            if field_index(use) is None or any(n.tag != 'load' or j != 0 for n, j in self.uses[use.number]):
                return None
        return writers[0], stored_type, field


class TableDispatch:
    def __init__(self, functions: dict[str, list[Function]]):
        self.functions = functions
        self.bodies: dict[str, FunctionBody] = {}

    def body(self, name: str) -> FunctionBody:
        if name not in self.bodies:
            self.bodies[name] = FunctionBody(self.functions[name][0])
        return self.bodies[name]

    def returned_table(self, callee: Function, result_type: str, field: int | None) -> FunctionTable | None:
        if not callee.body or any(n.arms for n in callee.body):
            return None
        ret = callee.body[-1]
        if not ret.operands or len(ret.operands) != 1:
            return None
        if field is None:
            if ret.tag not in ('ret_safe', 'ret') or any(n.tag not in ('dbg_stmt', 'save_err_return_trace_index')
                                                        or n.operands != () for n in callee.body[:-1]):
                return None
            value = ret.operands[0].value
            return value if isinstance(value, FunctionTable) and value.pointer_type == result_type else None
        body = self.body(callee.name)
        slot = body.source(ret)
        if sum(n.tag == 'ret_ptr' for n in callee.body) != 1 or any(n.tag == 'ret_load' for n in callee.body[:-1]):
            return None
        if (not body.complete or ret.tag != 'ret_load' or slot is None or slot.tag != 'ret_ptr'
                or slot.result_type != '*' + result_type):
            return None
        if any(n.tag not in ('arg', 'ret_ptr', 'ptr_cast', 'store', 'store_safe', 'ret_load', 'dbg_stmt',
                            'dbg_var_ptr', 'dbg_var_val', 'save_err_return_trace_index') and field_index(n) is None
               for n in callee.body):
            return None
        stores = {n.number for n in callee.body if n.tag in ('store', 'store_safe')}
        last_store = next((n for n in reversed(callee.body) if n.number in stores), None)
        table = None
        for projection, i in body.uses[slot.number]:
            if projection is ret:
                continue
            index = field_index(projection)
            if i != 0 or index is None:
                return None
            writes = body.uses[projection.number]
            if len(writes) != 1:
                return None
            store, dest = writes[0]
            if (dest != 0 or store.tag not in ('store', 'store_safe') or not store.operands
                    or len(store.operands) != 2 or not body.before(projection, store) or not body.before(store, ret)):
                return None
            stores.discard(store.number)
            if index == field:
                if store is not last_store:
                    return None
                value = store.operands[1].value
                if table is not None or not isinstance(value, FunctionTable) or projection.result_type != '*' + value.pointer_type:
                    return None
                table = value
        return None if stores else table

    def known_table(self, frames: list[str], calls: list[Instruction], before: Instruction,
                    operand: Operand, result_type: str) -> FunctionTable | None:
        depth = len(frames) - 1
        field = None
        for _ in range(64):
            if isinstance(operand.value, FunctionTable):
                return operand.value if field is None and operand.value.pointer_type == result_type else None
            body = self.body(frames[depth])
            if not body.complete or operand.kind != 'ref' or not isinstance(operand.value, str):
                return None
            node = body.definitions.get(operand.value)
            if node is None or node.result_type != result_type or not body.before(node, before):
                return None
            if node.tag == 'call' and node.operands:
                target = node.operands[0]
                if target.kind == 'function' and isinstance(target.value, str):
                    functions = self.functions.get(target.value, [])
                    if len(functions) == 1:
                        return self.returned_table(functions[0], result_type, field)
                return None
            if node.tag == 'arg' and depth and node.number in body.parameters:
                index = (node.parameter_index if node.parameter_index is not None else body.parameters.index(node.number)) + 1
                before = calls[depth - 1]
                if not before.operands or index >= len(before.operands):
                    return None
                operand = before.operands[index]
                depth -= 1
            elif node.tag == 'load':
                stored = body.private_store(node)
                if stored is None:
                    return None
                before, result_type, projection = stored
                if not before.operands or len(before.operands) != 2 or (projection is not None and field is not None):
                    return None
                if projection is not None:
                    field = projection
                operand = before.operands[1]
            else:
                return None
        return None

    def callback(self, frames: list[str], calls: list[Instruction], load: Instruction) -> FunctionPointer | None:
        if not frames or not load.result_type or not load.result_type.startswith('*const fn '):
            return None
        body = self.body(frames[-1])
        projection = body.source(load)
        if not body.complete or projection is None or projection.result_type != '*const ' + load.result_type:
            return None
        index = field_index(projection)
        base = body.source(projection)
        if index is None or base is None or not base.result_type or not projection.operands:
            return None
        consumers = body.uses[load.number]
        if not consumers or any(n.tag != 'call' or i != 0 for n, i in consumers):
            return None
        table = self.known_table(frames, calls, projection, projection.operands[0], base.result_type)
        if table is None or table.pointer_type != base.result_type or index >= len(table.fields):
            return None
        target = table.fields[index]
        return target if target.pointer_type == load.result_type else None
