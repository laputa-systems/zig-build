import argparse
import json
import statistics
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import summary_diff
from summary_diff import MODES, Bundle, score
from process import run_cli


TOP = 20


def profile_worker(export: Path, request: dict) -> None:
    import dataclasses
    from checker import Checker, canonical, state_signature

    class Profiler(Checker):
        def check(self, name):
            self.inclusive: dict[str, int] = {}
            self.exclusive: dict[str, int] = {}
            self.calls: dict[str, int] = {}
            self.contexts: dict[str, set[int]] = {}
            self.argument_contexts: dict[str, set[int]] = {}
            self.attributed = 0
            self.frames: list[str] = []
            self.frame_visits: dict[tuple[str, str], int] = {}
            self.fallbacks: dict[tuple[str, str], int] = {}
            self.applied: dict[str, int] = {}
            self.pending_reason: str | None = None
            self.replaying = 0
            if self.engine is not None:
                self.observe_engine(self.engine)
            return super().check(name)

        def observe_engine(self, engine) -> None:
            apply, fall, run = engine.apply, engine.fall, engine.run
            callees: list[str] = []

            def observed_apply(state, node, args, name, frame):
                callees.append(name)
                try:
                    return apply(state, node, args, name, frame)
                finally:
                    callees.pop()

            def observed_fall(state, reason):
                outcome = fall(state, reason)
                if outcome is None:
                    self.pending_reason = reason
                    key = (callees[-1], reason)
                    self.fallbacks[key] = self.fallbacks.get(key, 0) + 1
                return outcome

            def observed_run(state, replay, entry, node, args, name, frame_id, actuals):
                self.attribute()
                self.applied[name] = self.applied.get(name, 0) + 1
                self.replaying += 1
                try:
                    return run(state, replay, entry, node, args, name, frame_id, actuals)
                finally:
                    self.attribute()
                    self.replaying -= 1
            engine.apply, engine.fall, engine.run = observed_apply, observed_fall, observed_run

        def attribute(self) -> None:
            pending = self.visits - self.attributed
            if not pending:
                return
            self.attributed = self.visits
            for instance in set(self.active):
                self.inclusive[instance] = self.inclusive.get(instance, 0) + pending
            if self.active:
                self.exclusive[self.active[-1]] = self.exclusive.get(self.active[-1], 0) + pending
                frame = (self.active[-1], 'replay' if self.replaying else self.frames[-1] if self.frames else 'root')
                self.frame_visits[frame] = self.frame_visits.get(frame, 0) + pending

        def visit(self):
            allowed = super().visit()
            self.attribute()
            return allowed

        def function(self, fn, state, args, frame):
            self.attribute()
            reason = self.pending_reason
            self.frames.append('root' if len(self.active) <= 1 else 'interpreted' if reason is None else 'fallback:' + reason)
            self.pending_reason = None
            try:
                return self.profiled_function(fn, state, args, frame)
            finally:
                self.attribute()
                self.frames.pop()

        def profiled_function(self, fn, state, args, frame):
            cache = {}
            arguments = tuple(canonical(argument, cache) for argument in args)
            self.calls[fn.name] = self.calls.get(fn.name, 0) + 1
            self.contexts.setdefault(fn.name, set()).add(
                hash((state_signature(dataclasses.replace(state, callers=[]), cache=cache), arguments)))
            self.argument_contexts.setdefault(fn.name, set()).add(hash(arguments))
            return super().function(fn, state, args, frame)

    functions, roots, build = summary_diff.worker_setup(export, request)
    for root in roots:
        checker = build(Profiler)
        report = checker.check(root)
        checker.attribute()
        instances = sorted(set(checker.inclusive) | set(checker.calls))
        engine = None
        if checker.engine is not None:
            engine = {'applied': sum(checker.applied.values()),
                      'frames': [[summary_diff.instance_name(functions, instance), frame, visits]
                                 for (instance, frame), visits in sorted(checker.frame_visits.items())],
                      'fallbacks': [[summary_diff.instance_name(functions, instance), reason, calls]
                                    for (instance, reason), calls in sorted(checker.fallbacks.items())]}
        print(json.dumps({
            'root': root, 'name': summary_diff.instance_name(functions, root), 'visits': report['visits'],
            'verdict': report['verdict'], 'unproven': report['unproven'], 'engine': engine,
            'instances': {instance: {'name': summary_diff.instance_name(functions, instance),
                                     'inclusive': checker.inclusive.get(instance, 0), 'exclusive': checker.exclusive.get(instance, 0),
                                     'calls': checker.calls.get(instance, 0), 'contexts': len(checker.contexts.get(instance, ())),
                                     'argument_contexts': len(checker.argument_contexts.get(instance, ()))}
                          for instance in instances}}, sort_keys=True), flush=True)


def percentile(ordered: Sequence[int], fraction: float) -> int:
    return ordered[max(0, -(-int(fraction * 1000) * len(ordered) // 1000) - 1)]


def distribution(values: Sequence[int]) -> dict:
    ordered = sorted(values)
    if not ordered:
        return {}
    return {'roots': len(ordered), 'min': ordered[0], 'median': statistics.median_low(ordered),
            'p90': percentile(ordered, 0.9), 'p99': percentile(ordered, 0.99), 'max': ordered[-1], 'total': sum(ordered)}


COUNTS = ('inclusive', 'exclusive', 'calls', 'contexts', 'argument_contexts')


def aggregate(lines: Sequence[Mapping]) -> dict:
    totals: dict[str, dict] = {}
    for line in lines:
        for identity, counts in line['instances'].items():
            entry = totals.setdefault(counts['name'], dict.fromkeys(COUNTS, 0) | {'instances': set(), 'roots': 0})
            for key in COUNTS:
                entry[key] += counts[key]
            entry['instances'].add(identity)
            entry['roots'] += 1
    total = sum(line['visits'] for line in lines)
    top = sorted(totals.items(), key=lambda item: (-item[1]['exclusive'], item[0]))[:TOP]
    reuse = sorted(totals.items(), key=lambda item: (-item[1]['calls'], item[0]))[:TOP]
    budget_roots = []
    for line in lines:
        if 'budget:visits' not in line['unproven']:
            continue
        callees = [counts for identity, counts in line['instances'].items() if identity != line['root']]
        inclusive = max(callees, key=lambda counts: (counts['inclusive'], counts['name']), default=None)
        exclusive = max(line['instances'].values(), key=lambda counts: (counts['exclusive'], counts['name']), default=None)
        budget_roots.append({
            'export': line['export'], 'root': line['name'], 'visits': line['visits'],
            'top_callee_inclusive': None if inclusive is None else [inclusive['name'], inclusive['inclusive']],
            'top_instance_exclusive': None if exclusive is None else [exclusive['name'], exclusive['exclusive']]})

    engine = aggregate_engine(lines)

    def reuse_of(entry: Mapping, key: str) -> float:
        return 1 - entry[key] / entry['calls'] if entry['calls'] else 0.0
    every = {key: sum(entry[key] for entry in totals.values()) for key in ('calls', 'contexts', 'argument_contexts')}
    return {
        'visits_per_root': distribution([line['visits'] for line in lines]),
        'top_exclusive': [{'instance': name, 'exclusive': entry['exclusive'], 'share': entry['exclusive'] / total if total else 0.0,
                           'inclusive': entry['inclusive'], 'instances': len(entry['instances']), 'roots': entry['roots']}
                          for name, entry in top],
        'top_share': sum(entry['exclusive'] for _, entry in top) / total if total else 0.0,
        'calls': every['calls'], 'distinct_entry_contexts': every['contexts'],
        'distinct_argument_contexts': every['argument_contexts'],
        'top_calls': [{'instance': name, 'calls': entry['calls'], 'instances': len(entry['instances']),
                       'distinct_entry_contexts': entry['contexts'], 'reuse': reuse_of(entry, 'contexts'),
                       'distinct_argument_contexts': entry['argument_contexts'], 'argument_reuse': reuse_of(entry, 'argument_contexts')}
                      for name, entry in reuse],
        'budget_roots': sorted(budget_roots, key=lambda item: (-item['visits'], item['export'], item['root'])),
    } | ({'engine': engine} if engine is not None else {})


def aggregate_engine(lines: Sequence[Mapping]) -> dict | None:
    engines = [line['engine'] for line in lines if line.get('engine') is not None]
    if not engines:
        return None
    frames: dict[str, int] = {}
    callees: dict[tuple[str, str], int] = {}
    fallbacks: dict[str, int] = {}
    fallback_callees: dict[tuple[str, str], int] = {}
    for engine in engines:
        for name, frame, visits in engine['frames']:
            frames[frame] = frames.get(frame, 0) + visits
            if frame.startswith('fallback:'):
                callees[name, frame] = callees.get((name, frame), 0) + visits
        for name, reason, calls in engine['fallbacks']:
            fallbacks[reason] = fallbacks.get(reason, 0) + calls
            fallback_callees[name, reason] = fallback_callees.get((name, reason), 0) + calls
    return {
        'applied': sum(engine['applied'] for engine in engines),
        'visits_by_frame': dict(sorted(frames.items(), key=lambda item: (-item[1], item[0]))),
        'fallbacks': dict(sorted(fallbacks.items(), key=lambda item: (-item[1], item[0]))),
        'top_fallback_visits': [{'instance': name, 'frame': frame, 'visits': visits}
                                for (name, frame), visits in sorted(callees.items(), key=lambda item: (-item[1], item[0]))[:TOP]],
        'top_fallback_calls': [{'instance': name, 'reason': reason, 'calls': calls}
                               for (name, reason), calls in sorted(fallback_callees.items(), key=lambda item: (-item[1], item[0]))[:TOP]],
    }


def profile(bundle: Bundle, budget: int, alternatives: int, configuration: str, jobs: int, scratch: Path) -> dict:
    work = [(export, summary_diff.worker_request(export, strict, budget, alternatives, configuration))
            for export in bundle.exports for strict, _ in MODES]
    results = summary_diff.run_requests(Path(__file__).resolve(), bundle.exports, [request for _, request in work], scratch / 'runs', jobs)
    modes = {}
    incomplete = []
    for strict, mode in MODES:
        lines = []
        for (export, request), result in zip(work, results, strict=True):
            if request['strict'] != strict:
                continue
            if isinstance(result, str):
                incomplete.append(f'{export.label} {mode}: {result}')
                continue
            lines.extend(dict(line, export=export.label) for line in result)
        modes[mode] = aggregate(sorted(lines, key=lambda line: (line['export'], line['root'])))
    return bundle.identity | {'visit_budget': budget, 'alternative_bound': alternatives, 'configuration': configuration,
                              'exports': len(bundle.exports), 'incomplete': incomplete, 'modes': modes}


def table(summary: Mapping) -> str:
    lines = [f'visit profile, {summary["configuration"]} summaries: {summary["format"]} {summary["bundle"]}',
             f'budget {summary["visit_budget"]} visits, alternative bound {summary["alternative_bound"]}, {summary["exports"]} exports']
    for failure in summary['incomplete']:
        lines.append(f'incomplete: {failure}')
    for mode, data in summary['modes'].items():
        spread = data['visits_per_root']
        lines.append('')
        lines.append(f'== {mode} mode')
        if not spread:
            lines.append('no roots')
            continue
        lines.append('visits per root: ' + ', '.join(f'{key} {spread[key]}' for key in ('roots', 'min', 'median', 'p90', 'p99', 'max', 'total')))
        lines.append(f'top {TOP} qualified names by exclusive visits take {data["top_share"]:.1%} of all visits '
                     '(instances: distinct instance identities merged under the name; roots: root checks that reached it):')
        lines.append(f'  {"share":>6}  {"exclusive":>10}  {"inclusive":>10}  {"instances":>9}  {"roots":>5}  qualified name')
        for row in data['top_exclusive']:
            lines.append(f'  {row["share"]:6.1%}  {row["exclusive"]:10d}  {row["inclusive"]:10d}  {row["instances"]:9d}  {row["roots"]:5d}  {row["instance"]}')
        def reuse(contexts: int) -> str:
            return f'{1 - contexts / data["calls"]:.1%}' if data['calls'] else '-'
        lines.append(f'calls {data["calls"]}; distinct entry states (per root check) {data["distinct_entry_contexts"]}, reuse {reuse(data["distinct_entry_contexts"])}; '
                     f'distinct argument values {data["distinct_argument_contexts"]}, reuse {reuse(data["distinct_argument_contexts"])}; top {TOP} by calls:')
        lines.append(f'  {"calls":>8}  {"states":>8}  {"reuse":>6}  {"args":>8}  {"reuse":>6}  {"instances":>9}  qualified name')
        for row in data['top_calls']:
            lines.append(f'  {row["calls"]:8d}  {row["distinct_entry_contexts"]:8d}  {row["reuse"]:6.1%}  '
                         f'{row["distinct_argument_contexts"]:8d}  {row["argument_reuse"]:6.1%}  {row["instances"]:9d}  {row["instance"]}')
        engine = data.get('engine')
        if engine is not None:
            visits = sum(engine['visits_by_frame'].values())
            lines.append(f'summary engine: {engine["applied"]} calls applied; visits by frame (root body, replayed events, '
                         'interpretation after a fallback by its reason):')
            for frame, count in engine['visits_by_frame'].items():
                lines.append(f'  {count / visits if visits else 0:6.1%}  {count:10d}  {frame}')
            lines.append('fallbacks by reason: ' + ', '.join(f'{reason} {calls}' for reason, calls in engine['fallbacks'].items()))
            lines.append(f'top {TOP} instances by visits interpreted after a fallback (exclusive):')
            for row in engine['top_fallback_visits']:
                lines.append(f'  {row["visits"]:10d}  {row["frame"]}  {row["instance"]}')
            lines.append(f'top {TOP} instances by fallback calls:')
            for row in engine['top_fallback_calls']:
                lines.append(f'  {row["calls"]:10d}  {row["reason"]}  {row["instance"]}')
        lines.append(f'roots ending on budget:visits: {len(data["budget_roots"])}')
        for row in data['budget_roots']:
            callee = row['top_callee_inclusive']
            own = row['top_instance_exclusive']
            lines.append(f'  {row["export"]} {row["root"]} ({row["visits"]}): top callee (inclusive) {callee[0] if callee else "-"} {callee[1] if callee else ""}; '
                         f'top exclusive {own[0] if own else "-"} {own[1] if own else ""}')
    return '\n'.join(lines)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description='Attribute the checker visits of every root of a captured bundle to function instances, in both checker modes.',
        epilog='Example: visit_profile.py .work/capture/clients --budget 200000 --jobs 8 --json .work/tmp/profile.json')
    result.add_argument('bundle', type=Path, nargs='?', help='structured_corpus.py or score.py capture directory')
    result.add_argument('--export', type=Path, help='a raw export instead of a bundle; needs --root or --source')
    result.add_argument('--root', action='append', default=[], help='with --export: an instance identity to check (repeatable)')
    result.add_argument('--source', type=Path, help='with --export: select the roots this source file defines')
    result.add_argument('--configuration', choices=sorted(summary_diff.CONFIGURATIONS), default='patterns')
    result.add_argument('--budget', type=score.positive, default=score.VISIT_BUDGET,
                        help=f'visit budget per root (default: the scoreboard budget {score.VISIT_BUDGET})')
    result.add_argument('--alternatives', type=score.positive, default=summary_diff.structured_corpus.ALTERNATIVES)
    result.add_argument('--jobs', type=score.positive, default=1, help='checker processes at once')
    result.add_argument('--json', type=Path, help='also write the JSON profile to this file')
    return result


def main() -> int:
    command = parser()
    args = command.parse_args()
    bundle = summary_diff.open_bundle(args, command)
    with tempfile.TemporaryDirectory(prefix='visit-profile-', dir=score.scratch_directory()) as scratch:
        summary = profile(bundle, args.budget, args.alternatives, args.configuration, args.jobs, Path(scratch))
    if args.json is not None:
        score.write_atomically(args.json, [json.dumps(summary, indent=1, sort_keys=True)])
    print(table(summary))
    return int(bool(summary['incomplete']))


def run() -> int:
    try:
        return main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f'visit profile: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    if sys.argv[1:2] == ['--worker']:
        profile_worker(Path(sys.argv[2]), json.loads(sys.argv[3]))
    else:
        raise SystemExit(run_cli(run, usage=parser().format_help()))
