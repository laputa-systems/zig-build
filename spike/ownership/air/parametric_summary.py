from __future__ import annotations

import dataclasses
import operator
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from checker import Checker, Instruction, State, Token, Value


@dataclass(frozen=True)
class ArgRegion:
    index: int
    expected_path: tuple[tuple[str, int | str], ...] = ()


@dataclass(frozen=True)
class LoadRegion:
    base: RegionExpr
    path_parts: tuple[tuple[str, Any], ...]
    expected_path: tuple[tuple[str, int | str], ...] = ()
    expected_constant: Any = None


type RegionExpr = str | ArgRegion | LoadRegion


@dataclass(frozen=True)
class SymArg:
    index: int
    field: int | None = None


@dataclass(frozen=True)
class SymIter:
    pass


@dataclass(frozen=True)
class SymConst:
    value: Any


@dataclass(frozen=True)
class SymLoad:
    region: RegionExpr
    path_parts: tuple[tuple[str, Any], ...]


@dataclass(frozen=True)
class SymWords:
    region: RegionExpr
    field: tuple[tuple[str, int | str], ...]
    capacity: int
    start: int
    length: int


@dataclass(frozen=True)
class SymUnary:
    tag: str
    operand: Expr
    bits: int = 64
    signed: bool = False
    extra: Any = None


@dataclass(frozen=True)
class SymBinary:
    tag: str
    left: Expr
    right: Expr
    bits: int = 64
    signed: bool = False
    extra: Any = None


@dataclass(frozen=True)
class SymSelect:
    mask: Expr
    left: Expr
    right: Expr


type Expr = SymArg | SymIter | SymConst | SymLoad | SymWords | SymUnary | SymBinary | SymSelect


@dataclass(frozen=True)
class SymPtr:
    region: RegionExpr
    path_parts: tuple[tuple[str, Any], ...]
    word_range: tuple[tuple[tuple[str, int | str], ...], int, Any, Any] | None = None


@dataclass(frozen=True)
class SymAgg:
    fields: tuple[Any, ...]


@dataclass(frozen=True)
class CheckGuard:
    expr: Expr
    expected: int | bool


@dataclass(frozen=True)
class CheckMem:
    region: RegionExpr
    path_parts: tuple[tuple[str, Any], ...]
    expected: Any
    keep_origin: bool


@dataclass(frozen=True)
class CheckKinds:
    items: tuple[tuple[RegionExpr, str | None], ...]


@dataclass(frozen=True)
class CheckTokens:
    used: tuple[tuple[RegionExpr, tuple[tuple[str, int | str], ...], Any, str], ...]
    field_parents: tuple[tuple[RegionExpr, tuple[tuple[str, int | str], ...], Any, str], ...]


@dataclass(frozen=True)
class SymStore:
    region: RegionExpr
    path_parts: tuple[tuple[str, Any], ...]
    val_expr: Expr | None
    concrete_val: Any
    store_type: str | None
    word_write: tuple[tuple[tuple[str, int | str], ...], int, Any] | None
    borrow: Any
    identity: str


@dataclass(frozen=True)
class SymWordMemset:
    region: RegionExpr
    field: tuple[tuple[str, int | str], ...]
    capacity: int
    start_expr: Any
    length_expr: Any
    fill: int
    borrow: Any
    identity: str


@dataclass(frozen=True)
class SymArgVal:
    expr: Expr


@dataclass(frozen=True)
class SymPtrArg:
    region: RegionExpr
    path_parts: tuple[tuple[str, Any], ...]
    borrow: Any
    identity: str
    constant: Any


@dataclass(frozen=True)
class SymAggVal:
    fields: tuple[Any, ...]


@dataclass(frozen=True)
class SymCall:
    callee: str
    arg_specs: tuple[Any, ...]
    result_type: str | None


@dataclass(frozen=True)
class SymRangeLoop:
    start_expr: Expr
    bound_expr: Expr
    body_steps: tuple[Step, ...]


type Step = CheckGuard | CheckMem | CheckKinds | CheckTokens | SymStore | SymWordMemset | SymCall | SymRangeLoop


@dataclass(frozen=True)
class ReturnSpec:
    val_expr: Expr | None
    ptr_spec: SymPtrArg | None
    concrete_val: Any
    exit_kind: str


@dataclass(frozen=True)
class ParametricSummary:
    steps: tuple[Step, ...]
    result: ReturnSpec
    reached: frozenset[str]
    interpreted: frozenset[str]
    contracts: frozenset[str]
    contract_instances: frozenset[str]
    distinct_regions: tuple[RegionExpr, ...] = ()


def parse_int_type(type_name: str | None) -> tuple[int, bool] | None:
    if not type_name:
        return None
    if type_name == 'usize':
        return 64, False
    if type_name == 'isize':
        return 64, True
    m = re.fullmatch(r'([ui])([0-9]{1,4})', type_name)
    if not m:
        return None
    bits = int(m[2])
    return (bits, m[1] == 'i') if 0 < bits <= 4096 else None


def parse_vec_type(type_name: str | None) -> tuple[int, int] | None:
    if not type_name:
        return None
    m = re.fullmatch(r'@Vector\(([1-9][0-9]{0,3}), u([0-9]{1,4})\)', type_name)
    if not m:
        return None
    return int(m[1]), int(m[2])


def _int_bounds(bits: int, signed: bool) -> tuple[int, int]:
    if signed:
        half = 1 << (bits - 1)
        return -half, half - 1
    return 0, (1 << bits) - 1


def _is_expr(obj: Any) -> bool:
    return isinstance(obj, (SymArg, SymIter, SymConst, SymLoad, SymWords, SymUnary, SymBinary, SymSelect))


def eval_path(path_parts: tuple[tuple[str, Any], ...], args: list[Any], state: State,
              load_cell_fn: Any, iter_val: int | None, reg_cache: dict[RegionExpr, str]) -> tuple[tuple[str, int | str], ...] | None:
    out: list[tuple[str, int | str]] = []
    for kind, part in path_parts:
        if _is_expr(part):
            ev = eval_expr(part, args, state, load_cell_fn, iter_val, reg_cache)
            if type(ev) is not int or ev < 0:
                return None
            out.append((kind, ev))
        else:
            out.append((kind, part))
    return tuple(out)


def eval_region(reg: RegionExpr, args: list[Any], state: State, load_cell_fn: Any,
                iter_val: int | None, reg_cache: dict[RegionExpr, str]) -> str | None:
    if isinstance(reg, str):
        return reg
    cached = reg_cache.get(reg)
    if cached is not None:
        return cached
    if isinstance(reg, ArgRegion):
        if reg.index >= len(args):
            return None
        v = args[reg.index]
        if v.poison or v.initialization != 'definite' or len(v.tokens) != 1:
            return None
        tok, = v.tokens
        if tok.path != reg.expected_path or tok.region in state.status or tok.region in state.uncertain:
            return None
        reg_cache[reg] = tok.region
        return tok.region
    if isinstance(reg, LoadRegion):
        base = eval_region(reg.base, args, state, load_cell_fn, iter_val, reg_cache)
        if base is None or base in state.status or base in state.uncertain:
            return None
        path = eval_path(reg.path_parts, args, state, load_cell_fn, iter_val, reg_cache)
        if path is None:
            return None
        v = load_cell_fn(state.memory, base, path)
        if v.poison or v.initialization != 'definite' or len(v.tokens) != 1:
            return None
        if reg.expected_constant is not None and v.constant != reg.expected_constant:
            return None
        tok, = v.tokens
        if tok.path != reg.expected_path or tok.region in state.status or tok.region in state.uncertain:
            return None
        reg_cache[reg] = tok.region
        return tok.region
    return None


def eval_expr(expr: Expr, args: list[Any], state: State, load_cell_fn: Any,
              iter_val: int | None = None, reg_cache: dict[RegionExpr, str] | None = None) -> Any:
    if reg_cache is None:
        reg_cache = {}
    if isinstance(expr, SymConst):
        return expr.value
    if isinstance(expr, SymIter):
        return iter_val
    if isinstance(expr, SymArg):
        if expr.index >= len(args):
            return None
        v = args[expr.index]
        if expr.field is not None:
            if expr.field >= len(v.fields):
                return None
            v = v.fields[expr.field]
        if v.poison or v.initialization != 'definite' or v.tokens or v.fields or type(v.constant) not in (int, bool):
            return None
        return v.constant
    if isinstance(expr, SymLoad):
        region = eval_region(expr.region, args, state, load_cell_fn, iter_val, reg_cache)
        if region is None or region in state.status or region in state.uncertain:
            return None
        path = eval_path(expr.path_parts, args, state, load_cell_fn, iter_val, reg_cache)
        if path is None:
            return None
        v = load_cell_fn(state.memory, region, path)
        if v.poison or v.initialization != 'definite' or v.tokens or v.fields or type(v.constant) not in (int, bool):
            return None
        return v.constant
    if isinstance(expr, SymWords):
        region = eval_region(expr.region, args, state, load_cell_fn, iter_val, reg_cache)
        if region is None or region in state.status or region in state.uncertain:
            return None
        saved = state.word_contents.get(region)
        if not saved or saved[0] != expr.field or len(saved[1]) != expr.capacity:
            return None
        words = saved[1][expr.start:expr.start + expr.length]
        if any(w is None for w in words):
            return None
        return words
    if isinstance(expr, SymUnary):
        val = eval_expr(expr.operand, args, state, load_cell_fn, iter_val, reg_cache)
        if val is None:
            return None
        tag = expr.tag
        if tag in ('bool_not', 'not'):
            return (not val) if type(val) is bool else None
        if tag == 'int_from_bool':
            return int(val) if type(val) is bool else None
        if tag == 'is_non_null':
            return True if type(val) is int else (val if type(val) is bool else None)
        if tag == 'is_null':
            return False if type(val) is int else ((not val) if type(val) is bool else None)
        if tag in ('optional_payload', 'wrap_optional'):
            return val
        if tag == 'splat':
            if type(val) is not int or not 0 <= val < (1 << expr.bits):
                return None
            return (val,) * expr.extra
        if tag == 'reduce_add':
            if type(val) is not tuple:
                return None
            return sum(val) % (1 << expr.bits)
        if tag == 'clz':
            if type(val) is not int or val < 0:
                return None
            return expr.bits - val.bit_length() if val else expr.bits
        if tag == 'ctz':
            if type(val) is not int or val < 0:
                return None
            return (val & -val).bit_length() - 1 if val else expr.bits
        if tag == 'byte_swap':
            if type(val) is not int or val < 0 or expr.bits % 8:
                return None
            return int.from_bytes(val.to_bytes(expr.bits // 8, 'little'), 'big')
        if tag == 'trunc':
            if type(val) is not int:
                return None
            mask = (1 << expr.bits) - 1
            out = val & mask
            if expr.signed and out >= (1 << (expr.bits - 1)):
                out -= 1 << expr.bits
            return out
        if tag in ('int_cast', 'int_cast_safe', 'intcast', 'bit_cast', 'bit_cast_safe'):
            if type(val) is not int:
                return None
            lo, hi = _int_bounds(expr.bits, expr.signed)
            return val if lo <= val <= hi else None
        return None
    if isinstance(expr, SymBinary):
        left = eval_expr(expr.left, args, state, load_cell_fn, iter_val, reg_cache)
        if left is None:
            return None
        right = eval_expr(expr.right, args, state, load_cell_fn, iter_val, reg_cache)
        if right is None:
            return None
        tag = expr.tag
        if tag == 'cmp_vector':
            if type(left) is not tuple or type(right) is not tuple or len(left) != len(right):
                return None
            cmp_fn = {'lt': operator.lt, 'lte': operator.le, 'eq': operator.eq,
                      'neq': operator.ne, 'gt': operator.gt, 'gte': operator.ge}.get(expr.extra)
            if cmp_fn is None:
                return None
            return tuple(cmp_fn(a, b) for a, b in zip(left, right))
        if tag == 'vec_sub_wrap':
            if type(left) is not tuple or type(right) is not tuple or len(left) != len(right):
                return None
            mod = 1 << expr.bits
            return tuple((a - b) % mod for a, b in zip(left, right))
        if tag in ('cmp_eq', 'cmp_neq', 'cmp_lt', 'cmp_lte', 'cmp_gt', 'cmp_gte'):
            if type(left) is not int or type(right) is not int:
                return None
            cmp_fn = {'cmp_eq': operator.eq, 'cmp_neq': operator.ne, 'cmp_lt': operator.lt,
                      'cmp_lte': operator.le, 'cmp_gt': operator.gt, 'cmp_gte': operator.ge}[tag]
            return cmp_fn(left, right)
        if type(left) is bool and type(right) is bool and tag in ('bit_and', 'bit_or', 'xor'):
            return {'bit_and': operator.and_, 'bit_or': operator.or_, 'xor': operator.xor}[tag](left, right)
        if type(left) is not int or type(right) is not int:
            return None
        lo, hi = _int_bounds(expr.bits, expr.signed)
        if tag in ('add', 'add_safe'):
            res = left + right
            return res if lo <= res <= hi else None
        if tag in ('sub', 'sub_safe'):
            res = left - right
            return res if lo <= res <= hi else None
        if tag in ('mul', 'mul_safe'):
            res = left * right
            return res if lo <= res <= hi else None
        if tag == 'add_wrap':
            mod = 1 << expr.bits
            res = (left + right) % mod
            return res - mod if expr.signed and res >= (1 << (expr.bits - 1)) else res
        if tag == 'sub_wrap':
            mod = 1 << expr.bits
            res = (left - right) % mod
            return res - mod if expr.signed and res >= (1 << (expr.bits - 1)) else res
        if tag == 'div_trunc':
            if right <= 0 or left < 0 or expr.signed:
                return None
            return left // right
        if tag in ('rem', 'mod'):
            if right <= 0 or left < 0 or expr.signed:
                return None
            return left % right
        if tag in ('shl', 'shl_exact'):
            if right < 0 or right >= expr.bits:
                return None
            res = (left << right) & ((1 << expr.bits) - 1) if not expr.signed else (left << right)
            return res if lo <= res <= hi else None
        if tag == 'shr':
            if right < 0 or right >= expr.bits:
                return None
            return left >> right
        if tag == 'bit_and':
            return left & right
        if tag == 'bit_or':
            return left | right
        if tag == 'xor':
            return left ^ right
        if tag == 'min':
            return min(left, right)
        if tag == 'max':
            return max(left, right)
        return None
    if isinstance(expr, SymSelect):
        mask = eval_expr(expr.mask, args, state, load_cell_fn, iter_val, reg_cache)
        left = eval_expr(expr.left, args, state, load_cell_fn, iter_val, reg_cache)
        right = eval_expr(expr.right, args, state, load_cell_fn, iter_val, reg_cache)
        if type(mask) is not tuple or type(left) is not tuple or type(right) is not tuple:
            return None
        if not (len(mask) == len(left) == len(right)):
            return None
        return tuple(a if m else b for m, a, b in zip(mask, left, right))
    return None


class ParametricRecorder:
    def __init__(self, root_frame: str, entry_regions: frozenset[str], args: list[Any],
                 region_map: dict[str, RegionExpr] | None = None):
        self.root_frame = root_frame
        self.entry_regions = entry_regions
        self.disqualified = False
        self.steps: list[Step] = []
        self.sym_env: dict[tuple[str, str], Any] = {}
        self.sym_mem: dict[tuple[str, tuple[tuple[str, int | str], ...]], Any] = {}
        self.mem_checked: set[tuple[str, tuple[tuple[str, int | str], ...]]] = set()
        self.written_entry_cells: set[tuple[str, tuple[tuple[str, int | str], ...]]] = set()
        self.read_kinds: dict[str, str | None] = {}
        self.used_tokens: set[Any] = set()
        self.field_parent_tokens: set[Any] = set()
        self.region_map: dict[str, RegionExpr] = dict(region_map) if region_map else {}
        self.in_store = False
        self.op_count = 0
        self.return_sym: Any = None
        self.pending_arg_syms: list[list[Any]] = []
        root_syms: list[Any] = []
        for idx, arg in enumerate(args):
            if (not arg.poison and arg.initialization == 'definite' and not arg.tokens and not arg.fields
                    and type(arg.constant) in (int, bool)):
                root_syms.append(SymArg(idx))
            elif (not arg.poison and arg.initialization == 'definite' and not arg.tokens and arg.fields
                  and all(not f.poison and f.initialization == 'definite' and not f.tokens and not f.fields
                          for f in arg.fields)):
                fields = tuple(SymArg(idx, j) if type(f.constant) in (int, bool) else None for j, f in enumerate(arg.fields))
                root_syms.append(SymAgg(fields) if any(x is not None for x in fields) else None)
            elif (not arg.poison and arg.initialization == 'definite' and len(arg.tokens) == 1 and not arg.fields):
                tok, = arg.tokens
                if tok.region in entry_regions and tok.region.startswith('heap:') and not any(i == '?' for _, i in tok.path):
                    self.region_map.setdefault(tok.region, ArgRegion(idx, tok.path))
                    root_syms.append(SymPtr(self.region_map[tok.region], tok.path))
                else:
                    root_syms.append(None)
            else:
                root_syms.append(None)
        self.pending_arg_syms.append(root_syms)

    def region_expr(self, region: str) -> RegionExpr:
        return self.region_map.get(region, region)

    def flush_checks(self) -> None:
        if self.read_kinds:
            items = tuple(sorted(((self.region_expr(r), k) for r, k in self.read_kinds.items()), key=lambda x: repr(x[0])))
            self.steps.append(CheckKinds(items))
            self.read_kinds.clear()
        if self.used_tokens or self.field_parent_tokens:
            used = tuple(sorted(
                ((self.region_expr(t.region), t.path, t.borrow, t.identity) for t in self.used_tokens),
                key=lambda x: (repr(x[0]), str(x[1]), str(x[2]), x[3]),
            ))
            fps = tuple(sorted(
                ((self.region_expr(t.region), t.path, t.borrow, t.identity) for t in self.field_parent_tokens),
                key=lambda x: (repr(x[0]), str(x[1]), str(x[2]), x[3]),
            ))
            self.steps.append(CheckTokens(used, fps))
            self.used_tokens.clear()
            self.field_parent_tokens.clear()

    def record_use(self, state: State, value: Value, write: bool) -> None:
        if self.disqualified:
            return
        if value.poison or value.initialization != 'definite' or not value.tokens:
            self.disqualified = True
            return
        for token in value.tokens:
            if token.region not in self.entry_regions:
                continue
            kind = state.kind.get(token.region)
            if kind == 'param' or (write and kind == 'const') or token.region in state.status or token.region in state.uncertain:
                self.disqualified = True
                return
            self.read_kinds[token.region] = kind
            self.used_tokens.add(token)

    def record_field_parent(self, token: Token) -> None:
        if self.disqualified or token.region not in self.entry_regions:
            return
        self.field_parent_tokens.add(token)

    def record_entry_mem_guard(self, region: str, path: tuple[tuple[str, int | str], ...], value: Value, keep_origin: bool) -> None:
        if self.disqualified or region not in self.entry_regions:
            return
        cell = (region, path)
        if cell in self.written_entry_cells or cell in self.mem_checked:
            return
        if region.endswith('#summary') or any(idx == '?' for _, idx in path):
            self.disqualified = True
            return
        if any(t.region in self.region_map for t in value.tokens) or any(t.region in self.region_map for f in value.fields for t in f.tokens):
            self.disqualified = True
            return
        self.mem_checked.add(cell)
        stored = value if keep_origin else dataclasses.replace(value, origin=None)
        self.steps.append(CheckMem(self.region_expr(region), path, stored, keep_origin))

    def record_guard(self, expr: Expr, expected: int | bool) -> None:
        if self.disqualified:
            return
        self.steps.append(CheckGuard(expr, expected))

    def invalidate_entry_mem(self) -> None:
        for cell in [c for c in self.sym_mem if c[0] in self.entry_regions]:
            del self.sym_mem[cell]
        self.mem_checked.clear()
        self.written_entry_cells.clear()


def _sym_of_operand(recorder: ParametricRecorder, checker: Checker, state: State, operand: Any, frame: str) -> Any:
    if operand.kind == 'ref' and isinstance(operand.value, str):
        sym = recorder.sym_env.get((frame, operand.value))
        if sym is not None:
            return sym
    val = checker.value(state, operand)
    if (not val.poison and val.initialization == 'definite' and not val.tokens and not val.fields
            and type(val.constant) in (int, bool)):
        return SymConst(val.constant)
    if (not val.poison and val.initialization == 'definite' and not val.tokens and val.fields
            and all(not f.poison and f.initialization == 'definite' and not f.tokens and not f.fields
                    and type(f.constant) in (int, bool) for f in val.fields)):
        return SymConst(tuple(f.constant for f in val.fields))
    return None


def _has_sym(recorder: ParametricRecorder, operands: tuple[Any, ...], frame: str) -> bool:
    return any(op.kind == 'ref' and isinstance(op.value, str) and (frame, op.value) in recorder.sym_env for op in operands)


def record_instruction(recorder: ParametricRecorder, checker: Checker, state: State, node: Instruction,
                       operands: tuple[Any, ...], out: Value, frame: str, word_range_cls: type) -> None:
    if recorder.disqualified or node.operands is None:
        return
    recorder.op_count += 1
    if recorder.op_count > PARAM_MAX_OPS:
        recorder.disqualified = True
        return
    tag = node.tag
    key = (frame, node.number)
    if tag == 'load':
        if not operands:
            return
        addr = checker.value(state, operands[0])
        addr_sym = recorder.sym_env.get((frame, operands[0].value)) if operands[0].kind == 'ref' else None
        if addr.poison or addr.initialization != 'definite' or len(addr.tokens) != 1:
            recorder.disqualified = True
            return
        tok, = addr.tokens
        cell = (tok.region, tok.path)
        has_sym_idx = isinstance(addr_sym, SymPtr) and any(_is_expr(p) for _, p in addr_sym.path_parts)
        if not has_sym_idx and cell in recorder.sym_mem:
            sym = recorder.sym_mem[cell]
            if sym is not None:
                recorder.sym_env[key] = sym
            return
        if tok.region in recorder.entry_regions:
            src_reg = addr_sym.region if isinstance(addr_sym, SymPtr) else recorder.region_expr(tok.region)
            src_path = addr_sym.path_parts if isinstance(addr_sym, SymPtr) else tok.path
            view = addr.constant
            if not has_sym_idx and isinstance(view, word_range_cls) and node.result_type == f'[{view.length}]u16':
                recorder.sym_env[key] = SymWords(src_reg, view.field, view.capacity, view.start, view.length)
                return
            if (not out.poison and out.initialization == 'definite' and len(out.tokens) == 1 and not out.fields):
                out_tok, = out.tokens
                if out_tok.region in recorder.entry_regions and out_tok.region.startswith('heap:') and not any(i == '?' for _, i in out_tok.path):
                    from checker import ProjectedField
                    exp_const = out.constant if isinstance(out.constant, ProjectedField) else None
                    lr = LoadRegion(src_reg, src_path, out_tok.path, exp_const)
                    recorder.region_map.setdefault(out_tok.region, lr)
                    recorder.sym_env[key] = SymPtr(recorder.region_map[out_tok.region], out_tok.path)
                    return
            if (not out.poison and out.initialization == 'definite' and not out.tokens and not out.fields
                    and type(out.constant) in (int, bool)):
                recorder.sym_env[key] = SymLoad(src_reg, src_path)
                return
            if (not out.poison and out.initialization == 'definite' and not out.tokens and out.fields
                    and all(not f.poison and f.initialization == 'definite' and not f.tokens and not f.fields
                            for f in out.fields)):
                fields = tuple(SymLoad(src_reg, src_path + (('field', i),)) if type(f.constant) in (int, bool) else None
                               for i, f in enumerate(out.fields))
                if any(x is not None for x in fields):
                    recorder.sym_env[key] = SymAgg(fields)
                    return
            if has_sym_idx:
                if len(addr_sym.path_parts) != len(tok.path):
                    recorder.disqualified = True
                    return
                for (_, sym_part), (_, conc_part) in zip(addr_sym.path_parts, tok.path):
                    if _is_expr(sym_part):
                        if type(conc_part) is not int:
                            recorder.disqualified = True
                            return
                        recorder.record_guard(sym_part, conc_part)
            from checker import load_cell
            recorder.record_entry_mem_guard(tok.region, tok.path, load_cell(state.memory, tok.region, tok.path), False)
        return
    if tag in ('store', 'store_safe'):
        if len(operands) < 2:
            return
        addr = checker.value(state, operands[0])
        val = checker.value(state, operands[1])
        addr_sym = recorder.sym_env.get((frame, operands[0].value)) if operands[0].kind == 'ref' else None
        val_sym = recorder.sym_env.get((frame, operands[1].value)) if operands[1].kind == 'ref' else None
        if addr.poison or addr.initialization != 'definite' or len(addr.tokens) != 1:
            recorder.disqualified = True
            return
        tok, = addr.tokens
        if tok.region.endswith('#summary') or any(idx == '?' for _, idx in tok.path):
            recorder.disqualified = True
            return
        if tok.region not in recorder.entry_regions:
            if isinstance(val_sym, SymAgg):
                recorder.sym_mem[(tok.region, tok.path)] = val_sym
                for i, fs in enumerate(val_sym.fields):
                    if fs is not None:
                        recorder.sym_mem[(tok.region, tok.path + (('field', i),))] = fs
                    else:
                        recorder.sym_mem.pop((tok.region, tok.path + (('field', i),)), None)
            elif val_sym is not None:
                recorder.sym_mem[(tok.region, tok.path)] = val_sym
            else:
                recorder.sym_mem.pop((tok.region, tok.path), None)
            return
        if any(t.region not in recorder.entry_regions for t in val.tokens):
            recorder.disqualified = True
            return
        if any(t.region not in recorder.entry_regions for f in val.fields for t in f.tokens):
            recorder.disqualified = True
            return
        dst_reg = addr_sym.region if isinstance(addr_sym, SymPtr) else recorder.region_expr(tok.region)
        path_parts = addr_sym.path_parts if isinstance(addr_sym, SymPtr) else tok.path
        has_sym_idx = isinstance(addr_sym, SymPtr) and any(_is_expr(p) for _, p in addr_sym.path_parts)
        store_type = checker.source_type(operands[1])
        if store_type and checker.source_type(operands[0]) != '*' + store_type:
            store_type = None
        word_write = None
        if checker.source_type(operands[0]) == '*u16' and isinstance(addr.constant, word_range_cls) and addr.constant.length == 1:
            if isinstance(addr_sym, SymPtr) and addr_sym.word_range is not None:
                word_write = (addr_sym.word_range[0], addr_sym.word_range[1], addr_sym.word_range[2])
            else:
                word_write = (addr.constant.field, addr.constant.capacity, addr.constant.start)
        recorder.flush_checks()
        if _is_expr(val_sym):
            recorder.steps.append(SymStore(dst_reg, path_parts, val_sym, None, store_type, word_write, tok.borrow, tok.identity))
            if not has_sym_idx:
                recorder.sym_mem[(tok.region, tok.path)] = val_sym
                recorder.written_entry_cells.add((tok.region, tok.path))
        elif isinstance(val_sym, SymAgg):
            recorder.disqualified = True
            return
        else:
            if (has_sym_idx and val_sym is not None) or any(t.region in recorder.region_map for t in val.tokens) or any(t.region in recorder.region_map for f in val.fields for t in f.tokens):
                recorder.disqualified = True
                return
            recorder.steps.append(SymStore(dst_reg, path_parts, None, val, store_type, word_write, tok.borrow, tok.identity))
            if not has_sym_idx:
                recorder.sym_mem.pop((tok.region, tok.path), None)
                recorder.written_entry_cells.add((tok.region, tok.path))
        return
    if tag in ('memset', 'memset_safe'):
        if len(operands) < 2:
            return
        dst = checker.value(state, operands[0])
        fill_val = checker.value(state, operands[1])
        dst_sym = recorder.sym_env.get((frame, operands[0].value)) if operands[0].kind == 'ref' else None
        if (isinstance(dst.constant, word_range_cls) and len(dst.tokens) == 1 and not dst.poison
                and dst.initialization == 'definite' and type(fill_val.constant) is int
                and 0 <= fill_val.constant <= 65535 and checker.source_type(operands[1]) == 'u16'):
            tok, = dst.tokens
            if tok.region in recorder.entry_regions:
                dst_reg = dst_sym.region if isinstance(dst_sym, SymPtr) else recorder.region_expr(tok.region)
                if isinstance(dst_sym, SymPtr) and dst_sym.word_range is not None and dst_sym.word_range[3] is not None:
                    field, cap, start_e, len_e = dst_sym.word_range
                else:
                    field, cap, start_e, len_e = dst.constant.field, dst.constant.capacity, dst.constant.start, dst.constant.length
                recorder.flush_checks()
                recorder.steps.append(SymWordMemset(dst_reg, field, cap, start_e, len_e, fill_val.constant, tok.borrow, tok.identity))
                return
        recorder.disqualified = True
        return
    if tag in ('ptr_cast', 'addrspace_cast', 'borrow', 'unwrap_errunion_payload', 'wrap_errunion_payload',
               'errunion_payload_ptr_set', 'unwrap_errunion_payload_ptr', 'optional_payload_ptr', 'optional_payload_ptr_set'):
        if operands and operands[-1].kind == 'ref':
            sym = recorder.sym_env.get((frame, operands[-1].value))
            if sym is not None:
                recorder.sym_env[key] = sym
        return
    if tag in ('optional_payload', 'wrap_optional'):
        if operands and operands[-1].kind == 'ref':
            sym = recorder.sym_env.get((frame, operands[-1].value))
            if _is_expr(sym):
                recorder.sym_env[key] = SymUnary(tag, sym)
            elif sym is not None:
                recorder.sym_env[key] = sym
        return
    if tag == 'ptr_elem_ptr':
        if len(operands) >= 2:
            base = checker.value(state, operands[0])
            base_sym = recorder.sym_env.get((frame, operands[0].value)) if operands[0].kind == 'ref' else None
            idx_sym = recorder.sym_env.get((frame, operands[1].value)) if operands[1].kind == 'ref' else None
            if (isinstance(base_sym, SymPtr) or _is_expr(idx_sym)) and len(base.tokens) == 1 and not base.poison:
                tok, = base.tokens
                base_reg = base_sym.region if isinstance(base_sym, SymPtr) else recorder.region_expr(tok.region)
                base_parts = base_sym.path_parts if isinstance(base_sym, SymPtr) else tok.path
                idx_val = checker.value(state, operands[1])
                idx_part = idx_sym if _is_expr(idx_sym) else idx_val.constant
                if idx_part is not None:
                    wr = None
                    if isinstance(out.constant, word_range_cls) and out.constant.length == 1:
                        wr = (out.constant.field, out.constant.capacity, idx_part, 1)
                    recorder.sym_env[key] = SymPtr(base_reg, base_parts + (('elem', idx_part),), wr)
        return
    if tag == 'ptr_add':
        if len(operands) >= 2 and isinstance(out.constant, word_range_cls):
            base = checker.value(state, operands[0])
            base_sym = recorder.sym_env.get((frame, operands[0].value)) if operands[0].kind == 'ref' else None
            idx_sym = recorder.sym_env.get((frame, operands[1].value)) if operands[1].kind == 'ref' else None
            if (isinstance(base_sym, SymPtr) or _is_expr(idx_sym)) and len(base.tokens) == 1 and not base.poison:
                tok, = base.tokens
                base_reg = base_sym.region if isinstance(base_sym, SymPtr) else recorder.region_expr(tok.region)
                start_e = idx_sym if _is_expr(idx_sym) else out.constant.start
                recorder.sym_env[key] = SymPtr(base_reg, tok.path, (out.constant.field, out.constant.capacity, start_e, None))
        return
    if tag == 'slice':
        if len(operands) >= 2 and isinstance(out.constant, word_range_cls):
            base_sym = recorder.sym_env.get((frame, operands[0].value)) if operands[0].kind == 'ref' else None
            len_sym = recorder.sym_env.get((frame, operands[1].value)) if operands[1].kind == 'ref' else None
            if isinstance(base_sym, SymPtr) and base_sym.word_range is not None:
                field, cap, start_e, _ = base_sym.word_range
                len_e = len_sym if _is_expr(len_sym) else out.constant.length
                recorder.sym_env[key] = SymPtr(base_sym.region, base_sym.path_parts, (field, cap, start_e, len_e))
        return
    if tag == 'field_parent_ptr':
        if operands and operands[0].kind == 'ref' and len(out.tokens) == 1 and not out.poison:
            base_sym = recorder.sym_env.get((frame, operands[0].value))
            if isinstance(base_sym, SymPtr) and base_sym.path_parts:
                recorder.sym_env[key] = SymPtr(base_sym.region, base_sym.path_parts[:-1])
        return
    if tag.startswith('struct_field_ptr'):
        if operands and operands[0].kind == 'ref':
            base_sym = recorder.sym_env.get((frame, operands[0].value))
            if isinstance(base_sym, SymPtr):
                if tag.startswith('struct_field_ptr_index_'):
                    fidx = int(tag.rsplit('_', 1)[1])
                elif len(operands) >= 2 and type(operands[1].value) is int:
                    fidx = operands[1].value
                else:
                    recorder.disqualified = True
                    return
                recorder.sym_env[key] = SymPtr(base_sym.region, base_sym.path_parts + (('field', fidx),))
        return
    if tag == 'aggregate_init':
        if _has_sym(recorder, operands, frame):
            fields = tuple(recorder.sym_env.get((frame, op.value)) if op.kind == 'ref' else None for op in operands)
            recorder.sym_env[key] = SymAgg(fields)
        return
    if tag in ('struct_field_val', 'agg_field_val'):
        if len(operands) >= 2 and operands[0].kind == 'ref':
            base_sym = recorder.sym_env.get((frame, operands[0].value))
            if isinstance(base_sym, SymAgg) and type(operands[1].value) is int and operands[1].value < len(base_sym.fields):
                fs = base_sym.fields[operands[1].value]
                if fs is not None:
                    recorder.sym_env[key] = fs
        return
    if not _has_sym(recorder, operands, frame):
        return
    if tag == 'array_to_vector':
        if operands and operands[0].kind == 'ref':
            sym = recorder.sym_env.get((frame, operands[0].value))
            if _is_expr(sym):
                recorder.sym_env[key] = sym
        return
    if tag == 'splat':
        vec = parse_vec_type(node.result_type)
        op_s = _sym_of_operand(recorder, checker, state, operands[0], frame) if operands else None
        if vec and _is_expr(op_s):
            recorder.sym_env[key] = SymUnary('splat', op_s, bits=vec[1], extra=vec[0])
        return
    if tag == 'reduce':
        vec = parse_vec_type(checker.source_type(operands[0])) if operands else None
        op_s = _sym_of_operand(recorder, checker, state, operands[0], frame) if operands else None
        if vec and node.vector_operation == 'Add' and _is_expr(op_s):
            recorder.sym_env[key] = SymUnary('reduce_add', op_s, bits=vec[1])
        return
    if tag == 'select' and len(operands) == 3:
        m = _sym_of_operand(recorder, checker, state, operands[0], frame)
        l = _sym_of_operand(recorder, checker, state, operands[1], frame)
        r = _sym_of_operand(recorder, checker, state, operands[2], frame)
        if _is_expr(m) and _is_expr(l) and _is_expr(r):
            recorder.sym_env[key] = SymSelect(m, l, r)
        return
    if tag == 'cmp_vector' and len(operands) == 2:
        l = _sym_of_operand(recorder, checker, state, operands[0], frame)
        r = _sym_of_operand(recorder, checker, state, operands[1], frame)
        if _is_expr(l) and _is_expr(r):
            recorder.sym_env[key] = SymBinary('cmp_vector', l, r, extra=node.vector_operation)
        return
    if tag == 'sub_wrap' and len(operands) == 2:
        vec = parse_vec_type(node.result_type)
        l = _sym_of_operand(recorder, checker, state, operands[0], frame)
        r = _sym_of_operand(recorder, checker, state, operands[1], frame)
        if vec and _is_expr(l) and _is_expr(r):
            recorder.sym_env[key] = SymBinary('vec_sub_wrap', l, r, bits=vec[1])
            return
    if tag in ('bool_not', 'not', 'int_from_bool', 'is_non_null', 'is_null') and operands:
        op_s = _sym_of_operand(recorder, checker, state, operands[-1], frame)
        if _is_expr(op_s):
            recorder.sym_env[key] = SymUnary(tag, op_s)
        return
    if tag in ('clz', 'ctz', 'byte_swap') and operands:
        src_t = parse_int_type(checker.source_type(operands[0]))
        op_s = _sym_of_operand(recorder, checker, state, operands[0], frame)
        if src_t and _is_expr(op_s):
            recorder.sym_env[key] = SymUnary(tag, op_s, bits=src_t[0], signed=src_t[1])
        return
    if tag in ('int_cast', 'int_cast_safe', 'intcast', 'trunc', 'bit_cast', 'bit_cast_safe') and operands:
        dst_t = parse_int_type(node.result_type)
        op_s = _sym_of_operand(recorder, checker, state, operands[-1], frame)
        if dst_t and _is_expr(op_s):
            recorder.sym_env[key] = SymUnary(tag, op_s, bits=dst_t[0], signed=dst_t[1])
        return
    if tag in ('add', 'add_safe', 'add_wrap', 'sub', 'sub_safe', 'sub_wrap', 'mul', 'mul_safe',
               'div_trunc', 'rem', 'mod', 'shl', 'shl_exact', 'shr', 'xor', 'bit_and', 'bit_or',
               'min', 'max', 'cmp_eq', 'cmp_neq', 'cmp_lt', 'cmp_lte', 'cmp_gt', 'cmp_gte') and len(operands) == 2:
        l = _sym_of_operand(recorder, checker, state, operands[0], frame)
        r = _sym_of_operand(recorder, checker, state, operands[1], frame)
        if _is_expr(l) and _is_expr(r):
            dst_t = parse_int_type(node.result_type) or parse_int_type(checker.source_type(operands[0])) or (64, False)
            recorder.sym_env[key] = SymBinary(tag, l, r, bits=dst_t[0], signed=dst_t[1])
        return


def _eval_arg_spec(spec: Any, args: list[Any], state: State, load_cell_fn: Any, value_cls: type,
                   token_cls: type, agg_fn: Any, iter_val: int | None, reg_cache: dict[RegionExpr, str]) -> Any:
    if isinstance(spec, SymArgVal):
        v = eval_expr(spec.expr, args, state, load_cell_fn, iter_val, reg_cache)
        return None if v is None else value_cls(constant=v)
    if isinstance(spec, SymPtrArg):
        region = eval_region(spec.region, args, state, load_cell_fn, iter_val, reg_cache)
        if region is None:
            return None
        path = eval_path(spec.path_parts, args, state, load_cell_fn, iter_val, reg_cache)
        if path is None:
            return None
        return value_cls(frozenset({token_cls(region, path, spec.borrow, spec.identity)}), constant=spec.constant)
    if isinstance(spec, SymAggVal):
        fields = []
        for item in spec.fields:
            if isinstance(item, (SymArgVal, SymPtrArg)):
                v = _eval_arg_spec(item, args, state, load_cell_fn, value_cls, token_cls, agg_fn, iter_val, reg_cache)
                if v is None:
                    return None
                fields.append(v)
            else:
                fields.append(item)
        return agg_fn(tuple(fields))
    return spec


def _replay_steps(checker: Checker, candidate: State, node: Instruction, args: list[Value], frame: str,
                  steps: tuple[Step, ...], before_v: int, before_u: int, before_r: int,
                  iter_val: int | None, reg_cache: dict[RegionExpr, str]) -> tuple[State, int] | None:
    from checker import Token, Value, WordRange, aggregate, load_cell, write_cell

    visits_needed = 0
    for step in steps:
        if isinstance(step, CheckGuard):
            val = eval_expr(step.expr, args, candidate, load_cell, iter_val, reg_cache)
            if val != step.expected:
                return None
        elif isinstance(step, CheckMem):
            region = eval_region(step.region, args, candidate, load_cell, iter_val, reg_cache)
            if region is None:
                return None
            path = eval_path(step.path_parts, args, candidate, load_cell, iter_val, reg_cache)
            if path is None:
                return None
            actual = load_cell(candidate.memory, region, path)
            if not step.keep_origin:
                actual = dataclasses.replace(actual, origin=None)
            if actual != step.expected:
                return None
        elif isinstance(step, CheckKinds):
            for reg_expr, expected_kind in step.items:
                region = eval_region(reg_expr, args, candidate, load_cell, iter_val, reg_cache)
                if region is None or candidate.kind.get(region) != expected_kind or region in candidate.status or region in candidate.uncertain:
                    return None
        elif isinstance(step, CheckTokens):
            for reg_expr, tpath, tborrow, tident in step.field_parents:
                region = eval_region(reg_expr, args, candidate, load_cell, iter_val, reg_cache)
                if region is None or region in candidate.status or region in candidate.uncertain:
                    return None
                tok = Token(region, tpath, tborrow, tident)
                if tok in candidate.suspended:
                    return None
            for reg_expr, tpath, tborrow, tident in step.used:
                region = eval_region(reg_expr, args, candidate, load_cell, iter_val, reg_cache)
                if region is None or region in candidate.status or region in candidate.uncertain:
                    return None
                if checker.strict and Token(region, tpath, tborrow, tident) in candidate.suspended:
                    return None
        elif isinstance(step, SymStore):
            region = eval_region(step.region, args, candidate, load_cell, iter_val, reg_cache)
            if region is None or region in candidate.status or region in candidate.uncertain or candidate.kind.get(region) in ('const', 'param'):
                return None
            path = eval_path(step.path_parts, args, candidate, load_cell, iter_val, reg_cache)
            if path is None:
                return None
            if step.val_expr is not None:
                ev = eval_expr(step.val_expr, args, candidate, load_cell, iter_val, reg_cache)
                if ev is None:
                    return None
                val = Value(constant=ev)
            else:
                val = step.concrete_val
            wr_const = None
            if step.word_write is not None:
                wfield, wcap, wstart = step.word_write
                if _is_expr(wstart):
                    wstart = eval_expr(wstart, args, candidate, load_cell, iter_val, reg_cache)
                    if type(wstart) is not int or not 0 <= wstart < wcap:
                        return None
                wr_const = WordRange(wfield, wcap, wstart, 1)
            addr = Value(frozenset({Token(region, path, step.borrow, step.identity)}), constant=wr_const)
            word_upd = checker.word_write(candidate, addr, val) if wr_const is not None else None
            checker.memory_store(candidate, addr, val, store_type=step.store_type)
            if word_upd:
                candidate.word_contents[word_upd[0]] = (word_upd[1], word_upd[2])
            if len(checker.violations) != before_v or len(checker.unproven) != before_u or len(checker.requirements) != before_r:
                return None
            visits_needed += 1
        elif isinstance(step, SymWordMemset):
            region = eval_region(step.region, args, candidate, load_cell, iter_val, reg_cache)
            if region is None:
                return None
            start_v = eval_expr(step.start_expr, args, candidate, load_cell, iter_val, reg_cache) if _is_expr(step.start_expr) else step.start_expr
            len_v = eval_expr(step.length_expr, args, candidate, load_cell, iter_val, reg_cache) if _is_expr(step.length_expr) else step.length_expr
            if type(start_v) is not int or type(len_v) is not int or start_v < 0 or len_v < 0 or start_v + len_v > step.capacity:
                return None
            if len_v > 0:
                if region in candidate.status or region in candidate.uncertain:
                    return None
                view = WordRange(step.field, step.capacity, start_v, len_v)
                dst = Value(frozenset({Token(region, step.field, step.borrow, step.identity)}), constant=view)
                word_upd = checker.word_write(candidate, dst, Value(constant=step.fill))
                checker.invalidate_raw_storage(candidate, dst)
                checker.use(candidate, dst, write=True)
                if word_upd:
                    for idx in range(start_v, start_v + len_v):
                        cell = step.field + (('elem', idx),)
                        if (region, cell) in candidate.memory:
                            write_cell(candidate.memory, region, cell, Value())
                    candidate.word_contents[word_upd[0]] = (word_upd[1], word_upd[2])
                if len(checker.violations) != before_v or len(checker.unproven) != before_u or len(checker.requirements) != before_r:
                    return None
                visits_needed += 1
        elif isinstance(step, SymCall):
            call_args = []
            for spec in step.arg_specs:
                av = _eval_arg_spec(spec, args, candidate, load_cell, Value, Token, aggregate, iter_val, reg_cache)
                if av is None:
                    return None
                call_args.append(av)
            synth = dataclasses.replace(node, operands=(), result_type=step.result_type)
            outcomes = checker.call(candidate, synth, call_args, step.callee, frame)
            if (len(outcomes) != 1 or outcomes[0][1].exit_kind not in ('normal', 'success')
                    or len(checker.violations) != before_v or len(checker.unproven) != before_u
                    or len(checker.requirements) != before_r):
                return None
            candidate = outcomes[0][0]
        elif isinstance(step, SymRangeLoop):
            start_v = eval_expr(step.start_expr, args, candidate, load_cell, iter_val, reg_cache)
            bound_v = eval_expr(step.bound_expr, args, candidate, load_cell, iter_val, reg_cache)
            if type(start_v) is not int or type(bound_v) is not int or start_v < 0 or bound_v < start_v or bound_v - start_v > 64:
                return None
            for idx in range(start_v, bound_v):
                iter_cache = dict(reg_cache)
                sub = _replay_steps(checker, candidate, node, args, frame, step.body_steps,
                                    before_v, before_u, before_r, idx, iter_cache)
                if sub is None:
                    return None
                candidate, sub_v = sub
                visits_needed += sub_v
    return candidate, visits_needed


def replay_summary(checker: Checker, state: State, node: Instruction, args: list[Value], frame: str,
                   summary: ParametricSummary) -> list[tuple[State, Value]] | None:
    from checker import Value, clone_state, load_cell

    candidate = clone_state(state)
    before_v = len(checker.violations)
    before_u = len(checker.unproven)
    before_r = len(checker.requirements)
    reg_cache: dict[RegionExpr, str] = {}
    out = _replay_steps(checker, candidate, node, args, frame, summary.steps,
                        before_v, before_u, before_r, None, reg_cache)
    if out is None:
        return None
    candidate, visits_needed = out
    if len(summary.distinct_regions) > 1:
        resolved = [eval_region(r, args, state, load_cell, None, reg_cache) for r in summary.distinct_regions]
        if any(r is None for r in resolved) or len(set(resolved)) != len(resolved):
            return None
    for _ in range(max(1, visits_needed)):
        if not checker.visit():
            return []
    if summary.result.val_expr is not None:
        rv = eval_expr(summary.result.val_expr, args, candidate, load_cell, None, reg_cache)
        if rv is None:
            return None
        res_val = Value(constant=rv, exit_kind=summary.result.exit_kind)
    elif summary.result.ptr_spec is not None:
        from checker import Token
        ps = summary.result.ptr_spec
        reg = eval_region(ps.region, args, candidate, load_cell, None, reg_cache)
        if reg is None:
            return None
        path = eval_path(ps.path_parts, args, candidate, load_cell, None, reg_cache)
        if path is None:
            return None
        res_val = Value(frozenset({Token(reg, path, ps.borrow, ps.identity)}), constant=ps.constant, exit_kind=summary.result.exit_kind)
    else:
        res_val = summary.result.concrete_val
    checker.reached_instances.update(summary.reached)
    checker.interpreted_instances.update(summary.interpreted)
    checker.contracts.update(summary.contracts)
    checker.contract_instances.update(summary.contract_instances)
    checker.param_applications += 1
    return [(candidate, res_val)]


PARAM_CACHE_LIMIT = 8
PARAM_BUCKET_LIMIT = 64
PARAM_MAX_OPS = 3000
