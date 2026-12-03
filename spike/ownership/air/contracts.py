import hashlib
import json
from pathlib import Path
import re

if __package__:
    from .parser import Function, FunctionTable, Operand
    from .container_bindings import match_container_binding
else:
    from parser import Function, FunctionTable, Operand
    from container_bindings import match_container_binding

DECLARED_BARRIER = Path(__file__).resolve().parents[1] / 'contracts' / 'pointer-barrier.json'
POINTER_BARRIER = json.loads(DECLARED_BARRIER.read_bytes())


def declared_contract(function: Function, result_type: str | None,
                      parameters: tuple[str | None, ...]) -> tuple[str, str, str] | None:
    contract = POINTER_BARRIER
    binding = function.binding
    if (binding is None or function.declaration is None or function.unsupported_identity
            or function.declaration.rpartition('::')[0] != contract['source']
            or function.target != contract['target'] or binding.qualified_name != contract['qualified_name']
            or binding.declaration_sha256 != contract['declaration_sha256']
            or binding.signature not in contract['signatures'] or len(parameters) != 1
            or binding.signature != f'fn ({parameters[0]}) {result_type}'):
        return None
    if any(node.arms for node in function.body):
        return None
    body = [node for node in function.body if node.tag not in ('dbg_stmt', 'save_err_return_trace_index')]
    if [node.tag for node in body] != ['arg', 'alloc', 'store_safe', 'ptr_cast', 'assembly', 'ret_safe']:
        return None
    argument, slot, store, cast, _, ret = body
    if (argument.result_type is None or slot.result_type != '*' + argument.result_type
            or store.operands != (Operand('ref', slot.number), Operand('ref', argument.number))
            or cast.operands != (Operand('ref', slot.number),)
            or ret.operands != (Operand('constant', None, 'void'),)):
        return None
    return function.declaration, contract['effect'], contract['reason']


def contract_set_digest() -> str:
    directory = Path(__file__).parent
    sources = [directory / 'contracts.py', DECLARED_BARRIER, *sorted(path for path in directory.glob('*_bindings.py') if not path.name.startswith('test_'))]
    digest = hashlib.sha256()
    for source in sources:
        digest.update(source.name.encode() + b'\0' + hashlib.sha256(source.read_bytes()).digest())
    return digest.hexdigest()


BTREE_U32_MAP = r'btree\.map\.Custom\(u32,u32,btree\.map\.AutoContext\(u32\),\.\{ \.max = 31, \.width = null \}\)'

CONTRACTS = (
    (r'lang\.returnError', 'observe', 'error return trace bookkeeping'),
    (r'debug\.print(?:__func_\d+)?', 'print', 'stderr and writer internals'),
    (r"debug\.FullPanic\(\(function 'debug\.defaultPanic'\)\)\.\w+", 'panic', 'safety panic handler: formats its arguments and aborts'),
    (r'heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit', 'allocator-deinit', 'allocator internals'),
    (r'heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator', 'allocator-handle', 'allocator handle construction'),
    (r'heap\.ArenaAllocator\.allocator', 'allocator-handle', 'arena handle construction'),
    (r'heap\.ArenaAllocator\.init', 'arena-init', 'arena handle construction'),
    (r'mem\.Allocator\.create(?:__func_\d+)?', 'allocate-one', 'zero-size allocation branch'),
    (r'mem\.Allocator\.alloc(?:__func_\d+)?', 'allocate-many', 'zero-size allocation branch'),
    (r'mem\.Allocator\.destroy(?:__func_\d+)?', 'free-one', 'allocator vtable call'),
    (r'mem\.Allocator\.free(?:__func_\d+)?', 'free-many', 'allocator vtable call'),
    (r'heap\.ArenaAllocator\.reset', 'arena-reset', 'arena suballocation'),
    (r'heap\.ArenaAllocator\.deinit', 'arena-deinit', 'arena suballocation'),
    (r'mem\.doNotOptimizeAway(?:__func_\d+)?', 'observe', 'assembly implementation'),
    (r'array_list\.Aligned\(.*\)\.(?:ensureUnusedCapacity|ensureTotalCapacity|ensureTotalCapacityPrecise)', 'list-grow', 'storage moves through allocator remap and vtable calls'),
    (r'array_list\.Aligned\(.*\)\.append', 'list-append', 'storage moves through allocator remap and vtable calls'),
    (r'array_list\.Aligned\(.*\)\.addOne', 'list-add', 'storage moves through allocator remap and vtable calls'),
    (r'array_list\.Aligned\(.*\)\.appendAssumeCapacity', 'list-push', 'capacity precondition is asserted, not modelled'),
    (r'array_list\.Aligned\(.*\)\.addOneAssumeCapacity', 'list-slot', 'capacity precondition is asserted, not modelled'),
    (r'array_list\.Aligned\(.*\)\.pop', 'list-pop', 'length bookkeeping'),
    (r'array_list\.Aligned\(.*\)\.allocatedSlice', 'list-storage', 'capacity bookkeeping'),
    (r'array_list\.Aligned\(.*\)\.deinit', 'list-deinit', 'frees allocatedSlice through the allocator vtable'),
    (r'debug\.assert', 'observe', 'traps when false; no memory effect'),
    (r'math\.isPowerOfTwo(?:__func_\d+)?', 'observe', 'integer arithmetic only'),
    (r'hash_map\.StringContext\.(?:hash|eql)', 'reads', 'reads the bytes of its string arguments'),
    (r'swiss\.map\.Custom\(.*StringContext.*\)\.get', 'swiss-get', 'reads the key and stored key bytes; no ownership effect'),
    (r'swiss\.map\.Custom\(.*StringContext.*\)\.put', 'swiss-put', 'retains a borrowed key descriptor; table growth does not free key payloads'),
    (r'swiss\.map\.Custom\(.*StringContext.*\)\.deinit', 'swiss-deinit', 'frees table storage without reading or freeing key payloads'),
    (BTREE_U32_MAP + r'\.put', 'btree-put', 'creates the first leaf in an empty tree'),
    (BTREE_U32_MAP + r'\.getPtr', 'btree-get', 'returns an interior pointer to the matching value in the single leaf'),
    (BTREE_U32_MAP + r'\.clearAndFree', 'btree-clear', 'frees the single leaf when no stability guard remains'),
)


SQLITE_CONTRACTS = (
    (r'root\.Connection\.openMemory', 'sqlite-open', 'opens an unshared in-memory connection without a diagnostic output'),
    (r'root\.Connection\.prepare', 'sqlite-prepare', 'reads the SQL and creates a statement tied to the connection'),
    (r'root\.Connection\.close', 'sqlite-close', 'releases a connection with no outstanding statements'),
    (r'root\.Statement\.step', 'sqlite-step', 'replaces the current row on success, completion, and error'),
    (r'root\.Statement\.reset', 'sqlite-reset', 'invalidates the current row and keeps the statement'),
    (r'root\.Statement\.finalize', 'sqlite-finalize', 'invalidates the statement and its current row'),
    (r'root\.Statement\.parameterName', 'sqlite-parameter-name', 'borrows parameter metadata from the statement'),
    (r'root\.Row\.column', 'sqlite-column', 'borrows the payload in the text and blob cases'),
)


def match(name: str, *, sqlite: bool = False) -> tuple[str, str, str] | None:
    for pattern, effect, reason in (CONTRACTS + SQLITE_CONTRACTS if sqlite else CONTRACTS):
        if re.fullmatch(pattern, name):
            return pattern, effect, reason
    return None


ALLOCATOR_SOURCE = '25099a1aaed1fe80b811e1eaedf8c3e2059a3fe7b6c29db868a68da3085b7997'
ARENA_SOURCE = '5058be0a88a7a4d66513c5b07e005fd5fed98efb2fbfa36b4a5181e96817ddbb'
DEBUG_SOURCE = '98e84c2194011077e8b8156cb3b2cb7b310a08dd34f396ee3654c102796e8f59'
PANIC_MESSAGE_LENGTHS = {'std:debug.zig::@8186': len('switch on corrupt value'),
                         'std:debug.zig::@6283': len('attempt to use null value'),
                         'std:debug.zig::@8814': len('source and destination arguments have non-equal lengths'),
                         'std:debug.zig::@8995': len('@memcpy arguments alias')}
BTREE_SOURCE = '46b10944b6b7616c8b824fad7b87b66cb09cbc446d7846ba4a65756daedab8ce'
INTERN_SOURCE = '2cd20fe3cd195aea3c9a34ee474a8f49112de9ab2118b6a50ff5ac5c2ff311eb'
SWISS_SOURCE = '49f007fdea945f586362e2b6b41523eb24cac11b28c7380890429cdd25cfb4c0'
ARRAY_LIST_SOURCE = '28680fc88fffc34d890244196532193b7e66f909ed05e4d9f02d889ad60c29ef'


def intern_list_contract(caller: str | None, caller_digest: str | None, declaration: str | None,
                         digest: str | None, result: str | None, parameters: tuple[str | None, ...]) -> tuple[str, str, str] | None:
    if caller_digest != INTERN_SOURCE or digest != ARRAY_LIST_SOURCE or declaration is None:
        return None
    names = '*array_list.Aligned([]const u8,null)'
    chunks = '*array_list.Aligned(intern.Pool.Chunk,null)'
    bindings = {
        ('dep/stdx:intern.zig::@2599', 'std:array_list.zig::@64321', (names, 'mem.Allocator', 'usize'), 'error{OutOfMemory}!void'): 'intern-names-grow',
        ('dep/stdx:intern.zig::@2599', 'std:array_list.zig::@48102', (names, '[]const u8'), 'void'): 'intern-names-push',
        ('dep/stdx:intern.zig::@2599', 'std:array_list.zig::@70367', (names,), '?[]const u8'): 'intern-names-pop',
        ('dep/stdx:intern.zig::@3975', 'std:array_list.zig::@47740', (chunks, 'mem.Allocator', 'intern.Pool.Chunk'), 'error{OutOfMemory}!void'): 'intern-chunks-append',
        ('dep/stdx:intern.zig::@3667', 'std:array_list.zig::@31869', (names, 'mem.Allocator'), 'void'): 'intern-names-deinit',
        ('dep/stdx:intern.zig::@3667', 'std:array_list.zig::@31869', (chunks, 'mem.Allocator'), 'void'): 'intern-chunks-deinit',
    }
    effect = bindings.get((caller, declaration, parameters, result))
    return (declaration, effect, 'reviewed intern pool list lifetime effect') if effect is not None else None


def intern_table_contract(caller: str | None, caller_digest: str | None, declaration: str | None,
                         digest: str | None, result: str | None, parameters: tuple[str | None, ...]) -> tuple[str, str, str] | None:
    if caller_digest != INTERN_SOURCE or digest != SWISS_SOURCE or declaration is None:
        return None
    table = 'swiss.map.Custom(hash_map.StringContext,[]const u8,u32)'
    if caller in ('dep/stdx:intern.zig::@2599', 'dep/stdx:intern.zig::@3346') and declaration == 'dep/stdx:swiss/map.zig::@14353':
        if parameters == ('*const ' + table, '[]const u8') and result == '?u32':
            return declaration, 'swiss-get', 'intern lookup reads the input and retained string keys'
    if caller == 'dep/stdx:intern.zig::@2599' and declaration == 'dep/stdx:swiss/map.zig::@15024':
        if parameters == ('*' + table, 'mem.Allocator', '[]const u8', 'u32') and result == 'error{OutOfMemory}!void':
            return declaration, 'swiss-put', 'intern insertion retains the borrowed key descriptor'
    if caller == 'dep/stdx:intern.zig::@3667' and declaration == 'dep/stdx:swiss/map.zig::@18688':
        if parameters == ('*' + table, 'mem.Allocator') and result == 'void':
            return declaration, 'swiss-deinit', 'intern teardown frees the table and invalidates the map'
    return None
BTREE_RECEIVER = 'btree.map.Custom(u32,u32,btree.map.AutoContext(u32),.{ .max = 31, .width = null })'
SQLITE_SOURCE = 'f4a6e57a3719244a790aa44578d643fe09c3f7ec842740b54631ae959dc61203'
DEBUG_ALLOCATOR_SOURCE = '1027468a57f27fe15aa3b8ab254d66fc5d5e29af72ba7779a74906ac4c47220f'


DEBUG_ALLOCATOR_RECEIVER, RETAINED_DEBUG_ALLOCATOR_RECEIVER = (
    '*heap.debug_allocator.DebugAllocator(.{ .stack_trace_frames = 6, .enable_memory_limit = false, '
    f'.safety = true, .thread_safe = true, .never_unmap = {retain}, .retain_metadata = {retain}, '
    '.verbose_log = false, .backing_allocator_zeroes = true, .resize_stack_traces = false, '
    '.canary = 10534666094765928719, .page_size = 131072 })'
    for retain in ('false', 'true')
)


PAGE_ALLOCATOR_SOURCE = 'fe80ca3b6d575caa6066965b23953b10e469bd06f540ca30eca4d89fd8573f0e'
PAGE_TABLE = 'std:heap/PageAllocator.zig::@406'


def has_reviewed_page_table(functions: dict[str, list[Function]]) -> bool:
    digests = {fn.source_digest for entries in functions.values() for fn in entries
               if (fn.declaration or '').startswith('std:heap/PageAllocator.zig::')}
    return digests == {PAGE_ALLOCATOR_SOURCE}


def reviewed_debug_table(functions: dict[str, list[Function]], table: FunctionTable, receiver_type: str) -> bool:
    methods = (
        ('alloc', 31987, 'fn (*anyopaque, usize, mem.Alignment, usize) ?[*]u8'),
        ('resize', 37078, 'fn (*anyopaque, []u8, mem.Alignment, usize, usize) bool'),
        ('remap', 37916, 'fn (*anyopaque, []u8, mem.Alignment, usize, usize) ?[*]u8'),
        ('free', 38772, 'fn (*anyopaque, []u8, mem.Alignment, usize) void'),
    )
    return reviewed_allocator_table(functions, table, receiver_type.removeprefix('*'), DEBUG_ALLOCATOR_SOURCE,
                                    'std:heap/debug_allocator.zig', methods)


def reviewed_allocator_table(functions: dict[str, list[Function]], table: FunctionTable, owner: str, digest: str,
                             source: str, methods: tuple[tuple[str, int, str], ...]) -> bool:
    if table.pointer_type != '*const mem.Allocator.VTable' or len(table.fields) != len(methods):
        return False
    for pointer, (method, offset, signature) in zip(table.fields, methods):
        targets = functions.get(pointer.target, [])
        if len(targets) != 1:
            return False
        target = targets[0]
        if (target.source_digest != digest or target.binding is None
                or target.binding.qualified_name != owner + '.' + method
                or target.declaration != f'{source}::@{offset}'
                or target.binding.signature != signature or pointer.pointer_type != '*const ' + signature):
            return False
    return True


def initializes_reviewed_backing(functions: dict[str, list[Function]], value: Operand, slot_type: str | None) -> bool:
    if (slot_type not in (DEBUG_ALLOCATOR_RECEIVER, RETAINED_DEBUG_ALLOCATOR_RECEIVER)
            or slot_type != '*' + (value.type_name or '') or value.kind != 'aggregate'
            or not isinstance(value.value, tuple) or not value.value):
        return False
    backing = value.value[0]
    if (backing.kind != 'aggregate' or backing.type_name != 'mem.Allocator' or not isinstance(backing.value, tuple)
            or len(backing.value) != 2 or backing.value[0] != Operand('undefined', None, '*anyopaque')):
        return False
    table = backing.value[1]
    if table.type_name != '*const mem.Allocator.VTable':
        return False
    if isinstance(table.value, FunctionTable):
        methods = (
            ('alloc', 6715, 'fn (*anyopaque, usize, mem.Alignment, usize) ?[*]u8'),
            ('resize', 6878, 'fn (*anyopaque, []u8, mem.Alignment, usize, usize) bool'),
            ('remap', 7098, 'fn (*anyopaque, []u8, mem.Alignment, usize, usize) ?[*]u8'),
            ('free', 7310, 'fn (*anyopaque, []u8, mem.Alignment, usize) void'),
        )
        return table.value.declaration == PAGE_TABLE and reviewed_allocator_table(
            functions, table.value, 'heap.PageAllocator', PAGE_ALLOCATOR_SOURCE, 'std:heap/PageAllocator.zig', methods)

    return table.kind == 'static_address' and table.value == PAGE_TABLE



def match_declaration(declaration: str | None, source_digest: str | None,
                      result_type: str | None, parameters: tuple[str | None, ...], *, sqlite: bool = False, print_safe: bool = False, reviewed_fixtures: bool = False, generated_error_return: bool = False) -> tuple[str, str, str] | None:
    if declaration is None or result_type is None:
        return None
    if (generated_error_return and declaration == 'std:lang.zig::@46745'
            and source_digest == '80b809ddaf742757bed5913b82094b5f79569acff886cdfcdabc526fe085dde1'
            and not parameters and result_type == 'void'):
        return declaration, 'observe', 'compiler records the return address in its error trace'
    if source_digest == BTREE_SOURCE:
        tree = BTREE_RECEIVER
        put_result = '@typeInfo(@typeInfo(@TypeOf(' + tree + '.put)).@"fn".return_type.?).error_union.error_set!void'
        bindings = {
            13535: (('*const ' + tree, 'u32'), '?*u32', 'btree-get'),
            17098: (('*' + tree, 'mem.Allocator', 'u32', 'u32'), put_result, 'btree-put'),
            19603: (('*' + tree, 'mem.Allocator'), 'void', 'btree-clear'),
        }
        for offset, (expected_parameters, expected_result, effect) in bindings.items():
            if (declaration == f'dep/stdx:btree/map.zig::@{offset}' and parameters == expected_parameters
                    and result_type == expected_result):
                return declaration, effect, 'reviewed single-leaf B-tree lifetime effect'
    if sqlite and source_digest == SQLITE_SOURCE:
        error = ('error{Abort,Auth,Busy,Canceled,CantOpen,Constraint,Corrupt,DeadlineExceeded,Format,Full,'
                 'Internal,Interrupted,IoFailed,Locked,Mismatch,Misuse,NoLargeFiles,NotADatabase,NotFound,'
                 'OutOfMemory,Permission,Protocol,Range,ReadOnly,Schema,Sql,TooBig,Unexpected}')
        open_error = ('error{Abort,Auth,Busy,Canceled,CantOpen,Constraint,Corrupt,DeadlineExceeded,Format,Full,'
                      'Internal,Interrupted,InvalidPath,IoFailed,JournalModeRefused,Locked,Mismatch,Misuse,'
                      'NoLargeFiles,NotADatabase,NotFound,OutOfMemory,Permission,Protocol,Range,ReadOnly,Schema,'
                      'Sql,TooBig,Unexpected,UnsupportedMode}')
        prepare_error = ('error{Abort,Auth,Busy,Canceled,CantOpen,Constraint,Corrupt,DeadlineExceeded,EmptyStatement,'
                         'Format,Full,Internal,Interrupted,IoFailed,Locked,Mismatch,Misuse,MultipleStatements,'
                         'NoLargeFiles,NotADatabase,NotFound,OutOfMemory,Permission,Protocol,Range,ReadOnly,Schema,'
                         'Sql,StatementTooLong,TooBig,Unexpected}')
        bindings = {
            6554: (('root.OpenOptions',), open_error + '!root.Connection', 'sqlite-open'),
            8816: (('*root.Connection',), 'error{StatementsOutstanding}!void', 'sqlite-close'),
            10563: (('*root.Connection', '[]const u8'), prepare_error + '!root.Statement', 'sqlite-prepare'),
            17928: (('*root.Statement',), 'void', 'sqlite-finalize'),
            18320: (('*const root.Statement', 'usize'), '?[]const u8', 'sqlite-parameter-name'),
            20081: (('*root.Statement',), 'void', 'sqlite-reset'),
            20388: (('*root.Statement',), error + '!?root.Row', 'sqlite-step'),
            21559: (('root.Row', 'usize'), error + '!root.Value', 'sqlite-column'),
        }
        for offset, (expected_parameters, expected_result, effect) in bindings.items():
            if (declaration == f'dep/sqlite:root.zig::@{offset}' and parameters == expected_parameters
                    and result_type == expected_result):
                return declaration, effect, 'reviewed SQLite lifetime effect'
    if print_safe and source_digest == DEBUG_SOURCE and declaration == 'std:debug.zig::@13485' and result_type == 'void':
        if parameters in ((), ('struct { u8 }',)):
            return declaration, 'print', 'reviewed default debug output with scalar arguments'
        if parameters == ('struct { []const u8 }',):
            return declaration, 'print-bytes', 'reviewed default debug output reads its byte slice'
    container = match_container_binding(declaration, source_digest, result_type, parameters, array_list_u8=reviewed_fixtures)
    if container is not None:
        return container
    if source_digest == ALLOCATOR_SOURCE:
        if (declaration == 'std:mem/Allocator.zig::@6009' and parameters == ('mem.Allocator',)
                and result_type == 'error{OutOfMemory}!*u8'):
            return declaration, 'allocate-one', 'reviewed allocator vtable allocation for u8'
        if (declaration == 'std:mem/Allocator.zig::@7141' and parameters == ('mem.Allocator', '*u8')
                and result_type == 'void'):
            return declaration, 'free-one', 'reviewed allocator vtable destruction for u8'
    if source_digest == ARENA_SOURCE:
        bindings = {
            1050: (('*heap.ArenaAllocator',), 'mem.Allocator', 'allocator-handle'),
            1294: (('mem.Allocator',), 'heap.ArenaAllocator', 'arena-init'),
            1422: (('heap.ArenaAllocator',), 'void', 'arena-deinit'),
            3876: (('*heap.ArenaAllocator', 'heap.ArenaAllocator.ResetMode'), 'bool', 'arena-reset'),
        }
        for offset, (expected_parameters, expected_result, effect) in bindings.items():
            if (declaration == f'std:heap/ArenaAllocator.zig::@{offset}' and parameters == expected_parameters
                    and result_type == expected_result):
                return declaration, effect, 'reviewed arena allocator lifetime effect'
    if source_digest == DEBUG_ALLOCATOR_SOURCE and (parameters == (DEBUG_ALLOCATOR_RECEIVER,)
            or (reviewed_fixtures and parameters == (RETAINED_DEBUG_ALLOCATOR_RECEIVER,))):
        if declaration == 'std:heap/debug_allocator.zig::@22012' and result_type == 'heap.Check':
            return declaration, 'allocator-deinit', 'reviewed allocator backing teardown'
    return None
