import hashlib
from pathlib import Path

if __package__:
    from .parser import Function, FunctionTable, Operand
    from .declared_contracts import contract_files
else:
    from parser import Function, FunctionTable, Operand
    from declared_contracts import contract_files


def contract_set_digest() -> str:
    directory = Path(__file__).parent
    sources = [directory / 'contracts.py', directory / 'declared_contracts.py', *contract_files(),
               *sorted(path for path in directory.glob('*_bindings.py') if not path.name.startswith('test_'))]
    digest = hashlib.sha256()
    for source in sources:
        digest.update(source.name.encode() + b'\0' + hashlib.sha256(source.read_bytes()).digest())
    return digest.hexdigest()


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

