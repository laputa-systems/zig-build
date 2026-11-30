import re

CONTRACTS = (
    (r'lang\.returnError', 'observe', 'error return trace bookkeeping'),
    (r'debug\.print(?:__func_\d+)?', 'print', 'stderr and writer internals'),
    (r'heap\.debug_allocator\.DebugAllocator\(.*\)\.deinit', 'allocator-deinit', 'allocator internals'),
    (r'heap\.debug_allocator\.DebugAllocator\(.*\)\.allocator', 'allocator-handle', 'allocator handle construction'),
    (r'heap\.ArenaAllocator\.allocator', 'allocator-handle', 'arena handle construction'),
    (r'heap\.ArenaAllocator\.init', 'arena-init', 'arena handle construction'),
    (r'mem\.Allocator\.create(?:__func_\d+)?', 'allocate', 'zero-size allocation branch'),
    (r'mem\.Allocator\.alloc(?:__func_\d+)?', 'allocate', 'zero-size allocation branch'),
    (r'mem\.Allocator\.destroy(?:__func_\d+)?', 'free', 'allocator vtable call'),
    (r'mem\.Allocator\.free(?:__func_\d+)?', 'free', 'allocator vtable call'),
    (r'heap\.ArenaAllocator\.reset', 'arena-reset', 'arena suballocation'),
    (r'heap\.ArenaAllocator\.deinit', 'arena-deinit', 'arena suballocation'),
    (r'mem\.doNotOptimizeAway(?:__func_\d+)?', 'observe', 'assembly implementation'),
)


def match(name: str) -> tuple[str, str, str] | None:
    for pattern, effect, reason in CONTRACTS:
        if re.fullmatch(pattern, name):
            return pattern, effect, reason
    return None
