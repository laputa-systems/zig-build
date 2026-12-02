import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path


MEMORY_LIMIT_BYTES = 4 << 30


class MemoryLimitExceeded(RuntimeError):
    pass


def group_rss_bytes(group: int) -> int:
    if sys.platform == 'linux':
        total = 0
        page = os.sysconf('SC_PAGE_SIZE')
        for entry in Path('/proc').iterdir():
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / 'stat').read_text()
                if int(stat.rsplit(') ', 1)[1].split()[2]) == group:
                    total += int((entry / 'statm').read_text().split()[1]) * page
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
        return total
    if sys.platform != 'darwin':
        raise RuntimeError(f'memory limits are implemented for Linux and macOS, not {sys.platform}')
    listing = subprocess.run(['ps', '-axo', 'pgid=,rss='], capture_output=True, text=True, check=True).stdout
    return sum(int(rss) * 1024 for pgid, rss in (line.split() for line in listing.splitlines()) if int(pgid) == group)


def wait_capped(pid: int, limit_bytes: int = MEMORY_LIMIT_BYTES,
                check_interrupted: Callable[[], None] | None = None) -> tuple[int, int]:
    finished = 0
    next_sample = 0.0
    try:
        while True:
            if check_interrupted is not None:
                check_interrupted()
            finished, status, usage = os.wait4(pid, os.WNOHANG)
            if finished:
                peak = usage.ru_maxrss * (1 if sys.platform == 'darwin' else 1024)
                if peak > limit_bytes:
                    raise MemoryLimitExceeded(f'process {pid} exceeded {limit_bytes} bytes')
                return os.waitstatus_to_exitcode(status), peak
            now = time.monotonic()
            if now >= next_sample:
                if group_rss_bytes(pid) > limit_bytes:
                    raise MemoryLimitExceeded(f'process group {pid} exceeded {limit_bytes} bytes')
                next_sample = now + 0.5
            time.sleep(0.02)
    except BaseException:
        if not finished:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            os.waitpid(pid, 0)
        raise


def run_measured(argv: list[str], output: Path, errors: Path, cwd: Path,
                 limit_bytes: int = MEMORY_LIMIT_BYTES,
                 check_interrupted: Callable[[], None] | None = None) -> tuple[int, float, int]:
    if check_interrupted is not None:
        check_interrupted()
    start = time.monotonic()
    with output.open('wb') as out, errors.open('wb') as err:
        with subprocess.Popen(argv, cwd=cwd, stdout=out, stderr=err, start_new_session=True) as process:
            process.returncode, peak = wait_capped(process.pid, limit_bytes, check_interrupted)
            return process.returncode, time.monotonic() - start, peak
