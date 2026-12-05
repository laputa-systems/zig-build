"""Runs the reference checker and the Zig port over every root of every given
export, and of the synthetic exports under fixtures/, and compares them root
by root. The synthetic exports exercise rules that no captured root reaches.

A root is in scope when the reference reaches the end of its check without a
feature of a family the port lacks. For every in-scope root the canonical
result JSON must be byte-identical and the level-1 event logs equal, with
events that share an instruction and a visit count compared as a set, since
the reference visits tokens in frozenset order. With --trace 2 the logs also
carry the state digest after every instruction (checker/domain/state.zig). The reference runs under two
PYTHONHASHSEED values; any difference between them is a reference defect and
is listed, not counted against the port. The digest of the contracts the port
embeds must equal that of the contracts the reference loads
(contract_digest.py).

Ctrl-C stops the run after terminating the running children and removing the
exports it restored; it exits by SIGINT (130 in a shell). Exit status: 0 when
every in-scope root matches, 1 on a mismatch or failure, 2 on a usage error."""

import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'air'))

from export_bundle import export_name, restore_export
from contract_digest import digest as contract_digest

REFERENCE = Path(__file__).resolve().parent / 'reference.py'
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
SEEDS = ('0', '1')
EXAMPLE = '''example:
  TMPDIR=$PWD/.work/tmp python3.15 spike/ownership/checker/parity/check_parity.py \\
    --checker .work/tmp/ownership-checker/release/bin/ownership-checker \\
    --work .work/tmp/parity --export facts.jsonl --bundle capture/clients --measure'''


class Cancelled(Exception):
    pass


class Runner:
    def __init__(self) -> None:
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.children: set[subprocess.Popen] = set()

    def check(self) -> None:
        if self.cancelled.is_set():
            raise Cancelled()

    def start(self, command: list[str], env: dict[str, str] | None, output: int) -> subprocess.Popen:
        with self.lock:
            self.check()
            child = subprocess.Popen(command, stdout=output, stderr=output, env=env, text=True)
            self.children.add(child)
        return child

    def run(self, command: list[str], env: dict[str, str] | None = None) -> str:
        with self.lock:
            self.check()
            child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True)
            self.children.add(child)
        try:
            out, err = child.communicate()
        finally:
            with self.lock:
                self.children.discard(child)
        self.check()
        if child.returncode != 0:
            raise RuntimeError(f'{command[0]} exited {child.returncode}: {err.strip()[-2000:]}')
        return out

    def measure(self, command: list[str], env: dict[str, str] | None = None) -> tuple[float, int]:
        start = time.monotonic()
        child = self.start(command, env, subprocess.DEVNULL)
        try:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        finally:
            with self.lock:
                self.children.discard(child)
        self.check()
        if child.returncode != 0:
            raise RuntimeError(f'{command[0]} exited {child.returncode} when measured; its output was discarded')
        return time.monotonic() - start, usage.ru_maxrss

    def cancel(self) -> None:
        self.cancelled.set()
        with self.lock:
            for child in self.children:
                child.terminate()


def canonical(item: object) -> str:
    return json.dumps(item, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def normalized(events: list[tuple[dict, str]]) -> list[str]:
    out: list[str] = []
    group: list[str] = []
    stamp = None
    for event, line in events:
        key = (event['instruction'], event['visits'])
        if key != stamp:
            out.extend(sorted(group))
            group = []
            stamp = key
        group.append(line)
    out.extend(sorted(group))
    return out


def read_reference(text: str) -> dict[str, dict]:
    roots: dict[str, dict] = {}
    events: list[tuple[dict, str]] = []
    for line in text.splitlines():
        record = json.loads(line)
        if 'event' in record:
            events.append((record, canonical(record)))
            continue
        record['events'] = events
        events = []
        roots[record['root']] = record
    return roots


def read_port(text: str) -> dict[str, dict]:
    roots: dict[str, dict] = {}
    events: list[tuple[dict, str]] = []
    for line in text.splitlines():
        record = json.loads(line)
        if 'event' in record:
            events.append((record, line))
            continue
        missing = [reason.removeprefix('port-missing:') for reason in record['unproven'] if reason.startswith('port-missing:')]
        roots[record['function']] = {'line': line, 'events': events, 'missing': missing[0] if missing else None}
        events = []
    return roots


def first_difference(reference: list[str], port: list[str]) -> dict:
    for index, (left, right) in enumerate(zip(reference, port)):
        if left != right:
            return {'index': index, 'reference': left, 'port': right, 'before': reference[index - 1] if index else None}
    index = min(len(reference), len(port))
    return {'index': index, 'reference': reference[index] if index < len(reference) else None,
            'port': port[index] if index < len(port) else None, 'before': reference[index - 1] if index else None}


class Export:
    def __init__(self, label: str, digest: str, plain: Path | None, bundle: Path | None):
        self.label = label
        self.digest = digest
        self.plain = plain
        self.bundle = bundle


def compare_export(runner: Runner, item: Export, args: argparse.Namespace, families: Path) -> dict:
    restored = None
    try:
        if item.plain is not None:
            plain = item.plain
            port_source = ['--export', str(plain)]
        else:
            restored = args.work / f'{item.digest}.jsonl'
            restore_export(item.bundle / export_name(item.digest), restored, item.digest, item.label, runner.check)
            plain = restored
            port_source = ['--bundle', str(item.bundle), '--digest', item.digest]
        common = ['--budget', str(args.budget), '--alternatives', str(args.alternatives), '--mode', args.mode]
        port = read_port(runner.run([str(args.checker), 'check', *port_source, '--all-roots', '--trace', str(args.trace), *common]))
        reference_command = [sys.executable, '-B', str(REFERENCE), '--export', str(plain), '--families', str(families),
                             '--all-roots', '--trace', str(args.trace), *common]
        seeds = [read_reference(runner.run(reference_command, {**os.environ, 'PYTHONHASHSEED': seed})) for seed in SEEDS]
        report = compare(item, port, seeds)
        if args.measure and report['in_scope_roots']:
            report['measure'] = measure(runner, args, plain, port_source, families, common, report['in_scope_roots'])
        return report
    finally:
        if restored is not None:
            restored.unlink(missing_ok=True)


def measure(runner: Runner, args: argparse.Namespace, plain: Path, port_source: list[str], families: Path,
            common: list[str], roots: list[str]) -> dict:
    selected = [part for root in roots for part in ('--root', root)]
    port_seconds, port_rss = runner.measure([str(args.checker), 'check', *port_source, *selected, *common])
    reference_seconds, reference_rss = runner.measure(
        [sys.executable, '-B', str(REFERENCE), '--export', str(plain), '--families', str(families), *selected, *common],
        {**os.environ, 'PYTHONHASHSEED': SEEDS[0]})
    return {'port_seconds': port_seconds, 'port_rss': port_rss,
            'reference_seconds': reference_seconds, 'reference_rss': reference_rss}


def compare(item: Export, port: dict[str, dict], seeds: list[dict[str, dict]]) -> dict:
    reference = seeds[0]
    report = {'export': item.label, 'roots': len(reference), 'in_scope_roots': [], 'matched': 0, 'mismatches': [],
              'families': collections.defaultdict(lambda: [0, 0]), 'out_of_scope': collections.Counter(),
              'port_agrees_out_of_scope': 0, 'seed_defects': [], 'seed_order': 0, 'reference_seconds': 0.0}
    if set(port) != set(reference):
        report['mismatches'].append({'root': None, 'part': 'roots', 'reference': len(reference), 'port': len(port)})
    for root, record in reference.items():
        other = seeds[1].get(root)
        if other is None:
            report['seed_defects'].append({'root': root, 'events': 'absent under the second seed'})
        elif (canonical({**record, 'seconds': 0, 'events': normalized(record['events'])})
                != canonical({**other, 'seconds': 0, 'events': normalized(other['events'])})):
            report['seed_defects'].append({'root': root, 'events': first_difference(normalized(record['events']), normalized(other['events']))})
        elif [line for _, line in record['events']] != [line for _, line in other['events']]:
            report['seed_order'] += 1
        if record['missing'] is not None:
            report['out_of_scope'][record['missing']] += 1
            if root in port and port[root]['missing'] == record['missing']:
                report['port_agrees_out_of_scope'] += 1
            continue
        report['in_scope_roots'].append(root)
        report['reference_seconds'] += record['seconds']
        mine = port.get(root)
        expected_events = normalized(record['events'])
        if mine is None:
            matched = False
            report['mismatches'].append({'root': root, 'part': 'missing from port'})
        else:
            result = canonical(record['result'])
            events = normalized(mine['events'])
            matched = result == mine['line'] and events == expected_events
            if result != mine['line']:
                report['mismatches'].append({'root': root, 'part': 'result', 'reference': result, 'port': mine['line'],
                                             'events': first_difference(expected_events, events)})
            elif not matched:
                report['mismatches'].append({'root': root, 'part': 'events', 'events': first_difference(expected_events, events)})
        report['matched'] += matched
        for family in record['features']:
            report['families'][family][0] += 1
            report['families'][family][1] += matched
    return report


def bundle_exports(directory: Path) -> list[Export]:
    manifest = json.loads((directory / 'manifest.json').read_text())
    digests: list[str] = []

    def walk(item: object) -> None:
        if isinstance(item, dict):
            for key, value in item.items():
                if key == 'export_sha256' and isinstance(value, str):
                    digests.append(value)
                else:
                    walk(value)
        elif isinstance(item, list):
            for value in item:
                walk(value)

    walk(manifest)
    return [Export(f'{directory.name}/{digest[:12]}', digest, None, directory) for digest in dict.fromkeys(digests)]


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def summarize(reports: list[dict], args: argparse.Namespace) -> int:
    families = collections.defaultdict(lambda: [0, 0])
    out_of_scope = collections.Counter()
    roots = in_scope = matched = agrees = order = 0
    mismatches = []
    defects = []
    totals = collections.Counter()
    for report in reports:
        roots += report['roots']
        in_scope += len(report['in_scope_roots'])
        matched += report['matched']
        agrees += report['port_agrees_out_of_scope']
        order += report['seed_order']
        out_of_scope.update(report['out_of_scope'])
        for family, (count, good) in report['families'].items():
            families[family][0] += count
            families[family][1] += good
        mismatches.extend({'export': report['export'], **m} for m in report['mismatches'])
        defects.extend({'export': report['export'], **d} for d in report['seed_defects'])
        if 'measure' in report:
            totals.update(report['measure'])
            totals['measured_exports'] += 1
            totals['reference_check_seconds'] += report['reference_seconds']
            totals['peak_port_rss'] = max(totals['peak_port_rss'], report['measure']['port_rss'])
            totals['peak_reference_rss'] = max(totals['peak_reference_rss'], report['measure']['reference_rss'])
    print(f'exports {len(reports)}  roots {roots}  in scope {in_scope}  matched {matched}  '
          f'parity {100.0 * matched / in_scope if in_scope else 0.0:.2f}%')
    print('in-scope parity by family:')
    for family in sorted(families):
        count, good = families[family]
        print(f'  {family:16} {good}/{count}')
    print(f'out of scope by first missing family (port names the same family for {agrees}):')
    for family, count in out_of_scope.most_common():
        print(f'  {family:16} {count}')
    print(f'reference under PYTHONHASHSEED {" and ".join(SEEDS)}: {len(defects)} roots differ, '
          f'{order} roots log the same events in another order')
    for defect in defects[:args.show]:
        print('  seed defect ' + canonical(defect))
    if totals['measured_exports']:
        print(f'in-scope check, {totals["measured_exports"]} exports: port {totals["port_seconds"]:.2f} s, '
              f'peak RSS {totals["peak_port_rss"] / 2**20:.1f} MiB; reference {totals["reference_seconds"]:.2f} s, '
              f'peak RSS {totals["peak_reference_rss"] / 2**20:.1f} MiB; both include loading the export, the '
              f'reference spent {totals["reference_check_seconds"]:.2f} s in Checker.check')
    for mismatch in mismatches[:args.show]:
        print('mismatch ' + canonical(mismatch))
    if mismatches:
        print(f'{len(mismatches)} mismatches')
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, epilog=EXAMPLE, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--checker', type=Path, required=True, help='the ownership-checker executable')
    parser.add_argument('--work', type=Path, required=True, help='scratch directory for restored bundle exports')
    parser.add_argument('--export', type=Path, action='append', default=[],
                        help='a facts.jsonl export; repeatable; the synthetic exports under parity/fixtures are always compared')
    parser.add_argument('--bundle', type=Path, action='append', default=[], help='a capture bundle directory; repeatable')
    parser.add_argument('--jobs', type=int, default=os.cpu_count(), help='exports compared at once (default: CPU count)')
    parser.add_argument('--budget', type=int, default=200000, help='visit budget, as score.py uses (default: 200000)')
    parser.add_argument('--alternatives', type=int, default=4, help='alternative bound (default: 4)')
    parser.add_argument('--mode', choices=('default', 'strict'), default='default', help='checker mode (default: default)')
    parser.add_argument('--trace', type=int, choices=(1, 2), default=1, help='event level compared; 2 adds the state digest after every instruction (default: 1)')
    parser.add_argument('--measure', action='store_true', help='also time both checkers on the in-scope roots of each export')
    parser.add_argument('--show', type=int, default=20, help='mismatches and seed defects printed (default: 20)')
    args = parser.parse_args()
    if not args.export and not args.bundle:
        parser.error('give at least one --export or --bundle')
    args.work.mkdir(parents=True, exist_ok=True)

    exports: list[Export] = []
    seen: set[str] = set()
    for path in [*args.export, *sorted(FIXTURES.glob('*.jsonl'))]:
        digest = file_digest(path)
        if digest not in seen:
            seen.add(digest)
            exports.append(Export(str(path), digest, path, None))
    for directory in args.bundle:
        for item in bundle_exports(directory):
            if item.digest not in seen:
                seen.add(item.digest)
                exports.append(item)

    runner = Runner()
    families = args.work / 'families.json'
    families.write_text(runner.run([str(args.checker), 'families']))
    reports: list[dict] = []
    failures: list[str] = []
    port_contracts = runner.run([str(args.checker), 'contracts']).strip().removeprefix('contracts ')
    if port_contracts != contract_digest():
        failures.append(f'contracts: the port embeds digest {port_contracts}, the reference loads {contract_digest()}')
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs)
    try:
        futures = {pool.submit(compare_export, runner, item, args, families): item for item in exports}
        for future in concurrent.futures.as_completed(futures):
            try:
                reports.append(future.result())
            except Cancelled:
                raise
            except Exception as error:
                failures.append(f'{futures[future].label}: {error}')
    except KeyboardInterrupt:
        runner.cancel()
        pool.shutdown(wait=True, cancel_futures=True)
        print('check_parity: interrupted; nothing was kept', file=sys.stderr)
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGINT)
        return 130
    pool.shutdown()
    for failure in failures:
        print(f'failed {failure}')
    status = summarize(sorted(reports, key=lambda report: report['export']), args)
    return 1 if failures else status


if __name__ == '__main__':
    sys.exit(main())
