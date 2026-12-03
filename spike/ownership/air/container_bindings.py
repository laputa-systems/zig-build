ALLOCATOR_SOURCE = '25099a1aaed1fe80b811e1eaedf8c3e2059a3fe7b6c29db868a68da3085b7997'
ARRAY_LIST_SOURCE = '28680fc88fffc34d890244196532193b7e66f909ed05e4d9f02d889ad60c29ef'


def match_container_binding(declaration: str, source_digest: str | None, result_type: str,
                            parameters: tuple[str | None, ...], *, array_list_u8: bool = False) -> tuple[str, str, str] | None:
    bindings = {
        ('std:mem/Allocator.zig::@7994', ALLOCATOR_SOURCE, ('mem.Allocator', 'usize'),
         'error{OutOfMemory}![]u8'): ('allocate-byte-slice', 'reviewed u8 slice allocation'),
        ('std:mem/Allocator.zig::@17875', ALLOCATOR_SOURCE, ('mem.Allocator', '[]u8'),
         'void'): ('free-byte-slice', 'reviewed u8 slice deallocation'),
        ('std:mem/Allocator.zig::@17875', ALLOCATOR_SOURCE, ('mem.Allocator', '[]const u8'),
         'void'): ('free-byte-slice', 'reviewed u8 slice deallocation'),
    }
    if array_list_u8:
        bindings.update({
            ('std:array_list.zig::@47740', ARRAY_LIST_SOURCE,
             ('*array_list.Aligned(u8,null)', 'mem.Allocator', 'u8'),
             'error{OutOfMemory}!void'): ('list-byte-append', 'reviewed u8 list append on x86_64'),
            ('std:array_list.zig::@31869', ARRAY_LIST_SOURCE,
             ('*array_list.Aligned(u8,null)', 'mem.Allocator'),
             'void'): ('list-byte-deinit', 'reviewed u8 list deinit on x86_64'),
        })
    match = bindings.get((declaration, source_digest, parameters, result_type))
    if match is None:
        return None
    effect, reason = match
    return declaration, effect, reason
