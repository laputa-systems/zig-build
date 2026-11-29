import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import FrameType
from typing import BinaryIO


_pending_signal: int | None = None


class Interrupted(BaseException):
    def __init__(self, signum: int) -> None:
        self.signum = signum


def check_interrupted() -> None:
    if _pending_signal is not None:
        raise Interrupted(_pending_signal)


def run_owned(
    command: list[str | Path],
    *,
    cwd: Path | None = None,
    env: dict[str, str],
    log: BinaryIO | None = None,
    check: bool = True,
    umask: int = -1,
) -> int:
    check_interrupted()
    with subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT if log is not None else None,
        start_new_session=True,
        umask=umask,
    ) as child:
        try:
            while True:
                check_interrupted()
                try:
                    status = child.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    continue
                break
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
    check_interrupted()
    if check and status:
        raise subprocess.CalledProcessError(status, command)
    return status


def run_cli(main: Callable[[], int], *, usage: str = "") -> int:
    def interrupt(signum: int, _frame: FrameType | None) -> None:
        global _pending_signal
        if _pending_signal is not None:
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)
        _pending_signal = signum

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(signum, interrupt)
    try:
        check_interrupted()
        if sys.argv[1:] == ["--help"]:
            print(usage)
            print(
                "Ctrl-C cancels an active child process or stops after the current file operation.\n"
                "A second Ctrl-C forces exit. The shell reports 130 after Ctrl-C and 143 after SIGTERM."
            )
            return 0
        status = main()
        check_interrupted()
        return status
    except Interrupted as interrupted:
        print("zig-build: interrupted. Retry to start a fresh run with the pinned inputs.", file=sys.stderr)
        signal.signal(interrupted.signum, signal.SIG_DFL)
        os.kill(os.getpid(), interrupted.signum)
        raise
