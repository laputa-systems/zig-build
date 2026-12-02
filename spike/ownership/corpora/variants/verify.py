import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPIKE = HERE.parents[1]
ROOT = SPIKE.parents[1]
sys.path.insert(0, str(SPIKE / 'score'))
from score import Case, MemoryLimitExceeded, compile_argv, run_capped

HOST = 'lisa'
REMOTE_SCRATCH = 'repos/laputa-systems/zig-build/.work/tmp/o6-bpoz'
REMOTE_BPOZ = 'repos/laputa-systems/zig-build/.work/wt/o4-native-linux-677c734/.work/tmp/bpoz-pinned'
REMOTE_ZIG = 'repos/laputa-systems/zig-build/.work/tmp/qualify-zig-s5daxgkm/oracle-binary/zig-x86_64-linux-0.17.1/zig'
SQLITE_FLAGS = ('-DSQLITE_THREADSAFE=1', '-DSQLITE_DQS=0', '-DSQLITE_OMIT_LOAD_EXTENSION', '-DSQLITE_OMIT_DEPRECATED',
                '-DSQLITE_OMIT_SHARED_CACHE', '-DSQLITE_DEFAULT_MEMSTATUS=0', '-DSQLITE_LIKE_DOESNT_MATCH_BLOBS')
REPORT_PATTERN = 'panic|leak|error\\(|segmentation|memory address|overflow|unreachable|safety'
PARALLEL = 2

REMOTE_SCRIPT = f'''
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ulimit -v 8000000
W=$HOME/{REMOTE_SCRATCH}
P=$HOME/{REMOTE_BPOZ}
Z=$HOME/{REMOTE_ZIG}
mkdir -p $W/out $W/variants
if [ ! -f $W/sqlite3.o ]; then
  timeout 300 $Z build-obj -target x86_64-linux -O Debug --cache-dir $W/cache --global-cache-dir $W/global -femit-bin=$W/sqlite3.o -lc -cflags {' '.join(SQLITE_FLAGS)} -- $P/vendor/sqlite3/src/sqlite3.c -I $P/vendor/sqlite3/src || exit 1
fi
one() {{
  f=$1
  stem=$(basename $f .zig)
  deps=""; mods=""; objs=""
  if grep -q '@import("stdx")' $f; then deps="$deps --dep stdx"; mods="$mods -Mstdx=$P/libs/stdx/src/root.zig"; fi
  if grep -q '@import("sqlite")' $f; then deps="$deps --dep sqlite"; mods="$mods -Msqlite=$P/libs/sqlite/src/root.zig"; objs="$W/sqlite3.o -lc"; fi
  timeout 300 $Z build-exe -target x86_64-linux -O Debug --cache-dir $W/cache --global-cache-dir $W/global -femit-bin=$W/out/$stem $deps -Mroot=$f $mods $objs > $W/out/$stem.build 2>&1
  build=$?
  if [ $build -ne 0 ]; then echo "RESULT $stem $build -1 0 -"; return; fi
  timeout 30 $W/out/$stem > $W/out/$stem.run 2>&1
  run=$?
  report=0
  if grep -qiE '{REPORT_PATTERN}' $W/out/$stem.run; then report=1; fi
  echo "RESULT $stem $build $run $report $(sha256sum < $W/out/$stem.run | cut -d' ' -f1)"
}}
for f in "$@"; do one $W/variants/$f; done
'''


def cases(bpoz: Path) -> list[Case]:
    result = []
    for line in (HERE / 'cases.jsonl').read_text().splitlines():
        entry = json.loads(line)
        modules = tuple((name, bpoz / path) for name, _, path in entry.pop('modules'))
        entry.pop('base')
        result.append(Case(corpus='variants', source=SPIKE / entry.pop('source'), modules=modules, **entry))
    return result


def compile_check(compiler: Path, bpoz: Path, scratch: Path) -> int:
    failures = 0
    for case in cases(bpoz):
        work = scratch / case.id
        work.mkdir(parents=True, exist_ok=True)
        try:
            status, _ = run_capped(compile_argv(compiler, case, work, False), work / 'out', work / 'err')
        except MemoryLimitExceeded:
            status = -1
        print(f'{case.id} exit={status}')
        failures += bool(status)
    return int(bool(failures))


def remote_run(output: Path) -> int:
    files = sorted(path.name for path in HERE.glob('*__*.zig'))
    subprocess.run(['ssh', '-o', 'BatchMode=yes', HOST, f'mkdir -p {REMOTE_SCRATCH}/variants'], check=True)
    subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', *(str(HERE / name) for name in files), f'{HOST}:{REMOTE_SCRATCH}/variants/'], check=True)
    results = []
    for index in range(PARALLEL):
        chunk = files[index::PARALLEL]
        results.append(subprocess.Popen(['ssh', '-o', 'BatchMode=yes', HOST, 'sh -s -- ' + ' '.join(chunk)],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
    rows = []
    for process in results:
        stdout, _ = process.communicate(REMOTE_SCRIPT)
        if process.returncode:
            raise RuntimeError(f'remote run failed with exit {process.returncode}')
        for line in stdout.splitlines():
            if line.startswith('RESULT '):
                _, stem, build, run, report, digest = line.split()
                rows.append({'id': stem, 'build_exit': int(build), 'run_exit': int(run),
                             'report': bool(int(report)), 'output_sha256': digest})
    rows.sort(key=lambda row: row['id'])
    output.write_text(''.join(json.dumps(row, sort_keys=True) + '\n' for row in rows))
    bad = [row['id'] for row in rows if row['build_exit'] or row['run_exit'] or row['report']]
    for name in bad:
        print(f'not clean: {name}')
    print(f'{len(rows) - len(bad)} clean of {len(rows)}')
    return int(bool(bad) or len(rows) != len(files))


def main() -> int:
    parser = argparse.ArgumentParser(description='Ground-truth checks for the variants corpus.')
    sub = parser.add_subparsers(dest='mode', required=True)
    check = sub.add_parser('compile', help='memory-capped -fno-emit-bin compile of every variant with the scoreboard flags')
    check.add_argument('--compiler', type=Path, required=True)
    check.add_argument('--bpoz', type=Path, required=True)
    check.add_argument('--scratch', type=Path, required=True)
    sub.add_parser('run', help='build in Debug and run every variant on the Linux x86-64 host')
    args = parser.parse_args()
    if args.mode == 'compile':
        return compile_check(args.compiler.resolve(), args.bpoz.resolve(), args.scratch.resolve())
    return remote_run(HERE / 'runtime.jsonl')


if __name__ == '__main__':
    sys.exit(main())
