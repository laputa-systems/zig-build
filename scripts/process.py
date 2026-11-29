import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import FrameType
from typing import BinaryIO


class Interrupted(BaseException):
    def __init__(self, signum: int) -> None:
        self.signum = signum


def run_owned(
    command: list[str | Path],
    *,
    cwd: Path | None = None,
    env: dict[str, str],
    log: BinaryIO | None = None,
    check: bool = True,
) -> int:
    with subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT if log is not None else None,
        start_new_session=True,
    ) as child:
        try:
            status = child.wait()
        except Interrupted as interrupt:
            try:
                os.killpg(child.pid, interrupt.signum)
                child.wait(timeout=5)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
            raise
    if check and status:
        raise subprocess.CalledProcessError(status, command)
    return status


def run_cli(main: Callable[[], int]) -> int:
    def interrupt(signum: int, _frame: FrameType | None) -> None:
        raise Interrupted(signum)

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(signum, interrupt)
    try:
        return main()
    except Interrupted as interrupted:
        print("zig-build: interrupted. Retry to start a fresh run with the pinned inputs.", file=sys.stderr)
        signal.signal(interrupted.signum, signal.SIG_DFL)
        os.kill(os.getpid(), interrupted.signum)
        raise
