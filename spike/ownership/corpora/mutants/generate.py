import argparse
import hashlib
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

MASK = (1 << 64) - 1
USES_A = re.compile(r'(?<![\w.])a(?![\w])')

OPERATORS = {
    'free-before-use': ('R1', 'free moved before a later access of the same storage'),
    'double-free': ('R2', 'storage released twice'),
    'teardown-order': ('R1', 'owner torn down before a dependent access'),
    'dropped-copy': ('R1', 'copy replaced by the borrowed original that is freed before use'),
    'invalidate-by-growth': ('R1', 'element pointer kept across a reallocating append'),
    'interior-free': ('R2', 'free of an interior, wrong-extent, wrong-allocator or non-heap address'),
    'return-local': ('R3', 'address of a local outlives its frame'),
}

CONFIGS = {
    'default': '.{}',
    'retain': '.{ .never_unmap = true, .retain_metadata = true }',
}
RETAIN_OPS = ('double-free', 'interior-free')


class Rng:
    def __init__(self, seed: int) -> None:
        self.state = seed & MASK

    def next(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
        return z ^ (z >> 31)

    def below(self, n: int) -> int:
        return self.next() % n

    def range(self, lo: int, hi: int) -> int:
        return lo + self.below(hi - lo + 1)

    def pick[T](self, seq: Sequence[T]) -> T:
        return seq[self.below(len(seq))]

    def chance(self, num: int, den: int) -> bool:
        return self.below(den) < num

    def weighted[T](self, pairs: Sequence[tuple[int, T]]) -> T:
        total = sum(w for w, _ in pairs)
        x = self.below(total)
        for w, v in pairs:
            if x < w:
                return v
            x -= w
        return pairs[-1][1]


def mix(*values: object) -> int:
    h = hashlib.sha256(':'.join(str(v) for v in values).encode()).digest()
    return int.from_bytes(h[:8], 'big')


def indent(lines: Sequence[str], levels: int = 1) -> list[str]:
    pad = '    ' * levels
    return [pad + line if line else line for line in lines]


class Ty:
    def __init__(self, name, size, scalar, decl=None, inner=None, pagey=False):
        self.name = name
        self.size = size
        self.scalar = scalar
        self.decl = decl
        self.inner = inner
        self.pagey = pagey

    def lit(self, r):
        x = r.range(1, 99)
        y = r.range(1, 9)
        if self.scalar:
            return str(x)
        if self.name == 'Pair':
            return f'.{{ .a = {x}, .b = {y} }}'
        if self.name == 'Rec':
            return f'.{{ .id = {x}, .tag = {y}, .ok = true }}'
        if self.name == 'Mid':
            return f'.{{ .id = {x}, .tag = {y}, .buf = @splat({y}) }}'
        return f'.{{ .id = {x}, .data = @splat({y}) }}'

    def elem(self, r, i):
        y = r.range(1, 9)
        if self.name == 'u64':
            return f'@as(u64, {i})'
        if self.scalar:
            return '@truncate(' + i + ')'
        if self.name == 'Pair':
            return f'.{{ .a = @truncate({i}), .b = {y} }}'
        if self.name == 'Rec':
            return f'.{{ .id = @as(u64, {i}), .tag = {y}, .ok = true }}'
        if self.name == 'Mid':
            return f'.{{ .id = @truncate({i}), .tag = {y}, .buf = @splat({y}) }}'
        return f'.{{ .id = @truncate({i}), .data = @splat({y}) }}'

    def num(self, e):
        if self.scalar:
            return f'@as(u64, {e})'
        if self.name == 'Pair':
            return f'@as(u64, {e}.a) +% {e}.b'
        if self.name == 'Rec':
            return f'{e}.id +% {e}.tag'
        if self.name == 'Mid':
            return f'@as(u64, {e}.id) +% {e}.buf[0]'
        return f'@as(u64, {e}.id) +% {e}.data[0] +% {e}.data[599]'


TYPES = {
    'u8': Ty('u8', 1, True),
    'u16': Ty('u16', 2, True),
    'u32': Ty('u32', 4, True),
    'u64': Ty('u64', 8, True),
    'Pair': Ty('Pair', 8, False, 'const Pair = struct { a: u32, b: u32 };', 'b'),
    'Rec': Ty('Rec', 16, False, 'const Rec = struct { id: u64, tag: u8, ok: bool };', 'tag'),
    'Mid': Ty('Mid', 68, False, 'const Mid = struct { id: u32, tag: u8, buf: [60]u8 };', 'tag'),
    'Wide': Ty('Wide', 4808, False, 'const Wide = struct { id: u32, data: [600]u64 };', 'data', True),
}
SMALL = ('u8', 'u16', 'u32', 'u64', 'Pair', 'Rec')
EVERY = SMALL + ('Mid', 'Wide')


class Sc:
    def __init__(self, kind, owner=False):
        self.kind = kind
        self.owner = owner
        self.decls = []
        self.pre = []
        self.defer = None
        self.segs = []
        self.eager = None
        self.dup = None
        self.interior = None
        self.post = []
        self.alts = []
        self.style = 'tail'

    def candidates(self):
        out = []
        uses = [i for i, (tag, _) in enumerate(self.segs) if tag == 'u']
        free_op = 'teardown-order' if self.owner else 'free-before-use'
        if self.eager is not None and self.style != 'none':
            for i in range(len(uses)):
                out.append((free_op, ('gen', i)))
        if self.dup is not None:
            out.append(('double-free', ('gen', 0)))
        if self.interior is not None:
            out.append(('interior-free', ('gen', 0)))
        for i, (op, _) in enumerate(self.alts):
            out.append((op, ('alt', i)))
        return out


class Ctx:
    def __init__(self, r):
        self.r = r
        self.counter = 0

    def name(self, bases):
        self.counter += 1
        base = self.r.pick(bases) if isinstance(bases, (list, tuple)) else bases
        return f'{base}{self.counter}'


def pr(r, expr):
    label = r.pick(['v', 'val', 'x', 'got', 'n'])
    return f'std.debug.print("{label}={{d}}\\n", .{{{expr}}});'


def ty_decls(ty):
    if ty.decl:
        return [('T:' + ty.name, [ty.decl])]
    return []


def show_decl(ty):
    t = ty.name
    return ('show_' + t, [f'fn show_{t}(p: *const {t}) void {{ std.debug.print("value={{d}}\\n", .{{{ty.num("p.*")}}}); }}'])


def sum_decl(ty):
    t = ty.name
    return ('sum_' + t, [
        f'fn sum_{t}(xs: []const {t}) u64 {{',
        '    var t: u64 = 0;',
        f'    for (xs) |e| t +%= {ty.num("e")};',
        '    return t;',
        '}',
    ])


def ptr_use(ctx, ty, u, decls):
    r = ctx.r
    s = r.pick(['print', 'print', 'copy', 'helper', 'write'])
    if s == 'print':
        return [pr(r, ty.num(f'{u}.*'))]
    if s == 'copy':
        t = ctx.name(['t', 'snap', 'old'])
        return [f'const {t} = {u}.*;', pr(r, ty.num(t))]
    if s == 'helper':
        decls.append(show_decl(ty))
        return [f'show_{ty.name}({u});']
    return [f'{u}.* = {ty.lit(r)};', pr(r, ty.num(f'{u}.*'))]


def pick_count(r, ty):
    if ty.pagey:
        return r.range(1, 4)
    if ty.name == 'Mid':
        return r.range(3, 40)
    return r.weighted([(35, r.range(3, 16)), (35, r.range(40, 400)), (30, r.range(1000, 6000))])


def slice_use(ctx, ty, buf, n, view, decls):
    r = ctx.r
    options = ['elem', 'total', 'helper', 'write']
    if view:
        options += ['view', 'view']
    s = r.pick(options)
    if s == 'elem':
        return [pr(r, ty.num(f'{buf}[{r.range(0, n - 1)}]'))]
    if s == 'total':
        t = ctx.name(['total', 'acc', 'sum'])
        return [f'var {t}: u64 = 0;', f'for ({buf}) |e| {t} +%= {ty.num("e")};', pr(r, t)]
    if s == 'helper':
        decls.append(sum_decl(ty))
        return [pr(r, f'sum_{ty.name}({buf})')]
    if s == 'write':
        idx = r.range(0, n - 1)
        return [f'{buf}[{idx}] = {ty.lit(r)};', pr(r, ty.num(f'{buf}[{idx}]'))]
    return [pr(r, ty.num(f'{view[0]}[{r.range(0, view[1] - 1)}]'))]


def sc_single(ctx):
    r = ctx.r
    ty = TYPES[r.pick(EVERY if r.chance(1, 4) else SMALL)]
    t = ty.name
    sc = Sc('single')
    sc.decls += ty_decls(ty)
    p = ctx.name(['p', 'ptr', 'obj', 'item', 'node', 'cell', 'rec'])
    acquire = r.weighted([(5, 'inline'), (2, 'make'), (3, 'build')])
    release = r.weighted([(4, 'tail'), (3, 'defer'), (3, 'helper'), (1, 'helper-defer')])
    alias = r.chance(1, 3)
    lit = ty.lit(r)
    if acquire == 'inline':
        sc.pre += [f'const {p} = try a.create({t});', f'{p}.* = {lit};']
    elif acquire == 'make':
        sc.decls.append((f'make_{t}', [
            f'fn make_{t}(a: Allocator, v: {t}) !*{t} {{',
            f'    const p = try a.create({t});',
            '    p.* = v;',
            '    return p;',
            '}',
        ]))
        sc.pre += [f'const {p} = try make_{t}(a, {lit});']
    else:
        sc.decls.append((f'build_{t}', [
            f'fn build_{t}(a: Allocator, v: {t}, fail: bool) !*{t} {{',
            f'    const p = try a.create({t});',
            '    errdefer a.destroy(p);',
            '    p.* = v;',
            '    if (fail) return error.Failed;',
            '    return p;',
            '}',
        ]))
        bad = ctx.name(['bad', 'lost'])
        sc.pre += [f'const {p} = try build_{t}(a, {lit}, false);',
                   f'if (build_{t}(a, {ty.lit(r)}, true)) |{bad}| a.destroy({bad}) else |_| {{}}']
        alt_decls = [(f'build_{t}', [
            f'fn build_{t}(a: Allocator, v: {t}, fail: bool) !*{t} {{',
            f'    const p = try a.create({t});',
            '    defer a.destroy(p);',
            '    p.* = v;',
            '    if (fail) return error.Failed;',
            '    return p;',
            '}',
        ])]
        sc.alts.append(('free-before-use', {'swap': dict(alt_decls)}))
    u = p
    if alias:
        q = ctx.name(['q', 'alias', 'view', 'ref'])
        sc.decls.append((f'pick_{t}', [f'fn pick_{t}(p: *{t}) *{t} {{ return p; }}']))
        sc.pre += [f'const {q} = pick_{t}({p});']
        u = q
    if release == 'tail' or release == 'defer':
        eager = [f'a.destroy({p});']
        deferred = [f'defer a.destroy({p});']
        dup = eager
    else:
        sc.decls.append((f'take_{t}', [f'fn take_{t}(a: Allocator, p: *{t}) void {{ a.destroy(p); }}']))
        eager = [f'take_{t}(a, {p});']
        deferred = [f'defer take_{t}(a, {p});']
        dup = [f'a.destroy({p});'] if r.chance(1, 2) else eager
    sc.eager = eager
    sc.dup = dup
    sc.defer = deferred
    sc.style = 'defer' if release in ('defer', 'helper-defer') else 'tail'
    for _ in range(r.range(1, 3)):
        sc.segs.append(('u', ptr_use(ctx, ty, u, sc.decls)))
    if ty.inner and r.chance(2, 3):
        field = ty.inner
        sc.interior = ([f'a.destroy(&{p}.{field});'], [f'defer a.destroy(&{p}.{field});'], 'replace')
    elif r.chance(1, 2):
        loc = ctx.name(['local', 'stack', 'tmp'])
        sc.interior = ([f'var {loc}: {t} = {ty.lit(r)};', f'a.destroy(&{loc});'],
                       [f'var {loc}: {t} = {ty.lit(r)};', f'defer a.destroy(&{loc});'], 'replace')
    return sc


def sc_slice(ctx):
    r = ctx.r
    ty = TYPES[r.pick(EVERY if r.chance(1, 5) else SMALL)]
    t = ty.name
    n = pick_count(r, ty)
    sc = Sc('slice')
    sc.decls += ty_decls(ty)
    buf = ctx.name(['buf', 'data', 'items', 'cells', 'bytes', 'xs'])
    acquire = r.weighted([(5, 'inline'), (2, 'make')])
    release = r.weighted([(4, 'tail'), (3, 'defer'), (3, 'helper')])
    if acquire == 'inline':
        sc.pre += [f'const {buf} = try a.alloc({t}, {n});']
        if r.chance(2, 3):
            sc.pre += [f'for ({buf}, 0..) |*e, i| e.* = {ty.elem(r, "i")};']
        else:
            sc.pre += [f'@memset({buf}, {ty.lit(r)});']
    else:
        sc.decls.append((f'mk_{t}', [
            f'fn mk_{t}(a: Allocator, n: usize) ![]{t} {{',
            f'    const buf = try a.alloc({t}, n);',
            f'    @memset(buf, {ty.lit(r)});',
            '    return buf;',
            '}',
        ]))
        sc.pre += [f'const {buf} = try mk_{t}(a, {n});']
    view = None
    if n >= 4 and r.chance(1, 2):
        lo = r.range(0, n // 2 - 1)
        hi = r.range(lo + 2, n)
        v = ctx.name(['view', 'win', 'part', 'tail'])
        sc.pre += [f'const {v} = {buf}[{lo}..{hi}];']
        view = (v, hi - lo)
    if release == 'helper':
        sc.decls.append((f'release_{t}', [f'fn release_{t}(a: Allocator, xs: []{t}) void {{ a.free(xs); }}']))
        eager = [f'release_{t}(a, {buf});']
        deferred = [f'defer release_{t}(a, {buf});']
        dup = [f'a.free({buf});'] if r.chance(1, 2) else eager
    else:
        eager = [f'a.free({buf});']
        deferred = [f'defer a.free({buf});']
        dup = eager
    sc.eager = eager
    sc.defer = deferred
    sc.dup = dup
    sc.style = 'defer' if release == 'defer' else 'tail'
    for _ in range(r.range(1, 3)):
        sc.segs.append(('u', slice_use(ctx, ty, buf, n, view, sc.decls)))
    if view:
        sc.segs.append(('u', [pr(r, ty.num(f'{view[0]}[0]'))]))
    if n >= 2:
        k = r.range(1, min(n - 1, 5))
        form = r.pick([f'{buf}[{k}..]', f'{buf}[0 .. {buf}.len - {k}]', f'{buf}[{k}..{n}]'])
        sc.interior = ([f'a.free({form});'], [f'defer a.free({form});'], 'replace')
    return sc


def sc_dupe(ctx):
    r = ctx.r
    variant = r.pick(['slice', 'create', 'clone', 'text'])
    sc = Sc('dupe')
    style = r.pick(['tail', 'defer'])
    sc.style = style
    if variant == 'slice' or variant == 'text':
        if variant == 'slice':
            ty = TYPES[r.pick(SMALL)]
            t = ty.name
            n = r.range(3, 600)
            sc.decls += ty_decls(ty)
        else:
            ty = TYPES['u8']
            t = 'u8'
            n = 0
        src = ctx.name(['src', 'orig', 'base', 'raw'])
        cp = ctx.name(['copy', 'dup', 'own', 'mine'])
        if variant == 'slice':
            sc.pre += [f'const {src} = try a.alloc({t}, {n});',
                       f'for ({src}, 0..) |*e, i| e.* = {ty.elem(r, "i")};']
            idx = r.range(0, n - 1)
        else:
            word = r.pick(['alpha', 'ownership checker', 'zig build', 'hello world', 'mutation corpus', 'scratch text'])
            sc.pre += [f'const {src} = try a.dupe(u8, "{word}");']
            n = len(word)
            idx = r.range(0, n - 1)
        copy_line = f'const {cp} = try a.dupe({t}, {src});'
        sc.pre += [copy_line, f'a.free({src});']
        sc.alts.append(('dropped-copy', {'pre': [ln if ln != copy_line else f'const {cp} = {src};' for ln in sc.pre]}))
        sc.eager = [f'a.free({cp});']
        sc.defer = [f'defer a.free({cp});']
        sc.dup = sc.eager
        if variant == 'text':
            sc.segs.append(('u', [f'std.debug.print("text={{s}}\\n", .{{{cp}}});']))
            sc.segs.append(('u', [pr(r, f'{cp}[{idx}]')]))
        else:
            sc.segs.append(('u', [pr(r, ty.num(f'{cp}[{idx}]'))]))
            if r.chance(1, 2):
                sc.decls.append(sum_decl(ty))
                sc.segs.append(('u', [pr(r, f'sum_{t}({cp})')]))
    else:
        ty = TYPES[r.pick(SMALL + ('Mid',))]
        t = ty.name
        sc.decls += ty_decls(ty)
        src = ctx.name(['src', 'orig', 'base', 'raw'])
        cp = ctx.name(['copy', 'dup', 'own', 'mine'])
        sc.pre += [f'const {src} = try a.create({t});', f'{src}.* = {ty.lit(r)};']
        if variant == 'create':
            copy_lines = [f'const {cp} = try a.create({t});', f'{cp}.* = {src}.*;']
        else:
            sc.decls.append((f'clone_{t}', [
                f'fn clone_{t}(a: Allocator, p: *const {t}) !*{t} {{',
                f'    const q = try a.create({t});',
                '    q.* = p.*;',
                '    return q;',
                '}',
            ]))
            copy_lines = [f'const {cp} = try clone_{t}(a, {src});']
        free_src = [f'a.destroy({src});']
        base_pre = sc.pre + copy_lines + free_src
        sc.alts.append(('dropped-copy', {'pre': sc.pre + [f'const {cp} = {src};'] + free_src}))
        sc.pre = base_pre
        sc.eager = [f'a.destroy({cp});']
        sc.defer = [f'defer a.destroy({cp});']
        sc.dup = sc.eager
        for _ in range(r.range(1, 2)):
            sc.segs.append(('u', ptr_use(ctx, ty, cp, sc.decls)))
    return sc


def holder_names(r):
    return r.pick(['Store', 'Pool', 'Bag', 'Table', 'Cache', 'Region'])


def sc_holder(ctx):
    r = ctx.r
    variant = r.pick(['slice', 'slice', 'pair'])
    sc = Sc('holder', owner=True)
    sc.style = r.pick(['tail', 'defer'])
    ty = TYPES[r.pick(SMALL)]
    t = ty.name
    sc.decls += ty_decls(ty)
    base = holder_names(r)
    h = ctx.name(['h', 'store', 'owner', 'pool'])
    if variant == 'slice':
        n = r.range(4, 500)
        name = f'{base}S_{t}'
        sc.decls.append((name, [
            f'const {name} = struct {{',
            '    a: Allocator,',
            f'    items: []{t},',
            f'    fn init(a: Allocator, n: usize) !{name} {{',
            f'        const items = try a.alloc({t}, n);',
            f'        @memset(items, {ty.lit(r)});',
            '        return .{ .a = a, .items = items };',
            '    }',
            f'    fn deinit(self: *const {name}) void {{ self.a.free(self.items); }}',
            f'    fn total(self: *const {name}) u64 {{',
            '        var t: u64 = 0;',
            f'        for (self.items) |e| t +%= {ty.num("e")};',
            '        return t;',
            '    }',
            '};',
        ]))
        sc.pre += [f'const {h} = try {name}.init(a, {n});']
        view = None
        if r.chance(1, 2):
            v = ctx.name(['view', 'slice', 'part'])
            sc.pre += [f'const {v} = {h}.items[1..{n}];']
            view = v
        sc.eager = [f'{h}.deinit();']
        sc.defer = [f'defer {h}.deinit();']
        sc.dup = sc.eager
        opts = ['total', 'elem'] + (['view'] if view else [])
        for _ in range(r.range(1, 3)):
            s = r.pick(opts)
            if s == 'total':
                sc.segs.append(('u', [pr(r, f'{h}.total()')]))
            elif s == 'elem':
                sc.segs.append(('u', [pr(r, ty.num(f'{h}.items[{r.range(0, n - 1)}]'))]))
            else:
                sc.segs.append(('u', [pr(r, ty.num(f'{view}[{r.range(0, n - 2)}]'))]))
        if view and not any(view in ln for _, lns in sc.segs for ln in lns):
            sc.segs.append(('u', [pr(r, ty.num(f'{view}[0]'))]))
    else:
        name = f'{base}P_{t}'
        sc.decls.append((name, [
            f'const {name} = struct {{',
            '    a: Allocator,',
            f'    first: *{t},',
            f'    second: *{t},',
            f'    fn init(a: Allocator, x: {t}, y: {t}) !{name} {{',
            f'        const first = try a.create({t});',
            '        errdefer a.destroy(first);',
            f'        const second = try a.create({t});',
            '        first.* = x;',
            '        second.* = y;',
            '        return .{ .a = a, .first = first, .second = second };',
            '    }',
            f'    fn deinit(self: *const {name}) void {{',
            '        self.a.destroy(self.first);',
            '        self.a.destroy(self.second);',
            '    }',
            '};',
        ]))
        sc.pre += [f'const {h} = try {name}.init(a, {ty.lit(r)}, {ty.lit(r)});']
        f1 = ctx.name(['fst', 'head', 'lead'])
        sc.pre += [f'const {f1} = {h}.first;']
        sc.eager = [f'{h}.deinit();']
        sc.defer = [f'defer {h}.deinit();']
        sc.dup = sc.eager
        sc.segs.append(('u', [pr(r, ty.num(f'{f1}.*'))]))
        sc.segs.append(('u', [pr(r, ty.num(f'{h}.second.*'))]))
    return sc


def growth_lines(ctx, ty, n, lv):
    r = ctx.r
    form = r.pick(['loop', 'loop', 'ensure', 'times'])
    if form == 'loop':
        return [f'for (0..{n}) |i| try {lv}.append(a, {ty.elem(r, "i")});']
    if form == 'ensure':
        return [f'try {lv}.ensureTotalCapacity(a, {lv}.items.len + {n});']
    return [f'try {lv}.appendNTimes(a, {ty.lit(r)}, {n});']


def sc_list(ctx):
    r = ctx.r
    ty = TYPES[r.pick(SMALL)]
    t = ty.name
    sc = Sc('list', owner=True)
    sc.decls += ty_decls(ty)
    sc.style = r.pick(['tail', 'defer'])
    lv = ctx.name(['list', 'vec', 'seq'])
    sc.pre += [f'var {lv}: std.ArrayList({t}) = .empty;']
    n = r.weighted([(30, r.range(60, 300)), (70, r.range(1000, 20000))])
    first = [f'try {lv}.append(a, {ty.lit(r)});']
    if r.chance(1, 2):
        first.append(f'try {lv}.append(a, {ty.lit(r)});')
    ptr = ctx.name(['ptr', 'elem', 'first', 'slot'])
    mode = r.pick(['ptr', 'ptr', 'slice'])
    if mode == 'ptr':
        take = [f'const {ptr} = &{lv}.items[0];']
        use = [pr(r, ty.num(f'{ptr}.*'))] if r.chance(1, 2) else [f'{ptr}.* = {ty.lit(r)};', pr(r, ty.num(f'{ptr}.*'))]
    else:
        take = [f'const {ptr} = {lv}.items[0..1];']
        use = [pr(r, ty.num(f'{ptr}[0]'))]
    grow = growth_lines(ctx, ty, n, lv)
    shape = r.pick(['grow-first', 'use-first'])
    extra = [pr(r, f'{lv}.items.len')]
    sc.eager = [f'{lv}.deinit(a);']
    sc.defer = [f'defer {lv}.deinit(a);']
    sc.dup = sc.eager
    if shape == 'grow-first':
        sc.segs = [('n', first), ('n', grow), ('n', take), ('u', use), ('n', extra)]
        sc.alts.append(('invalidate-by-growth', {'segs': [('n', first), ('n', take), ('n', grow), ('u', use), ('n', extra)]}))
    else:
        sc.segs = [('n', first), ('n', take), ('u', use), ('n', grow), ('n', extra)]
        sc.alts.append(('invalidate-by-growth', {'segs': [('n', first), ('n', take), ('n', grow), ('u', use), ('n', extra)]}))
    if r.chance(1, 2):
        sc.segs.append(('u', [pr(r, ty.num(f'{lv}.items[0]'))]))
    return sc


def sc_arena(ctx):
    r = ctx.r
    flavor = r.pick(['tail', 'defer', 'reset', 'list'])
    sc = Sc('arena', owner=True)
    ty = TYPES[r.pick(SMALL)]
    t = ty.name
    sc.decls += ty_decls(ty)
    ar = ctx.name(['arena', 'scratch', 'region'])
    aa = ctx.name(['aa', 'alloc', 'ator'])
    p = ctx.name(['p', 'obj', 'cell'])
    sc.pre += [f'var {ar} = std.heap.ArenaAllocator.init(a);']
    if flavor == 'reset':
        sc.pre += [f'defer {ar}.deinit();']
        sc.style = 'tail'
    elif flavor == 'defer' or flavor == 'list':
        sc.defer = [f'defer {ar}.deinit();']
        sc.style = 'defer'
    else:
        sc.style = 'tail'
    sc.pre += [f'const {aa} = {ar}.allocator();']
    if flavor == 'list':
        lv = ctx.name(['list', 'vec', 'seq'])
        sc.pre += [f'var {lv}: std.ArrayList({t}) = .empty;']
        n = r.range(5, 40)
        sc.segs.append(('n', [f'for (0..{n}) |i| try {lv}.append({aa}, {ty.elem(r, "i")});']))
        sc.segs.append(('u', [pr(r, ty.num(f'{lv}.items[{r.range(0, n - 1)}]'))]))
        sc.segs.append(('u', [pr(r, f'{lv}.items.len')]))
        sc.eager = [f'{ar}.deinit();']
        sc.dup = None
        sc.interior = None
        return sc
    sc.pre += [f'const {p} = try {aa}.create({t});', f'{p}.* = {ty.lit(r)};']
    extra = None
    if r.chance(1, 2):
        b = ctx.name(['buf', 'arr'])
        m = r.range(4, 200)
        sc.pre += [f'const {b} = try {aa}.alloc({t}, {m});', f'@memset({b}, {ty.lit(r)});']
        extra = (b, m)
    sc.segs.append(('u', ptr_use(ctx, ty, p, sc.decls)))
    if extra:
        sc.segs.append(('u', [pr(r, ty.num(f'{extra[0]}[{r.range(0, extra[1] - 1)}]'))]))
    if flavor == 'reset':
        q = ctx.name(['q', 'next'])
        sc.eager = [f'_ = {ar}.reset({r.pick([".free_all", ".free_all", ".retain_capacity"])});']
        sc.post = [f'const {q} = try {aa}.create({t});', f'{q}.* = {ty.lit(r)};', pr(r, ty.num(f'{q}.*'))]
        sc.dup = None
    else:
        sc.eager = [f'{ar}.deinit();']
        sc.dup = None
    if flavor in ('tail', 'defer') and r.chance(3, 4):
        sc.interior = ([f'a.destroy({p});'], [f'a.destroy({p});'], 'before')
    return sc


def sc_ptrs(ctx):
    r = ctx.r
    ty = TYPES[r.pick(SMALL)]
    t = ty.name
    variant = r.pick(['array', 'array', 'slots'])
    sc = Sc('ptrs')
    sc.decls += ty_decls(ty)
    sc.style = r.pick(['tail', 'defer'])
    k = r.range(2, 9)
    ps = ctx.name(['ptrs', 'refs', 'cells', 'boxes'])
    tot = ctx.name(['total', 'acc'])
    if variant == 'array':
        sc.pre += [f'var {ps}: [{k}]*{t} = undefined;',
                   f'for (&{ps}, 0..) |*slot, i| {{',
                   f'    slot.* = try a.create({t});',
                   f'    slot.*.* = {ty.elem(r, "i")};',
                   '}']
        sc.eager = [f'for ({ps}) |q| a.destroy(q);']
        sc.defer = [f'defer for ({ps}) |q| a.destroy(q);']
        sc.dup = [f'a.destroy({ps}[{r.range(0, k - 1)}]);']
        sc.segs.append(('u', [f'var {tot}: u64 = 0;', f'for ({ps}) |q| {tot} +%= {ty.num("q.*")};', pr(r, tot)]))
        if r.chance(1, 2):
            sc.segs.append(('u', [pr(r, ty.num(f'{ps}[{r.range(0, k - 1)}].*'))]))
        if ty.inner:
            sc.interior = ([f'for ({ps}) |q| a.destroy(&q.{ty.inner});'], [f'defer for ({ps}) |q| a.destroy(&q.{ty.inner});'], 'replace')
    else:
        keep = ctx.name(['keep', 'first', 'saved'])
        sc.pre += [f'var {ps}: [{k}]?*{t} = @splat(null);',
                   f'for (&{ps}, 0..) |*slot, i| {{',
                   '    if (i % 2 == 0) {',
                   f'        const q = try a.create({t});',
                   f'        q.* = {ty.elem(r, "i")};',
                   '        slot.* = q;',
                   '    }',
                   '}',
                   f'const {keep} = {ps}[0].?;']
        sc.eager = [f'for (&{ps}) |*slot| {{', '    if (slot.*) |q| {', '        a.destroy(q);', '        slot.* = null;', '    }', '}']
        sc.defer = ['defer {'] + indent(sc.eager) + ['}']
        sc.dup = [f'a.destroy({keep});']
        sc.segs.append(('u', [f'var {tot}: u64 = 0;', f'for ({ps}) |slot| if (slot) |q| {{', f'    {tot} +%= {ty.num("q.*")};', '};', pr(r, tot)]))
        sc.segs.append(('u', [pr(r, ty.num(f'{keep}.*'))]))
    return sc


def sc_linked(ctx):
    r = ctx.r
    sc = Sc('linked')
    node = ctx.name(['Node', 'Link', 'Cell'])
    pad = r.pick([0, 0, 2100, 3000])
    k = r.range(2, 8)
    fields = ['    val: u32,', f'    next: ?*{node},']
    init_pad = ''
    if pad:
        fields.append(f'    pad: [{pad}]u8,')
        init_pad = f', .pad = @splat(0)'
    sc.decls.append((node, [f'const {node} = struct {{'] + fields + ['};']))
    head = ctx.name(['head', 'list', 'first'])
    sc.pre += [f'var {head}: ?*{node} = null;']
    nn = ctx.name(['n', 'fresh', 'cell'])
    build = [f'for (0..{k}) |i| {{',
             f'    const {nn} = try a.create({node});',
             f'    {nn}.* = .{{ .val = @truncate(i), .next = {head}{init_pad} }};',
             f'    {head} = {nn};',
             '}']
    sc.segs.append(('n', build))
    tot = ctx.name(['total', 'sum'])
    cur = ctx.name(['cur', 'it', 'walk'])
    nd = ctx.name(['node', 'item', 'entry'])
    walk = [f'var {tot}: u64 = 0;', f'var {cur} = {head};', f'while ({cur}) |{nd}| : ({cur} = {nd}.next) {tot} +%= {nd}.val;', pr(r, tot)]
    sc.segs.append(('u', walk))
    nx = ctx.name(['next', 'rest', 'after'])
    cur2 = ctx.name(['rest', 'iter', 'pos'])
    free_good = [f'var {cur2} = {head};', f'while ({cur2}) |{nd}| {{', f'    const {nx} = {nd}.next;', f'    a.destroy({nd});', f'    {cur2} = {nx};', '}']
    free_bad = [f'var {cur2} = {head};', f'while ({cur2}) |{nd}| {{', f'    a.destroy({nd});', f'    {cur2} = {nd}.next;', '}']
    free_dbl = [f'var {cur2} = {head};', f'while ({cur2}) |{nd}| {{', f'    const {nx} = {nd}.next;', f'    a.destroy({nd});', f'    a.destroy({nd});', f'    {cur2} = {nx};', '}']
    sc.eager = free_good
    sc.dup = None
    sc.style = 'tail'
    sc.alts.append(('free-before-use', {'eager_replace': free_bad}))
    sc.alts.append(('double-free', {'eager_replace': free_dbl}))
    return sc


def sc_optional(ctx):
    r = ctx.r
    ty = TYPES[r.pick(SMALL)]
    t = ty.name
    sc = Sc('optional')
    sc.decls += ty_decls(ty)
    sc.style = r.pick(['tail', 'defer'])
    cur = ctx.name(['maybe', 'slot', 'opt', 'cur'])
    sc.pre += [f'const {cur}: ?*{t} = try a.create({t});', f'if ({cur}) |p| p.* = {ty.lit(r)};']
    sc.eager = [f'if ({cur}) |p| a.destroy(p);']
    sc.defer = [f'defer if ({cur}) |p| a.destroy(p);']
    sc.dup = sc.eager
    for _ in range(r.range(1, 2)):
        sc.segs.append(('u', [f'if ({cur}) |p| {pr(r, ty.num("p.*"))}']))
    return sc


def sc_local(ctx):
    r = ctx.r
    ty = TYPES[r.pick(SMALL)]
    t = ty.name
    shape = r.weighted([(1, 'out'), (1, 'ret'), (5, 'hold')])
    sc = Sc('local')
    sc.decls += ty_decls(ty)
    sc.style = 'none'
    keep = ctx.name(['keep', 'slot', 'home'])
    if shape == 'out':
        box = ctx.name(['box', 'ctx', 'holder'])
        bt = f'Box_{t}'
        sc.decls.append((bt, [f'const {bt} = struct {{ p: *{t} }};']))
        sc.decls.append((f'bind_{t}', [f'noinline fn bind_{t}(b: *{bt}, src: *{t}) void {{ b.p = src; }}']))
        sc.decls.append((f'bindloc_{t}', [f'noinline fn bindloc_{t}(b: *{bt}) void {{', f'    var x: {t} = {ty.lit(r)};', '    b.p = &x;', '}']))
        base = [f'var {keep}: {t} = {ty.lit(r)};', f'var {box} = {bt}{{ .p = &{keep} }};', f'bind_{t}(&{box}, &{keep});']
        alt = [f'var {keep}: {t} = {ty.lit(r)};', f'var {box} = {bt}{{ .p = &{keep} }};', f'bindloc_{t}(&{box});']
        sc.pre = base
        sc.segs = [('n', [pr(r, ty.num(f'{box}.p.*'))])]
        sc.alts.append(('return-local', {'pre': alt}))
    elif shape == 'ret':
        q = ctx.name(['q', 'got', 'back'])
        sc.decls.append((f'pass_{t}', [f'noinline fn pass_{t}(p: *{t}) *{t} {{ return p; }}']))
        fn = ctx.name(['get', 'find', 'borrow'])
        sc.decls.append((fn, [f'noinline fn {fn}(slot: *{t}) *{t} {{ return pass_{t}(slot); }}']))
        altfn = [f'noinline fn {fn}(slot: *{t}) *{t} {{', f'    var x: {t} = slot.*;', f'    return pass_{t}(&x);', '}']
        sc.pre = [f'var {keep}: {t} = {ty.lit(r)};', f'const {q} = {fn}(&{keep});']
        sc.segs = [('n', [pr(r, ty.num(f'{q}.*'))])]
        sc.alts.append(('return-local', {'swap': {fn: altfn}}))
    else:
        cell = ctx.name(['cell', 'heap', 'target'])
        hold = ctx.name(['hold', 'ref', 'link'])
        slot = ctx.name(['slot', 'home', 'bay'])
        ht = f'Hold_{t}'
        size = r.range(24, 96)
        sc.decls.append((ht, [f'const {ht} = struct {{ p: *{t} }};']))
        sc.decls.append((f'pass_{ht}', [f'noinline fn pass_{ht}(h: *{ht}) *{ht} {{ return h; }}']))
        sc.decls.append((f'mkhold_{t}', [f'noinline fn mkhold_{t}(p: *{t}, out: *{ht}) *{ht} {{', '    out.* = .{ .p = p };', f'    return pass_{ht}(out);', '}']))
        altmk = [f'noinline fn mkhold_{t}(p: *{t}, out: *{ht}) *{ht} {{', '    _ = out;', f'    var h: {ht} = .{{ .p = p }};', f'    return pass_{ht}(&h);', '}']
        churn = r.pick(['churn', 'stir', 'scramble']) + f'_{size}'
        sc.decls.append((churn, [f'noinline fn {churn}() u64 {{', f'    var junk: [{size}]u64 = undefined;', f'    for (&junk, 0..) |*e, i| e.* = i +% {r.range(1, 40)};', '    return junk[3];', '}']))
        sc.pre = [f'const {cell} = try a.create({t});', f'{cell}.* = {ty.lit(r)};', f'var {slot}: {ht} = undefined;', f'const {hold} = mkhold_{t}({cell}, &{slot});', f'std.debug.print("churn={{d}}\\n", .{{{churn}()}});']
        sc.segs = [('n', [pr(r, ty.num(f'{hold}.p.*'))])]
        sc.eager = [f'a.destroy({cell});']
        sc.style = 'tail'
        sc.alts.append(('return-local', {'swap': {f'mkhold_{t}': altmk}}))
    return sc


KINDS = [
    (6, sc_single),
    (6, sc_slice),
    (3, sc_dupe),
    (4, sc_holder),
    (5, sc_list),
    (4, sc_arena),
    (4, sc_ptrs),
    (3, sc_linked),
    (2, sc_optional),
    (2, sc_local),
]
DEAD_KINDS = [sc_single, sc_slice, sc_optional, sc_ptrs]


def render_sc(sc: 'Sc', mut: tuple | None) -> tuple[list, list[str]]:
    pre, defer, segs, eager, post = sc.pre, sc.defer, sc.segs, sc.eager, sc.post
    decls = list(sc.decls)
    op = None
    if mut:
        op, how = mut
        if how[0] == 'alt':
            override = sc.alts[how[1]][1]
            pre = override.get('pre', pre)
            segs = override.get('segs', segs)
            swap = override.get('swap', {})
            decls = [(k, swap.get(k, v)) for k, v in decls]
            eager = override.get('eager_replace', eager)
            op = None
            mut = None
    flat = lambda items: [ln for _, lines in items for ln in lines]
    use_defer = sc.style == 'defer' and defer is not None
    if mut and op in ('free-before-use', 'teardown-order'):
        uses = [i for i, (tag, _) in enumerate(segs) if tag == 'u']
        i = uses[mut[1][1] % len(uses)]
        lines = pre + flat(segs[:i]) + eager + flat(segs[i:]) + post
    elif mut and op == 'double-free':
        if use_defer:
            lines = pre + defer + flat(segs) + sc.dup + post
        else:
            lines = pre + flat(segs) + eager + sc.dup + post
    elif mut and op == 'interior-free':
        ie, idf, mode = sc.interior
        if mode == 'replace':
            if use_defer:
                lines = pre + idf + flat(segs) + post
            else:
                lines = pre + flat(segs) + ie + post
        else:
            if use_defer:
                lines = pre + defer + flat(segs) + ie + post
            else:
                lines = pre + flat(segs) + ie + eager + post
    else:
        if sc.style == 'none':
            lines = pre + flat(segs) + post
        elif use_defer:
            lines = pre + defer + flat(segs) + post
        else:
            lines = pre + flat(segs) + eager + post
    return decls, lines


def make_cond(ctx, truth):
    r = ctx.r
    v = r.range(2, 9)
    c = ctx.name(['c', 'k', 'gate'])
    forms = [
        (f'{c} > {v - 1}', True), (f'{c} < {v}', False), (f'{c} != {v}', False), (f'{c} == {v}', True),
        (f'{c} % 2 == {v % 2}', True), (f'{c} % 2 != {v % 2}', False), (f'({c} & 1) == {1 - (v & 1)}', False),
        (f'{c} + 1 > {v}', True), (f'{c} * 2 >= {v * 2 + 1}', False),
    ]
    options = [f for f in forms if f[1] == truth]
    text, _ = r.pick(options)
    return [f'const {c} = rt({v});'], text, c, v


def wrap(ctx, lines, kind, dead_lines):
    r = ctx.r
    if kind == 'plain':
        return lines
    if kind == 'block':
        return ['{'] + indent(lines) + ['}']
    if kind == 'if':
        setup, text, _, _ = make_cond(ctx, True)
        out = setup + [f'if ({text}) {{'] + indent(lines)
        if dead_lines:
            out += ['} else {'] + indent(dead_lines)
        return out + ['}']
    if kind == 'ifnot':
        setup, text, _, _ = make_cond(ctx, False)
        if not dead_lines:
            setup, text, _, _ = make_cond(ctx, True)
            return setup + [f'if ({text}) {{'] + indent(lines) + ['}']
        return setup + [f'if ({text}) {{'] + indent(dead_lines) + ['} else {'] + indent(lines) + ['}']
    if kind == 'for':
        return [f'for (0..{r.range(1, 3)}) |_| {{'] + indent(lines) + ['}']
    if kind == 'while':
        w = ctx.name(['w', 'step', 'round'])
        return [f'var {w}: usize = 0;', f'while ({w} < {r.range(1, 3)}) : ({w} += 1) {{'] + indent(lines) + ['}']
    if kind == 'switch':
        c = ctx.name(['mode', 'sel', 'tag'])
        v = r.range(0, 5)
        out = [f'const {c} = rt({v});', f'switch ({c}) {{', f'    {v} => {{'] + indent(lines, 2) + ['    },']
        if dead_lines:
            out += ['    else => {'] + indent(dead_lines, 2) + ['    },']
        else:
            out += ['    else => {},']
        return out + ['}']
    if kind == 'dead':
        if not dead_lines:
            return ['{'] + indent(lines) + ['}']
        setup, text, _, _ = make_cond(ctx, False)
        return setup + [f'if ({text}) {{'] + indent(dead_lines) + ['}'] + lines
    raise ValueError(kind)


class Program:
    def __init__(self, seed, k, cfg_choice, op_counts):
        self.seed = seed
        self.k = k
        r = Rng(mix(seed, 'program', k))
        self.r = r
        self.ctx = Ctx(r)
        self.cfg = 'retain' if r.chance(cfg_choice[0], cfg_choice[1]) else 'default'
        count = r.weighted([(2, 2), (4, 3), (3, 4), (1, 5)])
        self.items = []
        for _ in range(count):
            builder = r.weighted(KINDS)
            sc = builder(self.ctx)
            wrappers = r.weighted([(35, 0), (45, 1), (20, 2)])
            chain = []
            for _ in range(wrappers):
                chain.append(r.weighted([(2, 'block'), (3, 'if'), (2, 'ifnot'), (3, 'for'), (2, 'while'), (2, 'switch'), (2, 'dead')]))
            helper = r.chance(1, 4)
            dead_sc = None
            if any(c in ('if', 'ifnot', 'switch', 'dead') for c in chain):
                dead_sc = r.pick(DEAD_KINDS)(self.ctx)
            self.items.append({'sc': sc, 'chain': chain, 'helper': helper, 'dead': dead_sc,
                               'helper_name': self.ctx.name(['step', 'phase', 'stage'])})
        self.mutations = self.choose(op_counts)

    def candidates(self):
        out = []
        for idx, item in enumerate(self.items):
            for op, how in item['sc'].candidates():
                if self.cfg == 'retain' and op not in RETAIN_OPS:
                    continue
                out.append((idx, op, how))
        return out

    def choose(self, op_counts):
        r = Rng(mix(self.seed, 'choose', self.k))
        cands = self.candidates()
        groups = {}
        for idx, op, how in cands:
            groups.setdefault((idx, op), []).append(how)
        keys = list(groups)
        scored = []
        for key in keys:
            scored.append((op_counts.get(key[1], 0) * 4 + r.below(7), key))
        scored.sort()
        limit = r.weighted([(2, 3), (4, 4), (3, 5), (2, 6)])
        chosen = []
        used_ops = {}
        for _, key in scored:
            if len(chosen) >= limit:
                break
            if used_ops.get(key[1], 0) >= 2:
                continue
            how = r.pick(groups[key])
            chosen.append((key[0], key[1], how))
            used_ops[key[1]] = used_ops.get(key[1], 0) + 1
        for _, op, _ in chosen:
            op_counts[op] = op_counts.get(op, 0) + 1
        chosen.sort(key=lambda c: (c[0], c[1], c[2]))
        return chosen

    def render(self, mut=None):
        mut_idx = mut[0] if mut else None
        decls = {}
        order = []

        def add(key, lines):
            if key not in decls:
                order.append(key)
            decls[key] = lines

        body = []
        for idx, item in enumerate(self.items):
            m = (mut[1], mut[2]) if mut and idx == mut_idx else None
            d, lines = render_sc(item['sc'], m)
            for key, dl in d:
                add(key, dl)
            dead_lines = None
            if item['dead'] is not None:
                dd, dead_lines = render_sc(item['dead'], None)
                for key, dl in dd:
                    add(key, dl)
            chain = item['chain']
            ctx = Ctx(Rng(mix(self.seed, 'wrap', self.k, idx)))
            ctx.counter = 1000 + idx * 50
            for kind in chain:
                lines = wrap(ctx, lines, kind, dead_lines)
                dead_lines = None
            if item['helper']:
                name = item['helper_name']
                prefix = [] if USES_A.search('\n'.join(lines)) else ['_ = a;']
                add('fn:' + name, [f'fn {name}(a: Allocator) !void {{'] + indent(prefix + lines) + ['}'])
                lines = [f'try {name}(a);']
            body += lines
        need_rt = any(c in ('if', 'ifnot', 'switch', 'dead') for it in self.items for c in it['chain'])
        out = []
        if need_rt:
            add('rt', ['noinline fn rt(x: usize) usize { return x; }'])
        tdecls = [k for k in order if k.startswith('T:')]
        fdecls = [k for k in order if not k.startswith('T:')]
        out += ['const std = @import("std");', 'const Allocator = std.mem.Allocator;']
        for key in tdecls + fdecls:
            out += decls[key]
        out += ['pub fn main() !void {',
                '    std.debug.print("fixture-start\\n", .{});',
                f'    var debug: std.heap.DebugAllocator({CONFIGS[self.cfg]}) = .init;',
                '    defer _ = debug.deinit();',
                '    const a = debug.allocator();']
        if not USES_A.search('\n'.join(body)):
            body = ['_ = a;'] + body
        out += indent(body)
        out += ['}']
        if mut:
            op = mut[1]
            header = ['// expect: rejected', f'// pair: {pair_name(self.k)}', f'// property: {OPERATORS[op][1]}', '// runtime: fault']
        else:
            header = ['// expect: accepted', '// pair: none', '// property: none', '// runtime: clean']
        return '\n'.join(header + out) + '\n'


def pair_name(k: int) -> str:
    return f'p{k}_valid'


def generate(seed: int, count: int) -> tuple[dict[str, str], list[dict]]:
    op_counts = {}
    files = {}
    index = []
    for k in range(count):
        prog = Program(seed, k, (1, 4), op_counts)
        files[f'p{k}_valid'] = prog.render()
        index.append({'id': f'p{k}_valid', 'parent': None, 'op': None, 'rule': None, 'cfg': prog.cfg})
        for j, mut in enumerate(prog.mutations):
            stem = f'p{k}_m{j}_{mut[1]}'
            text = prog.render(mut)
            files[stem] = text
            index.append({'id': stem, 'parent': f'p{k}_valid', 'op': mut[1], 'rule': OPERATORS[mut[1]][0],
                          'cfg': prog.cfg, 'kind': prog.items[mut[0]]['sc'].kind})
    return files, index


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--seed', type=int, required=True)
    ap.add_argument('--count', type=int, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--cases', type=Path)
    args = ap.parse_args()
    files, index = generate(args.seed, args.count)
    wanted = None
    if args.cases:
        wanted = {}
        for line in args.cases.read_text().splitlines():
            entry = json.loads(line)
            wanted[entry['id']] = entry['sha256']
        for stem, digest in wanted.items():
            if stem not in files:
                print(f'generate: {stem} is not produced by this seed and count', file=sys.stderr)
                return 1
            if sha256(files[stem]) != digest:
                print(f'generate: {stem} differs from its pinned hash', file=sys.stderr)
                return 1
    args.out.mkdir(parents=True, exist_ok=True)
    for stem, text in files.items():
        if wanted is None or stem in wanted:
            (args.out / f'{stem}.zig').write_bytes(text.encode())
    if wanted is None:
        (args.out / 'index.jsonl').write_bytes(''.join(json.dumps(row, sort_keys=True) + '\n' for row in index).encode())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
