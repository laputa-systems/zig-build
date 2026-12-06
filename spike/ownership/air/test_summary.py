import dataclasses
import json
import os
import random
import subprocess
import sys
import unittest
from pathlib import Path as FilePath

from summary import (ANY_ERROR, DEPTH_LIMIT, FOOTPRINT_LIMIT, UNKNOWN, Address, Alloc, Applicable, Binding, Bool, Call,
                     CalleeError, Declared, Deref, Diag, Dependency, Elem, Eq, Exit, Fallback, Field, Footprint, Free, Fresh,
                     Global, HasTag, Inferred, Int, Invalidate, IsNull, LenConst, LenOf, LenUnknown, NonNull, Null, Ordered,
                     Param, Path, Place, Poison, Provider, Result, Sensitivity, Slice, Store, Summary, SummaryError, Tag, Trust,
                     Unproven, Use, ValueExpr, applicability, canonical_bytes, canonical_text, conservative, digest,
                     evaluate_guard, from_json, join, normalize, parse, substitute, to_json)

TARGET = 'x86_64-linux.5.10...7.2-musl'
SQLITE_ERRORS = frozenset({'Busy', 'Corrupt', 'Interrupted', 'IoFailed', 'Locked', 'Misuse', 'OutOfMemory', 'Unexpected'})


def p(index, *steps, family=False):
    return Path(Param(index), tuple(steps), family)


D = Deref()


def bag(items, rng):
    items = list(items)
    rng.shuffle(items)
    return frozenset(items)


def value(rng, *atoms):
    return ValueExpr(bag(atoms, rng))


def exits(rng, *items):
    return bag(items, rng)


def allocator_create(rng):
    site = 'mem.Allocator.create'
    return Summary(1, exits(rng,
        Exit('normal', frozenset(), value(rng, Fresh(site)),
             Ordered((Alloc(site, Provider(p(0)), 'one', LenConst(4), 'must', (12, 9)),))),
        Exit('error', frozenset(), ValueExpr(), Ordered(()), frozenset({'OutOfMemory'})),
    ), provenance=Declared('trusted', Binding('std:mem/Allocator.zig', 'mem.Allocator.create',
                                               bag(['fn (mem.Allocator) error{OutOfMemory}!*u32'], rng), 'c1' * 32, TARGET)))


def allocator_destroy(rng):
    return Summary(2, exits(rng,
        Exit('normal', frozenset(), ValueExpr(), Ordered((
            Use(p(1, D), True, 'must', (20, 5)),
            Free(p(1, D), Provider(p(0)), 'one', 'must', (21, 5)),
        ))),
    ), provenance=Declared('trusted', Binding('std:mem/Allocator.zig', 'mem.Allocator.destroy',
                                               bag(['fn (mem.Allocator, *u32) void', 'fn (mem.Allocator, *u8) void'], rng),
                                               'd2' * 32, TARGET)))


def field_getter(rng):
    return Summary(1, exits(rng, Exit('normal', frozenset(), value(rng, Address(p(0, D, Field(0)))), Ordered(()))))


def slice_getter(rng):
    return Summary(1, exits(rng, Exit('normal', frozenset(), value(rng, Address(p(0, D, Field(1), Slice('ptr'), D))),
                                      Ordered((Use(p(0, D, Field(1)), False, 'must', (31, 12)),)))))


def free_then_read(rng, *, reversed_order=False):
    free = Free(p(1, D), Provider(p(0)), 'one', 'must', (40, 5))
    read = Use(p(2, D), False, 'must', (41, 12))
    trust = Trust(bag(['mem.Allocator.destroy'], rng))
    events = (read, free, trust) if reversed_order else (free, trust, read)
    return Summary(3, exits(rng, Exit('normal', frozenset(), ValueExpr(), Ordered(events))),
                   dependencies=bag([Dependency('mem.Allocator.destroy__anon_1', digest(allocator_destroy(rng)))], rng))


def sqlite_step(rng):
    rows = p(0, D, Field(0), D, family=True)
    effects = Ordered((
        Use(p(0, D, Field(0)), False, 'must', (88, 20)),
        Trust(bag(['c.sqlite3_step'], rng)),
        Invalidate(rows, 'must', (88, 20)),
    ))
    return Summary(1, exits(rng,
        Exit('normal', frozenset(), value(rng, Address(p(0, D)), Null()), effects),
        Exit('error', frozenset(), ValueExpr(), effects, bag(SQLITE_ERRORS, rng)),
    ), dependencies=bag([Dependency('c.sqlite3_step', 'e3' * 32)], rng))


def replace_item(rng):
    site = 'holder.replace:3'
    return Summary(2, exits(rng,
        Exit('normal', frozenset(), ValueExpr(), Ordered((
            Alloc(site, Provider(p(1)), 'one', LenConst(8), 'must', (50, 17)),
            Use(p(0, D, Field(0)), False, 'must', (51, 20)),
            Free(p(0, D, Field(0), D), Provider(p(1)), 'one', 'must', (51, 9)),
            Use(p(0, D, Field(0)), True, 'must', (52, 5)),
            Store(p(0, D, Field(0)), value(rng, Fresh(site)), 'must', (52, 5)),
        ))),
        Exit('error', frozenset(), ValueExpr(), Ordered(()), bag(['OutOfMemory'], rng)),
    ), dependencies=bag([Dependency('mem.Allocator.create__anon_2', digest(allocator_create(rng))),
                         Dependency('mem.Allocator.destroy__anon_3', digest(allocator_destroy(rng)))], rng))


def table_callback(rng, *, read_context_after=False):
    callee = p(0, D, Field(1), D, Field(0))
    events = [
        Use(p(0, D, Field(1)), False, 'must', (60, 5)),
        Use(callee, False, 'must', (60, 5)),
        Use(p(0, D, Field(0)), False, 'must', (60, 23)),
        Call(callee, (value(rng, Address(p(0, D, Field(0), D))),), 'must', (60, 5)),
    ]
    if read_context_after:
        events.append(Use(p(0, D, Field(0), D), False, 'must', (61, 5)))
    return Summary(1, exits(rng, Exit('normal', frozenset(), ValueExpr(), Ordered(tuple(events)))))


def optional_release(rng):
    return Summary(2, exits(rng,
        Exit('normal', bag([IsNull(p(1), False)], rng), ValueExpr(),
             Ordered((Free(p(1, D), Provider(p(0)), 'one', 'must', (70, 5)),))),
        Exit('error', bag([IsNull(p(1), True)], rng), ValueExpr(), Ordered(()), bag(['Missing'], rng)),
    ), sensitivity=bag([Sensitivity('constant', p(1))], rng))


def retain_clear(rng):
    return Summary(3, exits(rng, Exit('normal', frozenset(), ValueExpr(), Ordered((
        Free(p(0, D, Field(0), D), Provider(p(1)), 'many', 'may', (80, 9)),
    )))), sensitivity=bag([Sensitivity('constant', p(2))], rng))


EXAMPLES = {
    'allocator_create': allocator_create,
    'allocator_destroy': allocator_destroy,
    'field_getter': field_getter,
    'slice_getter': slice_getter,
    'free_then_read': free_then_read,
    'sqlite_step': sqlite_step,
    'replace_item': replace_item,
    'table_callback': table_callback,
    'optional_release': optional_release,
    'retain_clear': retain_clear,
}

PINNED_DIGESTS = {
    'allocator_create': '03de633601e539ac0451d68b6b78dee2b88829fff8904135d8e6b7c9970f4739',
    'allocator_destroy': '16861eff83f7b01d13ff312cdf866c523041e1c576e9e7f10169e2044199f050',
    'field_getter': '8d8fb2fcca4e67d98f9ba132f6f41ab183c48dd6c36115ebffb508d98dd0a021',
    'free_then_read': 'e03b52175c7f5639735df4def2a4e24c3c6d0d724b5c35346ca70e679086ea20',
    'optional_release': 'bcb57727526a65228073825217fad0630dbbb87ee8e3d6c506638cf9eba66122',
    'replace_item': 'adbf4f0aaa723f6eeb2354d93a65f40620feb08045c3470191879f9bbdebc623',
    'retain_clear': 'ad5ccb0cd9776a420f6369b6d7afd9f197ca467ea521946040d0304e9ad3e9b9',
    'slice_getter': '297dcfdf64e37a32b86035d866e4c8b5f555b2fba448fcc295e0495c05a6a427',
    'sqlite_step': '65f5d725ea199e12a4530e41dbb40903fd67ac7636baaf212ba816313fe61d65',
    'table_callback': '9b8344dd8780ea9b1ed8c24179e3c8ffdbbdb0ba1fabe967f505de7f4fbe3582',
}


def example_digests():
    return {name: digest(build(random.Random(0))) for name, build in EXAMPLES.items()}


class Caller:
    def __init__(self, roots, cells, facts=None, errors=None, concrete=()):
        self.roots = roots
        self.cells = cells
        self.facts = facts or {}
        self.errors = errors or {}
        self.concrete_inputs = frozenset(concrete)

    def root(self, root):
        return self.roots.get(root, UNKNOWN)

    def deref(self, place):
        return self.cells.get((place.token, place.steps), UNKNOWN)

    def overlap(self, left, right):
        if left.token != right.token:
            return ''
        result = 'definite'
        for a, b in zip(left.steps, right.steps):
            if type(a) is not type(b):
                return 'possible'
            if isinstance(a, Elem) and None in (a.index, b.index):
                result = 'possible'
            elif a != b:
                return ''
        if len(left.steps) != len(right.steps) and not (left.family or right.family) and result == 'definite':
            return 'definite'
        return result

    def fact(self, subject):
        return self.facts.get(subject, UNKNOWN)

    def callee_error(self, site):
        return self.errors.get(site, UNKNOWN)

    def concrete(self, item):
        return item in self.concrete_inputs


def argument_cells(*pointees):
    roots = {Param(i): frozenset({('arg', i)}) for i in range(len(pointees))}
    cells = {(('arg', i), ()): frozenset(targets) for i, targets in enumerate(pointees)}
    return roots, cells


def random_path(rng, parameters, *, roots=('param', 'global', 'result'), family=True):
    kind = rng.choice(roots if parameters else [r for r in roots if r != 'param'] or ['global'])
    root = Param(rng.randrange(parameters)) if kind == 'param' else Global(rng.choice(['g.a', 'g.b'])) if kind == 'global' else Result()
    steps = []
    for _ in range(rng.randrange(5)):
        options = [Field(rng.randrange(3)), Elem(rng.choice([None, 0, 1])), Slice('ptr')]
        if sum(isinstance(s, Deref) for s in steps) < DEPTH_LIMIT:
            options.append(D)
        steps.append(rng.choice(options))
    if rng.random() < 0.2:
        steps.append(Slice('len'))
    return Path(root, tuple(steps), family and rng.random() < 0.1)


def random_location(rng):
    return (rng.randrange(1, 200), rng.randrange(1, 80))


def random_value(rng, parameters):
    atoms = [rng.choice([lambda: Address(random_path(rng, parameters)), lambda: Fresh(rng.choice(['s1', 's2'])),
                         lambda: Int(rng.randrange(3)), lambda: Bool(rng.random() < 0.5), Null, Poison])()
             for _ in range(rng.randrange(3))]
    return ValueExpr(frozenset(atoms))


def random_event(rng, parameters):
    certainty = rng.choice(['must', 'may'])
    at = random_location(rng)
    provider = Provider(random_path(rng, parameters, roots=('param', 'global'), family=False))
    choice = rng.randrange(9)
    if choice == 0:
        return Use(random_path(rng, parameters), rng.random() < 0.3, certainty, at)
    if choice == 1:
        return Free(random_path(rng, parameters), provider, rng.choice(['one', 'many']), certainty, at)
    if choice == 2:
        return Invalidate(random_path(rng, parameters), certainty, at)
    if choice == 3:
        length = rng.choice([LenConst(rng.randrange(16)), LenUnknown()]
                            + ([LenOf(random_path(rng, parameters, roots=('param',), family=False))] if parameters else []))
        return Alloc(rng.choice(['s1', 's2']), provider, rng.choice(['one', 'many']), length, certainty, at)
    if choice == 4:
        return Store(random_path(rng, parameters), random_value(rng, parameters), certainty, at)
    if choice == 5:
        return Call(random_path(rng, parameters), tuple(random_value(rng, parameters) for _ in range(rng.randrange(3))), certainty, at)
    if choice == 6:
        return Diag(rng.choice(['R1', 'R2', 'R4']), at, random_location(rng), random_location(rng), certainty)
    if choice == 7:
        return Unproven(rng.choice(['maybe-dead', 'unknown-provenance']), rng.choice([None, at]))
    return Trust(frozenset(rng.sample(['a', 'b', 'c'], rng.randrange(1, 3))))


def random_guard(rng, parameters):
    predicates = []
    for _ in range(rng.randrange(3)):
        if parameters and rng.random() < 0.75:
            subject = random_path(rng, parameters, roots=('param',), family=False)
            predicates.append(rng.choice([Eq(subject, Int(rng.randrange(3))), Eq(subject, Bool(rng.random() < 0.5)),
                                          IsNull(subject, rng.random() < 0.5), HasTag(subject, rng.randrange(3))]))
        else:
            predicates.append(CalleeError(rng.choice(['c1', 'c2']), rng.choice([None, 'OutOfMemory'])))
    return frozenset(predicates)


def random_summary(rng, *, parameters=None, provenance=None, max_events=8):
    parameters = rng.randrange(4) if parameters is None else parameters
    out = []
    for kind in rng.sample(['normal', 'error', 'unknown'], rng.randrange(1, 4)):
        events = tuple(random_event(rng, parameters) for _ in range(rng.randrange(max_events)))
        effects = Ordered(events) if rng.random() < 0.85 else Footprint(frozenset(events))
        errors = frozenset()
        if kind == 'error':
            errors = ANY_ERROR if rng.random() < 0.2 else frozenset(rng.sample(['A', 'B', 'OutOfMemory'], rng.randrange(1, 3)))
        out.append(Exit(kind, random_guard(rng, parameters), random_value(rng, parameters), effects, errors))
    sensitivity = frozenset(Sensitivity(rng.choice(['constant', 'length', 'provider', 'container', 'liveness']),
                                        random_path(rng, parameters, roots=('param', 'global'), family=False))
                            for _ in range(rng.randrange(3)))
    dependencies = frozenset(Dependency(rng.choice(['f', 'g']), rng.choice(['ab', 'cd']) * 32) for _ in range(rng.randrange(3)))
    if provenance is None:
        provenance = Inferred() if rng.random() < 0.7 else Declared(rng.choice(['trusted', 'checked']), Binding(
            'std:x.zig', 'x.f', frozenset({'fn () void'}), 'ef' * 32, TARGET))
    return Summary(parameters, frozenset(out), sensitivity, dependencies, provenance)


def shuffled_json(obj, rng):
    if isinstance(obj, dict):
        items = [(key, shuffled_json(value, rng)) for key, value in obj.items()]
        rng.shuffle(items)
        return dict(items)
    if isinstance(obj, list):
        return [shuffled_json(item, rng) for item in obj]
    return obj


SET_KEYS = {'exits', 'sensitivity', 'dependencies', 'guard', 'result', 'footprint', 'errors', 'signatures', 'ids', 'value'}


def shuffle_sets(obj, rng, key=None):
    if isinstance(obj, dict):
        return {k: shuffle_sets(v, rng, k) for k, v in obj.items()}
    if isinstance(obj, list):
        items = [shuffle_sets(item, rng) for item in obj]
        if key in SET_KEYS:
            rng.shuffle(items)
        elif key == 'args':
            items = [shuffle_sets(item, rng, 'value') for item in obj]
        return items
    return obj


class SerializationTests(unittest.TestCase):
    def test_examples_round_trip_and_digest_is_construction_order_independent(self):
        for name, build in EXAMPLES.items():
            with self.subTest(name):
                reference = build(random.Random(0))
                encoded = canonical_bytes(reference)
                self.assertEqual(parse(encoded), reference)
                self.assertEqual(canonical_bytes(parse(encoded)), encoded)
                for seed in range(1, 6):
                    self.assertEqual(digest(build(random.Random(seed))), digest(reference))

    def test_examples_digests_are_pinned(self):
        self.assertEqual(example_digests(), PINNED_DIGESTS)

    def test_digest_is_stable_across_hash_seeds(self):
        code = 'import json, test_summary; print(json.dumps(test_summary.example_digests(), sort_keys=True))'
        directory = FilePath(__file__).resolve().parent
        seen = []
        for seed in ('0', '1', '4242'):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            run = subprocess.run([sys.executable, '-B', '-c', code], cwd=directory, env=env, capture_output=True, text=True, check=True,
                                 timeout=120)
            seen.append(json.loads(run.stdout))
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(seen[0], seen[2])
        self.assertEqual(seen[0], example_digests())

    def test_random_summaries_round_trip_under_shuffled_json(self):
        rng = random.Random(7)
        for _ in range(150):
            summary = random_summary(rng)
            obj = to_json(summary)
            self.assertEqual(from_json(json.loads(json.dumps(obj))), summary)
            reordered = shuffled_json(shuffle_sets(obj, rng), rng)
            text = json.dumps(reordered)
            self.assertEqual(parse(text), summary)
            self.assertEqual(digest(parse(text)), digest(summary))

    def test_event_order_is_semantic(self):
        rng = random.Random(0)
        summary = free_then_read(rng)
        swapped = free_then_read(rng, reversed_order=True)
        self.assertNotEqual(summary, swapped)
        self.assertNotEqual(digest(summary), digest(swapped))
        call_args = table_callback(rng)
        exit, = call_args.exits
        call = exit.effects.events[-1]
        two = Call(call.callee, (ValueExpr(frozenset({Int(1)})), ValueExpr(frozenset({Int(2)}))), 'must', call.at)
        flipped = Call(call.callee, tuple(reversed(two.args)), 'must', call.at)
        self.assertNotEqual(canonical_text(to_json(Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((two,)))})))),
                            canonical_text(to_json(Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((flipped,)))})))))

    def test_footprint_order_is_not_semantic(self):
        events = [Use(p(0, D, Elem(i)), False, 'must', (1, i)) for i in range(5)]
        one = Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Footprint(frozenset(events)))}))
        two = Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Footprint(frozenset(reversed(events))))}))
        self.assertEqual(digest(one), digest(two))


def mutate(obj, path, value):
    target = obj
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return obj


class StrictParserTests(unittest.TestCase):
    def base(self):
        return to_json(replace_item(random.Random(0)))

    def assertRejected(self, obj):
        with self.assertRaises(SummaryError):
            from_json(obj)

    def normal_exit(self, obj):
        return next(item for item in obj['exits'] if item['kind'] == 'normal')

    def test_unknown_fields_are_errors(self):
        obj = self.base()
        obj['extra'] = 1
        self.assertRejected(obj)
        obj = self.base()
        self.normal_exit(obj)['ordered'][0]['note'] = 'x'
        self.assertRejected(obj)
        obj = self.base()
        self.normal_exit(obj)['ordered'][1]['path']['steps'].append({'payload': 0})
        self.assertRejected(obj)

    def test_wrong_types_are_errors(self):
        obj = self.base()
        self.normal_exit(obj)['ordered'][1]['path']['root'] = {'param': True}
        self.assertRejected(obj)
        obj = self.base()
        self.normal_exit(obj)['ordered'][1]['write'] = 0
        self.assertRejected(obj)
        obj = self.base()
        self.normal_exit(obj)['ordered'][1]['at'] = [51, '20']
        self.assertRejected(obj)
        obj = self.base()
        obj['parameters'] = '2'
        self.assertRejected(obj)
        obj = self.base()
        self.normal_exit(obj)['ordered'][0]['certainty'] = 'always'
        self.assertRejected(obj)
        with self.assertRaises(SummaryError):
            parse(canonical_bytes(replace_item(random.Random(0))).replace(b'[50,17]', b'[50.0,17]'))

    def test_out_of_range_depth_and_param_are_errors(self):
        deep = {'root': {'param': 0}, 'steps': ['deref'] * (DEPTH_LIMIT + 1), 'family': False}
        obj = self.base()
        self.normal_exit(obj)['ordered'][1]['path'] = deep
        self.assertRejected(obj)
        with self.assertRaises(SummaryError):
            Path(Param(0), (D,) * (DEPTH_LIMIT + 1))
        obj = self.base()
        self.normal_exit(obj)['ordered'][1]['path']['root'] = {'param': 2}
        self.assertRejected(obj)
        with self.assertRaises(SummaryError):
            Path(Param(0), (Slice('len'), D))

    def test_structural_errors(self):
        obj = self.base()
        obj['exits'].append(obj['exits'][0])
        self.assertRejected(obj)
        obj = self.base()
        obj['schema'] = 'ownership-summary/0'
        self.assertRejected(obj)
        obj = self.base()
        error = next(item for item in obj['exits'] if item['kind'] == 'error')
        del error['errors']
        self.assertRejected(obj)
        obj = self.base()
        self.normal_exit(obj)['errors'] = ['A']
        self.assertRejected(obj)
        obj = self.base()
        self.normal_exit(obj)['footprint'] = []
        self.assertRejected(obj)
        obj = self.base()
        obj['dependencies'][0]['digest'] = 'AB' * 32
        self.assertRejected(obj)
        with self.assertRaises(SummaryError):
            parse('{"schema": "a", "schema": "b"}')
        with self.assertRaises(SummaryError):
            parse(b'{"schema": ')
        obj = self.base()
        self.normal_exit(obj)['ordered'][0]['event'] = ['use']
        self.assertRejected(obj)
        with self.assertRaises(SummaryError):
            Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered(())),
                                  Exit('normal', frozenset(), ValueExpr(frozenset({Poison()})), Ordered(()))}))

    def test_declared_binding_round_trip(self):
        summary = allocator_destroy(random.Random(0))
        obj = to_json(summary)
        self.assertEqual(obj['provenance']['kind'], 'declared-trusted')
        self.assertEqual(sorted(obj['provenance']['binding']), ['declaration_sha256', 'qualified_name', 'signatures', 'source', 'target'])
        obj['provenance']['binding']['signatures'] = []
        self.assertRejected(obj)


class NormalizationTests(unittest.TestCase):
    def test_reads_deduplicate_only_between_invalidations(self):
        x = Use(p(0, D), False, 'must', (1, 1))
        w = Use(p(0, D), True, 'must', (2, 1))
        free = Free(p(1, D), Provider(p(2)), 'one', 'must', (3, 1))
        summary = Summary(3, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((x, x, free, x, x, w, w, x)))}))
        exit, = normalize(summary).exits
        self.assertEqual(exit.effects.events, (x, free, x, w, w, x))

    def test_collapse_past_limit_and_idempotence(self):
        events = tuple(Use(p(0, D, Elem(i)), False, 'must', (1, i)) for i in range(FOOTPRINT_LIMIT))
        at_limit = Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered(events))}))
        self.assertIsInstance(next(iter(normalize(at_limit).exits)).effects, Ordered)
        over = Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered(events + (events[0], events[1], Use(p(0), False, 'must', (2, 2)))))}))
        exit, = normalize(over).exits
        self.assertIsInstance(exit.effects, Footprint)
        self.assertEqual(len(exit.effects.events), FOOTPRINT_LIMIT + 1)
        rng = random.Random(3)
        for _ in range(60):
            summary = random_summary(rng, max_events=80)
            once = normalize(summary)
            self.assertEqual(normalize(once), once)
            self.assertTrue(conservative(once, summary))
            self.assertTrue(conservative(summary, once))


class JoinAndOrderTests(unittest.TestCase):
    def test_join_properties(self):
        rng = random.Random(11)
        for _ in range(300):
            parameters = rng.randrange(3)
            provenance = Inferred()
            a = random_summary(rng, parameters=parameters, provenance=provenance)
            b = random_summary(rng, parameters=parameters, provenance=provenance)
            ab, ba = join(a, b), join(b, a)
            self.assertEqual(digest(ab), digest(ba))
            self.assertEqual(join(a, a), normalize(a))
            self.assertTrue(conservative(ab, a), (to_json(a), to_json(b)))
            self.assertTrue(conservative(ab, b))
            self.assertEqual({exit.kind for exit in ab.exits}, {exit.kind for exit in a.exits} | {exit.kind for exit in b.exits})

    def test_footprint_join_keeps_both_certainties(self):
        must = Free(p(0, D), Provider(p(1)), 'one', 'must', (5, 5))
        may = dataclasses.replace(must, certainty='may')
        footprint = Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(), Footprint(frozenset({must, may})))}))
        self.assertEqual(join(footprint, footprint), footprint)
        alone = Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(), Footprint(frozenset({must})))}))
        exit, = join(alone, Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(), Footprint(frozenset()))}))).exits
        self.assertEqual(exit.effects.events, frozenset({may}))

    def test_must_only_when_all_arms_agree(self):
        free = Free(p(0, D), Provider(p(1)), 'one', 'must', (5, 5))
        invalidate = Invalidate(p(0, D, Field(0), D, family=True), 'must', (6, 5))
        use = Use(p(0, D), False, 'must', (7, 5))
        one = Summary(2, frozenset({Exit('normal', frozenset({IsNull(p(1), False)}), ValueExpr(), Ordered((free, invalidate, use)))}))
        two = Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((invalidate, use)))}))
        three = Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(),
                                           Ordered((dataclasses.replace(invalidate, certainty='may'), use)))}))
        exit, = join(one, two).exits
        self.assertEqual(exit.effects.events, (Free(p(0, D), Provider(p(1)), 'one', 'may', (5, 5)), invalidate, use))
        exit, = join(one, three).exits
        self.assertEqual(exit.effects.events, (Free(p(0, D), Provider(p(1)), 'one', 'may', (5, 5)),
                                               dataclasses.replace(invalidate, certainty='may'), use))
        self.assertEqual(exit.guard, frozenset())

    def test_exits_never_merge_across_kinds(self):
        rng = random.Random(0)
        create = allocator_create(rng)
        joined = join(create, create)
        self.assertEqual({exit.kind for exit in joined.exits}, {'normal', 'error'})
        error_only = Summary(1, frozenset({Exit('error', frozenset(), ValueExpr(), Ordered(()), frozenset({'Busy'}))}),
                             provenance=create.provenance)
        joined = join(create, error_only)
        self.assertEqual(joined.exit('error').errors, frozenset({'Busy', 'OutOfMemory'}))
        self.assertEqual(joined.exit('normal'), create.exit('normal'))
        self.assertFalse(conservative(Summary(1, frozenset({dataclasses.replace(create.exit('normal'), kind='unknown')})), create))

    def test_conservative_order(self):
        rng = random.Random(0)
        inferred = allocator_destroy(rng)
        declared_may = Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((
            Use(p(1, D), True, 'must', (20, 5)),
            Free(p(1, D), Provider(p(0)), 'one', 'may', (21, 5)),
        )))}), provenance=inferred.provenance)
        self.assertTrue(conservative(declared_may, inferred))
        self.assertFalse(conservative(inferred, declared_may))
        weaker_guard = optional_release(rng)
        stronger = Summary(2, frozenset({dataclasses.replace(e, guard=e.guard | {Eq(p(0), Int(1))}) for e in weaker_guard.exits}),
                           sensitivity=weaker_guard.sensitivity)
        self.assertTrue(conservative(weaker_guard, stronger))
        self.assertFalse(conservative(stronger, weaker_guard))
        rng = random.Random(5)
        for _ in range(200):
            a = random_summary(rng)
            self.assertTrue(conservative(a, a))
            b = join(a, random_summary(rng, parameters=a.parameters, provenance=a.provenance))
            c = join(b, random_summary(rng, parameters=a.parameters, provenance=a.provenance))
            self.assertTrue(conservative(b, a))
            if conservative(c, b):
                self.assertTrue(conservative(c, a))

    def test_extra_must_store_is_not_conservative(self):
        base = field_getter(random.Random(0))
        store = Store(p(0, D, Field(0)), ValueExpr(frozenset({Null()})), 'must', (3, 3))
        exit, = base.exits
        with_store = Summary(1, frozenset({dataclasses.replace(exit, effects=Ordered((store,)))}))
        self.assertFalse(conservative(with_store, base))
        self.assertTrue(conservative(Summary(1, frozenset({dataclasses.replace(exit, effects=Ordered((dataclasses.replace(store, certainty='may'),)))})), base))


class SubstitutionTests(unittest.TestCase):
    def test_aliasing_pair_orders_free_before_use(self):
        rng = random.Random(0)
        summary = free_then_read(rng)
        roots, cells = argument_cells({'heap:gpa'}, {'heap:obj'}, {'heap:obj'})
        caller = Caller(roots, cells)
        result = applicability(summary, caller, strict=True)
        self.assertIsInstance(result, Applicable)
        (exit, truth, events), = result.exits
        self.assertIs(truth, True)
        self.assertEqual([type(item.event) for item in events], [Free, Trust, Use])
        freed = events[0].resolution(p(1, D))
        read = events[2].resolution(p(2, D))
        self.assertEqual(freed, read)
        self.assertEqual(freed, frozenset({Place('heap:obj')}))
        self.assertEqual(events[0].resolution(p(0)), frozenset({Place(('arg', 0))}))
        reversed_events = applicability(free_then_read(rng, reversed_order=True), caller, strict=True).exits[0][2]
        self.assertEqual([type(item.event) for item in reversed_events], [Use, Free, Trust])

    def test_projection_and_unknown_deref(self):
        rng = random.Random(0)
        summary = slice_getter(rng)
        roots, cells = argument_cells({'heap:entry'})
        cells[('heap:entry', (Field(1), Slice('ptr')))] = frozenset({'heap:key'})
        exit, = summary.exits
        use, = substitute(exit.effects.events, Caller(roots, cells))
        self.assertEqual(use.resolution(p(0, D, Field(1))), frozenset({Place('heap:entry', (Field(1),))}))
        roots, cells = argument_cells({'heap:entry'})
        del cells[(('arg', 0), ())]
        use, = substitute(exit.effects.events, Caller(roots, cells))
        self.assertIs(use.resolution(p(0, D, Field(1))), UNKNOWN)

    def test_store_then_load_through_other_root_falls_back_when_aliased(self):
        store = Store(p(0, D, Field(0)), ValueExpr(frozenset({Null()})), 'must', (1, 1))
        load = Use(p(1, D, Field(0), D), False, 'must', (2, 1))
        summary = Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((store, load)))}))
        roots, cells = argument_cells({'heap:box'}, {'heap:box'})
        cells[('heap:box', (Field(0),))] = frozenset({'heap:payload'})
        self.assertEqual(applicability(summary, Caller(roots, cells), strict=False), Fallback('alias'))
        roots, cells = argument_cells({'heap:a'}, {'heap:b'})
        cells[('heap:b', (Field(0),))] = frozenset({'heap:payload'})
        self.assertIsInstance(applicability(summary, Caller(roots, cells), strict=False), Applicable)
        reordered = Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((load, store)))}))
        roots, cells = argument_cells({'heap:box'}, {'heap:box'})
        cells[('heap:box', (Field(0),))] = frozenset({'heap:payload'})
        self.assertIsInstance(applicability(reordered, Caller(roots, cells), strict=False), Applicable)

    def test_same_root_different_pointer_fields_count_as_different_bases(self):
        store = Store(p(0, D, Field(0), D), ValueExpr(frozenset({Int(1)})), 'must', (1, 1))
        load = Use(p(0, D, Field(1), D, Field(0), D), False, 'must', (2, 1))
        summary = Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((store, load)))}))
        roots, cells = argument_cells({'heap:pair'})
        cells[('heap:pair', (Field(0),))] = frozenset({'heap:shared'})
        cells[('heap:pair', (Field(1),))] = frozenset({'heap:shared'})
        cells[('heap:shared', (Field(0),))] = frozenset({'heap:x'})
        self.assertEqual(applicability(summary, Caller(roots, cells), strict=False), Fallback('alias'))
        same_base = Summary(1, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((
            Store(p(0, D, Field(0)), ValueExpr(), 'must', (1, 1)), Use(p(0, D, Field(0), D), False, 'must', (2, 1)))))}))
        self.assertIsInstance(applicability(same_base, Caller(roots, cells), strict=False), Applicable)

    def test_callback_writes_reachable_context(self):
        rng = random.Random(0)
        roots, cells = argument_cells({'stack:hook'})
        cells[('stack:hook', (Field(1),))] = frozenset({'global:vtable'})
        cells[('stack:hook', (Field(0),))] = frozenset({'heap:ctx'})
        result = applicability(table_callback(rng), Caller(roots, cells), strict=False)
        self.assertIsInstance(result, Applicable)
        call = result.exits[0][2][-1]
        self.assertEqual(call.resolution(p(0, D, Field(1), D, Field(0))), frozenset({Place('global:vtable', (Field(0),))}))
        self.assertEqual(call.resolution(p(0, D, Field(0), D, family=True)), frozenset({Place('heap:ctx', family=True)}))
        self.assertEqual(applicability(table_callback(rng, read_context_after=True), Caller(roots, cells), strict=False),
                         Fallback('alias'))

    def test_strict_parameter_write_before_other_parameter_read(self):
        write = Use(p(0, D), True, 'must', (1, 1))
        read = Use(p(1, D), False, 'must', (2, 1))
        summary = Summary(2, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered((write, read)))}))
        aliased = Caller(*argument_cells({'heap:x'}, {'heap:x'}))
        disjoint = Caller(*argument_cells({'heap:x'}, {'heap:y'}))
        self.assertEqual(applicability(summary, aliased, strict=True), Fallback('strict'))
        self.assertIsInstance(applicability(summary, aliased, strict=False), Applicable)
        self.assertIsInstance(applicability(summary, disjoint, strict=True), Applicable)

    def test_footprint_applies_only_without_use_invalidate_overlap(self):
        events = tuple(Use(p(0, D, Elem(i)), False, 'must', (1, i)) for i in range(FOOTPRINT_LIMIT))
        free = Free(p(1, D), Provider(p(2)), 'many', 'must', (9, 9))
        summary = normalize(Summary(3, frozenset({Exit('normal', frozenset(), ValueExpr(), Ordered(events + (free,)))})))
        self.assertIsInstance(next(iter(summary.exits)).effects, Footprint)
        disjoint = Caller(*argument_cells({'heap:items'}, {'heap:other'}, {'heap:gpa'}))
        same = Caller(*argument_cells({'heap:items'}, {'heap:items'}, {'heap:gpa'}))
        self.assertIsInstance(applicability(summary, disjoint, strict=False), Applicable)
        self.assertEqual(applicability(summary, same, strict=False), Fallback('footprint'))

    def test_sensitivity(self):
        rng = random.Random(0)
        roots, cells = argument_cells({'heap:list'}, {'heap:gpa'}, set())
        clear = retain_clear(rng)
        self.assertIsInstance(applicability(clear, Caller(roots, cells), strict=False), Applicable)
        concrete = Caller(roots, cells, facts={p(2): Bool(True)}, concrete={Sensitivity('constant', p(2))})
        self.assertEqual(applicability(clear, concrete, strict=False), Fallback('sensitivity'))
        release = optional_release(rng)
        roots, cells = argument_cells({'heap:gpa'}, {'heap:item'})
        known_null = Caller(roots, cells, facts={p(1): Null()}, concrete={Sensitivity('constant', p(1))})
        result = applicability(release, known_null, strict=False)
        self.assertEqual([(exit.kind, truth) for exit, truth, _ in result.exits], [('error', True)])
        known_set = Caller(roots, cells, facts={p(1): NonNull()}, concrete={Sensitivity('constant', p(1))})
        self.assertEqual([(exit.kind, truth) for exit, truth, _ in applicability(release, known_set, strict=False).exits],
                         [('normal', True)])
        unknown = Caller(roots, cells)
        self.assertEqual([(exit.kind, truth) for exit, truth, _ in applicability(release, unknown, strict=False).exits],
                         [('normal', UNKNOWN), ('error', UNKNOWN)])

    def test_guard_is_three_valued(self):
        guard = frozenset({Eq(p(0), Int(3)), HasTag(p(1, D), 2), CalleeError('call:7', 'OutOfMemory')})
        facts = {p(0): Int(3), p(1, D): Tag(2)}
        self.assertIs(evaluate_guard(guard, Caller({}, {}, facts, {'call:7': 'OutOfMemory'})), True)
        self.assertIs(evaluate_guard(guard, Caller({}, {}, facts, {'call:7': None})), False)
        self.assertIs(evaluate_guard(guard, Caller({}, {}, facts)), UNKNOWN)
        self.assertIs(evaluate_guard(guard, Caller({}, {}, {p(0): Int(4)})), False)
        self.assertIs(evaluate_guard(frozenset(), Caller({}, {})), True)
        with self.assertRaises(SummaryError):
            evaluate_guard(frozenset({Eq(p(0), Int(3))}), Caller({}, {}, {p(0): Bool(True)}))
        self.assertNotEqual(Int(1), Bool(True))


if __name__ == '__main__':
    unittest.main()
