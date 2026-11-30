import re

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
)


def match(name: str) -> tuple[str, str, str] | None:
    for pattern, effect, reason in CONTRACTS:
        if re.fullmatch(pattern, name):
            return pattern, effect, reason
    return None
